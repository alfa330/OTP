"""Embedding providers with an explicit, versioned index contract.

Query and document embeddings are intentionally separate operations.  Models
such as E5 use different prefixes for the two roles and Vertex accepts distinct
``task_type`` values.  Mixing the roles silently reduces retrieval quality, so
the provider/model/dimension tuple is exposed and validated at every boundary.
"""
from __future__ import annotations

import functools
import math
from typing import Iterable

from .. import config
from ..evaluation.fingerprint import content_hash


def configured_contract() -> dict:
    """Pure, secret-free identity of the query/document embedding contract."""
    if config.EMBEDDINGS_PROVIDER == "selfhost":
        model = config.SELFHOST_EMBED_MODEL
        details = {
            "normalize": True, "query_prefix": "query: ",
            "document_prefix": "passage: ", "library": "sentence-transformers",
        }
    elif config.EMBEDDINGS_PROVIDER == "vertex":
        model = config.VERTEX_EMBED_MODEL
        details = {
            "region": config.VERTEX_REGION, "query_task_type": "RETRIEVAL_QUERY",
            "document_task_type": "RETRIEVAL_DOCUMENT", "auto_truncate": False,
            "output_dimensionality": int(config.EMBED_DIM),
        }
    else:
        model, details = "unsupported", {"provider": config.EMBEDDINGS_PROVIDER}
    return {
        "provider": config.EMBEDDINGS_PROVIDER, "model": model,
        "dim": int(config.EMBED_DIM), "config": details,
        "config_hash": content_hash(details),
    }


class EmbeddingError(RuntimeError):
    """Base error for an invalid embedding request/response."""


class EmbeddingDimensionError(EmbeddingError):
    """A vector does not match the configured pgvector index dimension."""


class EmbeddingResponseError(EmbeddingError):
    """The provider returned a malformed or incomplete response."""


def validate_embeddings(vectors: Iterable[Iterable[float]], *, expected_count: int,
                        expected_dim: int) -> list[list[float]]:
    """Return finite float vectors or raise with a precise contract error."""
    materialized = list(vectors)
    if len(materialized) != expected_count:
        raise EmbeddingResponseError(
            f"embedding count mismatch: expected {expected_count}, got {len(materialized)}")

    out: list[list[float]] = []
    for index, raw in enumerate(materialized):
        try:
            vector = [float(value) for value in raw]
        except (TypeError, ValueError) as exc:
            raise EmbeddingResponseError(f"embedding {index} is not a numeric vector") from exc
        if len(vector) != expected_dim:
            raise EmbeddingDimensionError(
                f"embedding {index} dimension mismatch: expected {expected_dim}, got {len(vector)}")
        if not all(math.isfinite(value) for value in vector):
            raise EmbeddingResponseError(f"embedding {index} contains a non-finite value")
        out.append(vector)
    return out


class EmbeddingProvider:
    """Provider protocol used by indexing and retrieval."""

    provider_name = "unknown"
    model_name = "unknown"
    dim: int = config.EMBED_DIM

    @property
    def metadata(self) -> dict:
        contract = configured_contract()
        metadata = {
            "provider": str(self.provider_name),
            "model": str(self.model_name),
            "dim": int(self.dim),
        }
        if (metadata["provider"], metadata["model"], metadata["dim"]) == (
                contract["provider"], contract["model"], contract["dim"]):
            metadata.update(config=contract["config"], config_hash=contract["config_hash"])
        return metadata

    def embed_query(self, texts: list[str]) -> list[list[float]]:
        raise NotImplementedError

    def embed_document(self, texts: list[str]) -> list[list[float]]:
        raise NotImplementedError

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Backward-compatible alias. New code must choose a role explicitly."""
        return self.embed_query(texts)

    def _validated(self, vectors, texts: list[str]) -> list[list[float]]:
        return validate_embeddings(vectors, expected_count=len(texts), expected_dim=self.dim)


# Вопрос человека ждёт вектор, поэтому соединение держим готовым, а неудачную попытку
# подключиться не пережидаем. На проде (Yandex Cloud, 17.12.2026) вектор вопроса занимал
# 0,6–2 с, а изредка 7 и 15. httpx по умолчанию бросает соединение, простоявшее 5 с, и почти
# каждый вопрос открывал новое; потерянный при этом пакет система повторяет через 1, 3 и 7 с.
CONNECT_SECONDS = 0.8        # одна попытка подключиться: дорога до europe-west3 — около 0,1 с
CONNECT_RETRIES = 3
KEEPALIVE_SECONDS = 200      # простоявшее меньше этого соединение ещё берётся
QUERY_SECONDS = 2.5          # ответ на вопрос: обычно 0,2 с, а дольше — соединение умерло
DOCUMENT_SECONDS = 60.0      # пачка кусков при индексации


def _pulse():
    """Признак жизни простаивающего соединения — его подаёт ядро, раз в 20 с.

    По дороге из облака молчащее соединение тихо умирает (common/gcs_client.py), и
    запрос по нему ждал бы ответа до тайм-аута. С пульсом оно живёт, а умершее ядро
    закрывает само за 35 с."""
    import socket

    options = [(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)]
    for name, value in (("TCP_KEEPIDLE", 20), ("TCP_KEEPINTVL", 5), ("TCP_KEEPCNT", 3)):
        if hasattr(socket, name):
            options.append((socket.IPPROTO_TCP, getattr(socket, name), value))
    return options


class VertexEmbeddings(EmbeddingProvider):
    """Google Vertex multilingual embeddings through the REST ``predict`` API."""

    provider_name = "vertex"

    def __init__(self, region=None, model=None, dim=None):
        from google.oauth2 import service_account

        from common.gcs_client import FreshTokenRequest

        sa = config.google_sa_info()
        if not sa:
            raise RuntimeError("нет GOOGLE_APPLICATION_CREDENTIALS_CONTENT")
        self._creds = service_account.Credentials.from_service_account_info(
            sa, scopes=["https://www.googleapis.com/auth/cloud-platform"])
        # Токен просится раз в час: соединение от прошлого раза к этому времени мертво.
        self._authreq = FreshTokenRequest()
        self._project = sa["project_id"]
        self._region = region or config.VERTEX_REGION
        self.model_name = model or config.VERTEX_EMBED_MODEL
        self.dim = int(dim or config.EMBED_DIM)

    def _token(self) -> str:
        if not self._creds.valid:
            self._creds.refresh(self._authreq)
        return self._creds.token

    def _http(self):
        """Постоянный клиент: соединение к Vertex переживает запрос.

        Каждый вызов открывал своё TLS-соединение, а рукопожатие стоит двух
        лишних обходов до региона. Замер 22.08.2026 на одном запросе: по новому
        соединению 626 мс, по готовому 155 мс. Для индексации это было незаметно
        (батчи редкие), но поиск помощника делает такой запрос НА КАЖДЫЙ вопрос,
        и рукопожатие сидело прямо в паузе перед ответом.

        httpx.Client потокобезопасен, поэтому один на провайдера, а провайдер
        закеширован lru_cache — то есть один на процесс.
        """
        client = getattr(self, "_client", None)
        if client is None:
            import httpx

            client = httpx.Client(transport=httpx.HTTPTransport(
                retries=CONNECT_RETRIES, socket_options=_pulse(),
                limits=httpx.Limits(max_keepalive_connections=4, max_connections=8,
                                    keepalive_expiry=KEEPALIVE_SECONDS)))
            self._client = client
        return client

    def _url(self) -> str:
        return (f"https://{self._region}-aiplatform.googleapis.com/v1/projects/{self._project}"
                f"/locations/{self._region}/publishers/google/models/{self.model_name}:predict")

    def _post(self, body: dict, seconds: float):
        """Запрос, который переживает умершее соединение: обрыв до ответа — один повтор по
        новому. Вектор — чистый расчёт, второй раз он тот же."""
        import httpx

        headers = {"Authorization": f"Bearer {self._token()}", "Content-Type": "application/json"}
        timeout = httpx.Timeout(seconds, connect=CONNECT_SECONDS)
        client = self._http()
        try:
            return client.post(self._url(), json=body, headers=headers, timeout=timeout)
        except (httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError, httpx.ReadTimeout):
            # Прежний клиент не закрываем: на нём могут ждать ответа другие потоки.
            if self._client is client:
                self._client = None
            return self._http().post(self._url(), json=body, headers=headers, timeout=timeout)

    def _request(self, texts: list[str], *, task_type: str, seconds: float) -> list[list[float]]:
        if not texts:
            return []

        body = {
            "instances": [{"content": text, "task_type": task_type} for text in texts],
            "parameters": {"autoTruncate": False, "outputDimensionality": self.dim},
        }
        response = self._post(body, seconds)
        response.raise_for_status()
        payload = response.json()
        try:
            vectors = [prediction["embeddings"]["values"]
                       for prediction in payload["predictions"]]
        except (KeyError, TypeError) as exc:
            raise EmbeddingResponseError("Vertex response has no embedding predictions") from exc
        return self._validated(vectors, texts)

    def embed_query(self, texts: list[str]) -> list[list[float]]:
        return self._request(texts, task_type="RETRIEVAL_QUERY", seconds=QUERY_SECONDS)

    def embed_document(self, texts: list[str]) -> list[list[float]]:
        return self._request(texts, task_type="RETRIEVAL_DOCUMENT", seconds=DOCUMENT_SECONDS)


class SelfHostEmbeddings(EmbeddingProvider):
    """Sentence-Transformers E5 provider for strict data residency."""

    provider_name = "selfhost"

    def __init__(self, model_name=None):
        from sentence_transformers import SentenceTransformer

        self.model_name = model_name or config.SELFHOST_EMBED_MODEL
        self._m = SentenceTransformer(self.model_name)
        self.dim = int(self._m.get_sentence_embedding_dimension())

    def _encode(self, texts: list[str], *, prefix: str) -> list[list[float]]:
        if not texts:
            return []
        vectors = self._m.encode(
            [prefix + text for text in texts], normalize_embeddings=True).tolist()
        return self._validated(vectors, texts)

    def embed_query(self, texts: list[str]) -> list[list[float]]:
        return self._encode(texts, prefix="query: ")

    def embed_document(self, texts: list[str]) -> list[list[float]]:
        return self._encode(texts, prefix="passage: ")


def _validate_provider_contract(provider: EmbeddingProvider) -> EmbeddingProvider:
    if int(provider.dim) != int(config.EMBED_DIM):
        meta = provider.metadata
        raise EmbeddingDimensionError(
            "embedding provider/index dimension mismatch: "
            f"{meta['provider']}/{meta['model']} emits {meta['dim']}, "
            f"configured index expects {config.EMBED_DIM}")
    return provider


@functools.lru_cache(maxsize=1)
def get_provider() -> EmbeddingProvider:
    if config.EMBEDDINGS_PROVIDER == "selfhost":
        provider = SelfHostEmbeddings()
    elif config.EMBEDDINGS_PROVIDER == "vertex":
        provider = VertexEmbeddings()
    else:
        raise EmbeddingError(
            f"unsupported EMBEDDINGS_PROVIDER={config.EMBEDDINGS_PROVIDER!r}; "
            "expected 'vertex' or 'selfhost'")
    return _validate_provider_contract(provider)

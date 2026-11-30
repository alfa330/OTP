"""Один запрос озвучки к Vertex (generateContent, Gemini TTS) — ключ портала, как у «Тренажёра».

Целиком, а не потоком: реплику ролика никто не слушает «на лету», а у целого ответа есть usageMetadata —
по ней считается настоящая цена. Повторов здесь нет: 429 и 5xx Google не тарифицирует, и ждать их
(15–60 с) в потоке waitress незачем — MCP сам повторит через retry_after.
"""
import base64
import json
import re
import threading
import time
from functools import lru_cache

import httpx

DEFAULT_MODEL = 'gemini-3.1-flash-tts-preview'
DEFAULT_RATE = 24000
TIMEOUT_SECONDS = 120
_RATE_IN_MIME = re.compile(r'rate=(\d+)')


class VertexError(Exception):
    """status — HTTP-код Google (0 — сеть или таймаут), billed — мог ли запрос стоить денег."""

    def __init__(self, message, status=0, billed=False):
        super().__init__(message)
        self.status = status
        self.billed = billed


@lru_cache(maxsize=1)
def _http():
    return httpx.Client(timeout=TIMEOUT_SECONDS,
                        limits=httpx.Limits(max_keepalive_connections=4, max_connections=8))


class Vertex:
    def __init__(self, env):
        self._env = env
        self._creds = None
        self._lock = threading.Lock()

    @property
    def model(self):
        return self._env('VIDEO_TTS_MODEL') or DEFAULT_MODEL

    @property
    def region(self):
        return self._env('VIDEO_TTS_VERTEX_REGION') or self._env('TRAINER_VERTEX_REGION') or 'global'

    def ready(self):
        return bool((self._env('GOOGLE_APPLICATION_CREDENTIALS_CONTENT') or '').strip())

    def _auth(self):
        with self._lock:
            if self._creds is None:
                raw = (self._env('GOOGLE_APPLICATION_CREDENTIALS_CONTENT') or '').lstrip()
                if not raw:
                    raise VertexError('нет ключа Vertex у портала')
                if raw[:1] in ('"', "'"):
                    raw = raw[1:]
                info = json.JSONDecoder().raw_decode(raw[raw.find('{'):])[0]
                from google.oauth2 import service_account
                self._creds = service_account.Credentials.from_service_account_info(
                    info, scopes=['https://www.googleapis.com/auth/cloud-platform'])
            if not self._creds.valid:
                import google.auth.transport.requests as gtr
                self._creds.refresh(gtr.Request())
            return self._creds.token, self._creds.project_id

    def url(self, project):
        host = 'aiplatform.googleapis.com' if self.region == 'global' else f'{self.region}-aiplatform.googleapis.com'
        return (f'https://{host}/v1/projects/{project}/locations/{self.region}/publishers/google/models/'
                f'{self.model}:generateContent')

    def synthesize(self, prompt_text, voice):
        """→ dict: pcm (bytes), rate, usage, finish_reason, model_version, response_id, meta, elapsed_ms, status."""
        token, project = self._auth()
        body = {'contents': [{'role': 'user', 'parts': [{'text': prompt_text}]}],
                'generationConfig': {'responseModalities': ['AUDIO'],
                                     'speechConfig': {'voiceConfig': {'prebuiltVoiceConfig': {'voiceName': voice}}}}}
        started = time.monotonic()
        try:
            resp = _http().post(self.url(project), json=body,
                                headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'})
        except httpx.TimeoutException as exc:
            # Запрос ушёл, ответа нет: Google мог дочитать и озвучить — считаем, что деньги потрачены.
            raise VertexError(f'Vertex не ответил за {TIMEOUT_SECONDS} с', 0, billed=True) from exc
        except httpx.HTTPError as exc:
            raise VertexError(f'сеть до Vertex: {str(exc)[:160]}', 0, billed=False) from exc
        elapsed_ms = int((time.monotonic() - started) * 1000)
        try:
            data = resp.json()
        except ValueError:
            data = {}
        if resp.status_code >= 400:
            detail = ((data.get('error') or {}).get('message') if isinstance(data, dict) else None) or resp.text
            raise VertexError(f'Vertex {resp.status_code}: {str(detail)[:300]}', resp.status_code, billed=False)
        candidate = (data.get('candidates') or [{}])[0]
        pcm, rate = b'', DEFAULT_RATE
        for part in ((candidate.get('content') or {}).get('parts') or []):
            inline = part.get('inlineData') or {}
            if inline.get('data'):
                pcm += base64.b64decode(inline['data'])
                found = _RATE_IN_MIME.search(inline.get('mimeType') or '')
                rate = int(found.group(1)) if found else rate
        meta = {k: v for k, v in data.items() if k != 'candidates'}
        meta['finishReason'] = candidate.get('finishReason')
        meta['safetyRatings'] = candidate.get('safetyRatings')
        return {'pcm': pcm, 'rate': rate, 'usage': data.get('usageMetadata') or {},
                'finish_reason': candidate.get('finishReason'), 'model_version': data.get('modelVersion'),
                'response_id': data.get('responseId'), 'meta': meta, 'elapsed_ms': elapsed_ms,
                'status': resp.status_code}

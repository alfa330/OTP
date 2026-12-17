# -*- coding: utf-8 -*-
"""Соединение с Vertex для вектора вопроса (call_qa/embeddings/provider.py).

17.12.2026: на проде вектор вопроса занимал 0,6–2 с, а изредка 7 и 15 — почти каждый вопрос
открывал новое соединение, а потерянный при этом пакет система повторяет через 1, 3 и 7 с.
Здесь настоящий httpx и настоящий сервер на 127.0.0.1, который умеет молчать и обрывать."""

import json
import socket
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import httpx

from call_qa.embeddings import provider as P

DIM = 3


class Road:
    """Сервер Vertex: считает соединения и делает с запросом то, что велено."""

    def __init__(self, plan=()):
        # 'drop' — оборвать без ответа, 'silence' — молчать, 'pair' — ответить, дождавшись второго
        self.plan = list(plan)
        self.connections, self.requests = 0, []
        self.dead = 0                   # соединения с номером не больше этого умерли
        self.pair = threading.Barrier(2)
        self.release = threading.Event()
        road = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def setup(self):
                super().setup()
                road.connections += 1
                self.number = road.connections

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                road.requests.append(body)
                step = road.plan.pop(0) if road.plan else 'answer'
                if step == 'pair':
                    road.pair.wait(5)
                if step == 'drop' or self.number <= road.dead:
                    self.close_connection = True
                    self.connection.shutdown(socket.SHUT_RDWR)
                    return
                if step == 'silence':
                    road.release.wait(10)
                    self.close_connection = True
                    return
                data = json.dumps({'predictions': [
                    {'embeddings': {'values': [1.0, 0.0, 0.0]}} for _ in body['instances']]}).encode()
                self.send_response(200)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = 'http://127.0.0.1:%d/predict' % self.server.server_port

    def close(self):
        self.release.set()
        self.server.shutdown()
        self.server.server_close()


class ConnectionTests(unittest.TestCase):
    def provider(self, *plan):
        road = Road(plan)
        self.addCleanup(road.close)
        found = P.VertexEmbeddings.__new__(P.VertexEmbeddings)      # без ключа сервисного аккаунта
        found._project, found._region, found.model_name, found.dim = 'p', 'r', 'm', DIM
        found._token = lambda: 'token'
        found._url = lambda: road.url
        return found, road

    def test_the_second_question_goes_by_the_same_connection(self):
        found, road = self.provider()
        for _ in range(3):
            self.assertEqual(found.embed_query(['вопрос']), [[1.0, 0.0, 0.0]])
        self.assertEqual((road.connections, len(road.requests)), (1, 3))

    def test_a_connection_that_died_is_replaced_and_the_question_answered(self):
        found, road = self.provider('answer', 'drop')
        found.embed_query(['первый'])
        self.assertEqual(found.embed_query(['второй']), [[1.0, 0.0, 0.0]])
        self.assertEqual(road.connections, 2)

    def test_the_repeat_goes_by_a_new_connection_not_by_another_dead_one(self):
        found, road = self.provider('pair', 'pair')
        found._http()                   # один клиент на оба потока: у него и будут две линии
        together = [threading.Thread(target=found.embed_query, args=(['вопрос'],)) for _ in range(2)]
        for thread in together:
            thread.start()
        for thread in together:
            thread.join(5)
        self.assertEqual(road.connections, 2)
        road.dead = 2                   # обе простояли и умерли по дороге
        self.assertEqual(found.embed_query(['третий']), [[1.0, 0.0, 0.0]])
        self.assertEqual(road.connections, 3)

    def test_silence_is_waited_for_once_more_and_no_longer(self):
        found, road = self.provider('silence', 'silence')
        with patch.object(P, 'QUERY_SECONDS', 0.2), self.assertRaises(httpx.ReadTimeout):
            found.embed_query(['вопрос'])
        self.assertEqual(len(road.requests), 2)

    def test_a_refusal_is_not_repeated_here(self):
        """429 и 5xx — дело вызывающего (wiki/ai/embed.py ждёт дольше), а не соединения."""
        found, _road = self.provider()
        answer = httpx.Response(429, request=httpx.Request('POST', 'http://x'))
        with patch.object(httpx.Client, 'post', return_value=answer) as post, \
                self.assertRaises(httpx.HTTPStatusError):
            found.embed_query(['вопрос'])
        self.assertEqual(post.call_count, 1)

    def test_the_connection_is_kept_alive_and_a_lost_packet_is_not_waited_for(self):
        found, _road = self.provider()
        with patch.object(httpx, 'HTTPTransport', wraps=httpx.HTTPTransport) as transport, \
                patch.object(httpx.Client, 'post', autospec=True,
                             return_value=httpx.Response(200, json={'predictions': [
                                 {'embeddings': {'values': [0.0, 1.0, 0.0]}}]},
                                 request=httpx.Request('POST', 'http://x'))) as post:
            found.embed_query(['вопрос'])
            found.embed_document(['кусок'])
        options = transport.call_args.kwargs
        self.assertEqual(options['retries'], P.CONNECT_RETRIES)
        self.assertGreater(options['limits'].keepalive_expiry, 60)
        self.assertIn((socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1), options['socket_options'])
        waits = [call.kwargs['timeout'] for call in post.call_args_list]
        self.assertEqual([(wait.connect, wait.read) for wait in waits],
                         [(P.CONNECT_SECONDS, P.QUERY_SECONDS), (P.CONNECT_SECONDS, P.DOCUMENT_SECONDS)])
        # Попытка подключиться короче секунды: через секунду пакет повторила бы сама система.
        self.assertLess(P.CONNECT_SECONDS, 1)

    def test_the_token_is_asked_by_a_fresh_connection(self):
        from common.gcs_client import FreshTokenRequest
        info = {'project_id': 'p', 'client_email': 'a@b', 'token_uri': 'https://t', 'private_key': 'k'}
        with patch.object(P.config, 'google_sa_info', return_value=info), \
                patch('google.oauth2.service_account.Credentials.from_service_account_info'):
            self.assertIsInstance(P.VertexEmbeddings(dim=DIM)._authreq, FreshTokenRequest)


if __name__ == '__main__':
    unittest.main()

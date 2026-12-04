import asyncio
import json
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from intelligence.operator_import import operator_page_token, require_local_operator, read_import_payload


class OperatorTests(unittest.TestCase):
    def setUp(self):
        self.token = "a" * 64
        env = patch.dict(os.environ, {"SHOPEE_OPERATOR_TOKEN": self.token})
        env.start()
        self.addCleanup(env.stop)

    def request(self, host="127.0.0.1:8002", client="127.0.0.1", origin=None, token=None,
                content_type="application/json", body=None):
        async def stream():
            yield json.dumps(body).encode()
        return SimpleNamespace(client=SimpleNamespace(host=client),
                               headers={"host": host, "origin": origin or "http://" + host,
                                        "x-operator-token": self.token if token is None else token,
                                        "content-type": content_type}, stream=stream)

    def test_local_token(self):
        r = self.request()
        self.assertEqual(operator_page_token(r), self.token)
        require_local_operator(r)

    def test_remote_host_origin_or_token_denied(self):
        for r in (self.request(host="evil.example"), self.request(client="192.0.2.1"),
                  self.request(origin="https://evil.example"), self.request(token="b"*64)):
            with self.subTest(request=r), self.assertRaises(HTTPException) as cm:
                require_local_operator(r)
            self.assertEqual(cm.exception.status_code, 403)

    def test_disabled(self):
        with patch.dict(os.environ, {"SHOPEE_OPERATOR_TOKEN": ""}):
            self.assertEqual(operator_page_token(self.request()), "")
            with self.assertRaises(HTTPException):
                require_local_operator(self.request())

    def test_content_type(self):
        with self.assertRaises(HTTPException) as cm:
            require_local_operator(self.request(content_type="text/plain"))
        self.assertEqual(cm.exception.status_code, 415)

    def test_attestation_and_limits(self):
        r=self.request(body={"attested":True,"rows":[{}]})
        self.assertEqual(asyncio.run(read_import_payload(r)), [{}])
        for body in ({"attested":False,"rows":[{}]}, {"attested":True,"rows":[]},
                     {"attested":True,"rows":[{}]*1001}):
            with self.assertRaises(HTTPException):
                asyncio.run(read_import_payload(self.request(body=body)))
        with self.assertRaises(HTTPException) as cm:
            asyncio.run(read_import_payload(self.request(body={"attested":True,"rows":["x"*1048576]})))
        self.assertEqual(cm.exception.status_code,413)

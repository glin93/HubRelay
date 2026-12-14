import asyncio
import hashlib
import os
import tempfile
import unittest
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from hubrelay import Artifact, Refused
import iroh
import relay_net as net
import relay_tls
from relay_mirrors import normalize, Mirror


class Mirrors(unittest.TestCase):
    def test_urls(self):
        for raw in [
            "http://mirror",
            "https://a@mirror",
            "https://test.example?token=x",
            "https://m/#hash",
        ]:
            with self.assertRaises(Refused):
                normalize(raw)
        self.assertEqual(
            normalize("https://MIRROR.example/prefix/"), "https://mirror.example/prefix"
        )

    def test_concurrent_tls(self):
        data = os.urandom(4 * net.CHUNK + 761)
        item = Artifact("test.safetensors", len(data), hashlib.sha256(data).hexdigest())
        requests = []

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_):
                pass

            def do_GET(self):
                start, end = map(int, self.headers["Range"].split("=")[1].split("-"))
                requests.append(
                    (self.server.server_port, start, self.headers, self.path)
                )
                if self.server.fails(start):
                    self.send_error(503)
                    return
                time.sleep(0.04)
                self.send_response(206)
                self.send_header("Content-Length", str(end - start + 1))
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
                self.end_headers()
                self.wfile.write(data[start : end + 1])

        def create(fails):
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            server.socket = relay_tls.context(iroh.SecretKey.generate()).wrap_socket(
                server.socket, server_side=True
            )
            server.fails = fails
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            return server

        a = create(lambda i: i >= net.CHUNK)
        b = create(lambda i: False)
        # Only these temporary loopback servers use test certificates.
        ctx = ssl._create_unverified_context()

        def run(path, servers):
            ms = [
                Mirror(
                    f"https://127.0.0.1:{s.server_port}",
                    "demo/files",
                    "dataset",
                    "a" * 40,
                    item,
                    ctx,
                )
                for s in servers
            ]
            return asyncio.run(net.fetch(None, [], path, item, mirrors=ms))

        with (
            tempfile.TemporaryDirectory() as d,
            patch.dict(
                os.environ, HF_TOKEN="test_secret", MODELSCOPE_API_TOKEN="test_secret"
            ),
        ):
            path = Path(d)
            self.assertIsNone(run(path, [a]))
            self.assertFalse((path / item.sha256).exists())
            requests.clear()
            a.fails = lambda i: i >= net.CHUNK * 2
            result = run(path, [a, b])
            self.assertEqual(result["resumed_bytes"], net.CHUNK)
            self.assertEqual(set(result["parts"]), {"mirror-1", "mirror-2"})
            self.assertEqual((path / item.sha256).read_bytes(), data)
            self.assertNotIn(0, [r[1] for r in requests])
            for _, _, headers, url in requests:
                self.assertFalse(headers.get("Authorization") or headers.get("Cookie"))
                self.assertTrue(
                    url.startswith("/datasets/demo/files/resolve/" + "a" * 40)
                )

    def test_mirror_bootstrap(self):
        from relay_mirrors import descriptor, verify_descriptor
        from cryptography.exceptions import InvalidSignature

        key = iroh.SecretKey.generate()
        url = "https://mirror.example"
        doc = descriptor(url, key, [], 100)
        self.assertEqual(
            verify_descriptor(url, doc, 102), [key.public().to_bytes().hex()]
        )
        with self.assertRaises(Refused):
            verify_descriptor("https://wrong.example", doc, 102)
        with self.assertRaises(Refused):
            verify_descriptor(url, doc, 100 + 86400 * 30)
        doc["body"]["routers"].append("1" * 64)
        with self.assertRaises(InvalidSignature):
            verify_descriptor(url, doc, 102)

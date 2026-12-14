import asyncio
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from functools import partial
import iroh
import relay_net as net
from hubrelay import Artifact
import relay_tls


@unittest.skipUnless(os.getenv("HUBRELAY_TEST_NETWORK") == "1", "opt-in loopback")
class Transport(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)
        self.data = os.urandom(net.CHUNK * 2 + 39)
        self.item = Artifact(
            "test.safetensors", len(self.data), hashlib.sha256(self.data).hexdigest()
        )
        path = self.cache / "fixture"
        path.write_bytes(self.data)
        self.obj = {self.item.sha256: (path, len(self.data))}
        self.key = iroh.SecretKey.generate()
        self.client = iroh.SecretKey.generate()
        self.allow = {self.client.public().to_bytes().hex()}
        self.ep = await net.endpoint(self.key, "127.0.0.1:0", True)
        self.addAsyncCleanup(self.ep.close)
        self.addr = self.ep.bound_sockets()[0]
        self.peer = f"iroh://{self.ep.id().to_bytes().hex()}@{self.addr}"
        self.tls = await relay_tls.listen(
            self.addr,
            self.key,
            self.allow,
            net.REQUEST,
            partial(net.response, self.obj),
        )
        self.addAsyncCleanup(self.tls.wait_closed)
        self.addCleanup(self.tls.close)
        self.down = await net.endpoint(self.client, "127.0.0.1:0")
        self.addAsyncCleanup(self.down.close)
        self.server = asyncio.create_task(net.serve(self.ep, self.allow, self.obj))

    async def asyncTearDown(self):
        self.server.cancel()
        await asyncio.gather(self.server, return_exceptions=True)

    async def test_quic(self):
        row = await net.fetch(self.down, [self.peer], self.cache, self.item)
        self.assertEqual(row["source"], "quic")
        self.assertEqual((self.cache / self.item.sha256).read_bytes(), self.data)

    async def test_deny(self):
        self.allow.clear()
        self.assertIsNone(
            await net.fetch(self.down, [self.peer], self.cache, self.item)
        )
        self.assertIsNone(
            await net.fetch(None, [self.peer], self.cache, self.item, self.client)
        )

    async def test_tls_pinning(self):
        wrong = f"iroh://{self.client.public().to_bytes().hex()}@{self.addr}"
        self.assertIsNone(
            await net.fetch(None, [wrong], self.cache, self.item, self.client)
        )

    async def test_resume(self):
        orig = net.request

        async def fail(c, d, i, n):
            if i == 1:
                raise ConnectionResetError()
            return await orig(c, d, i, n)

        with patch.object(net, "request", fail):
            self.assertIsNone(
                await net.fetch(self.down, [self.peer], self.cache, self.item)
            )
        row = await net.fetch(None, [self.peer], self.cache, self.item, self.client)
        self.assertEqual(row["source"], "tls")
        self.assertEqual(row["resumed_bytes"], net.CHUNK)
        self.assertEqual((self.cache / self.item.sha256).read_bytes(), self.data)

    async def test_peer_only_no_official_calls(self):
        import hubrelay as h
        from types import SimpleNamespace

        repo = "demo/files"
        proof = net.sign_catalog(
            self.key,
            repo,
            "model",
            {"hf_commit": "1" * 40, "ms_revision": "master"},
            [self.item],
        )
        self.obj[net.CATALOG, net.catalog_id(repo, "model")] = proof
        args = SimpleNamespace(
            repo=repo,
            peer=[self.peer],
            kind="model",
            transport="tls",
            mode="peers",
            action="pull",
            file="*.safetensors",
            revision=None,
            cache=self.cache,
            jobs=2,
            out=None,
        )
        with (
            patch.object(h, "hubs", side_effect=AssertionError),
            patch.object(h, "preflight", side_effect=AssertionError),
            patch.object(h, "from_origin", side_effect=AssertionError),
            patch.object(net, "identity", return_value=self.client),
        ):
            report = await h.run(args)
            self.assertEqual(report["alignment"], "bytes_match_witness")
            self.assertEqual(report["source_bytes"], {"tls": len(self.data)})
            self.assertEqual((self.cache / self.item.sha256).read_bytes(), self.data)
        self.obj[net.CATALOG, net.catalog_id(repo, "model")] = (
            b"!" + proof[1:] if proof[0] != 33 else b"0" + proof[1:]
        )
        with self.assertRaises(h.Refused):
            await net.catalog(
                self.down, self.client, [self.peer], repo, "model", "auto"
            )

    async def test_multiple_peers(self):
        second = iroh.SecretKey.generate()
        server = await relay_tls.listen(
            "127.0.0.1:0",
            second,
            self.allow,
            net.REQUEST,
            partial(net.response, self.obj),
        )
        async with server:
            peer2 = f"iroh://{second.public().to_bytes().hex()}@127.0.0.1:{server.sockets[0].getsockname()[1]}"
            row = await net.fetch(
                None, [self.peer, peer2], self.cache, self.item, self.client
            )
            self.assertEqual(set(row["peer_bytes"]), {1, 2})
            self.assertEqual(sum(row["peer_bytes"].values()), len(self.data))

    async def test_discover(self):
        import relay_discovery as lan

        z = await asyncio.to_thread(
            lan.announce, self.addr, self.key.public().to_bytes().hex()
        )
        try:
            found = await asyncio.to_thread(lan.discover, "127.0.0.1")
            self.assertIn(self.peer, found)
            self.assertIn(self.peer, lan.candidates([], found, False))
            self.assertNotIn(self.peer, lan.candidates([], found, True))
            self.assertIn(self.peer, lan.candidates([self.peer], found, True))
        finally:
            await asyncio.to_thread(z.close)

from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import http.client
import unittest
from unittest.mock import patch
import hashlib
import json

import iroh
from hubrelay import Artifact, Refused
import relay_mirrors as mirrors
import relay_core as core
import relay_station as station
import relay_net as net


class Core(unittest.TestCase):
    def test_local_api(self):
        with (
            TemporaryDirectory() as folder,
            core.server(0, Path(folder), True) as server,
        ):
            threading.Thread(target=server.serve_forever, daemon=True).start()
            c = http.client.HTTPConnection(server.host)

            def call(path, headers):
                c.request("GET", path, headers=headers)
                r = c.getresponse()
                data = r.read()
                return r.status, data

            try:
                headers = {"Authorization": "Bearer " + server.token}
                self.assertEqual(call("/v1/info", {})[0], 401)
                self.assertEqual(
                    call("/v1/info", headers | {"Origin": "https://example.org"})[0],
                    403,
                )
                self.assertEqual(
                    call("/v1/jobs", headers | {"Host": "example.org"})[0], 403
                )
                self.assertEqual(json.loads(call("/v1/info", headers)[1])["api"], 1)
                self.assertNotIn(server.token.encode(), call("/", {})[1])
                self.assertEqual(call("/../launch.py", headers)[0], 404)
                with self.assertRaises(ValueError):
                    core.arguments(
                        {"action": "pull", "repo": "x/y", "options": {"bogus": "flag"}},
                        Path(folder),
                    )
            finally:
                c.close()
                server.shutdown()

    def test_station(self):
        with TemporaryDirectory() as folder:
            data = b"public"
            path = Path(folder) / "x.safetensors"
            path.write_bytes(data)
            item = Artifact(path.name, len(data), hashlib.sha256(data).hexdigest())
            config = [
                {"repo": "a/b", "file": "*.safetensors", "directory": folder},
                {"repo": "a/c", "file": "*.safetensors", "directory": folder},
            ]
            k = iroh.SecretKey.generate()
            with (
                patch.object(
                    station,
                    "hubs",
                    return_value=(
                        {
                            "hf_commit": "a" * 40,
                            "ms_revision": "master",
                            "excluded": {},
                        },
                        [item],
                    ),
                ),
                patch.object(station, "preflight"),
            ):
                objects, topics = station.index(config, k)
                self.assertEqual((len(objects), len(topics)), (3, 2))
                self.assertIn((net.CATALOG, net.catalog_id("a/b", "model")), objects)
                path.write_bytes(b"edited")
                with self.assertRaises(Refused):
                    station.index(config, k)

    def test_promote(self):
        with TemporaryDirectory() as folder, patch("relay_ui.result"):
            home = Path(folder)
            mirrors.configure(["add", "https://a.example", "https://b.example"], home)
            mirrors.configure(["primary", "https://b.example"], home)
            self.assertEqual(
                mirrors.urls(home), ["https://b.example", "https://a.example"]
            )

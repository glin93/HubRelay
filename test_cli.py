"""Isolated SDK credential and UI wire-format regression tests."""

import io
from contextlib import redirect_stdout
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import huggingface_hub.constants as hf
from modelscope_hub import HubApi
import launch
import relay_ui as ui


class Commands(unittest.TestCase):
    def setUp(self):
        t = TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.enterContext(patch.object(launch, "HOME", self.root))
        self.enterContext(
            patch.object(hf, "HF_TOKEN_PATH", str(self.root / "hf/token"))
        )
        self.enterContext(
            patch.object(
                hf, "HF_STORED_TOKENS_PATH", str(self.root / "hf/stored_tokens")
            )
        )
        self.enterContext(
            patch.dict(os.environ, {"MODELSCOPE_HOME": str(self.root / "ms")})
        )
        self.enterContext(patch.object(ui, "events", True))

    def execute(self, command, args):
        out = io.StringIO()
        with (
            redirect_stdout(out),
            patch("sys.stdin", io.StringIO("test-only-placeholder\n")),
        ):
            launch.utility(command, args)
        self.assertNotIn("test-only-placeholder", out.getvalue())
        obj = json.loads(out.getvalue())
        self.assertEqual((obj["v"], obj["event"]), (1, "result"))
        return obj["data"]

    def test_hf_persist_isolated(self):
        with patch("huggingface_hub.hf_api.whoami", return_value={"name": "fixture"}):
            self.assertTrue(self.execute("login", ["hf", "--stdin"])["saved"])
        token = self.root / "hf/token"
        self.assertEqual(token.read_text(), "test-only-placeholder")
        self.assertEqual(token.stat().st_mode & 0o777, 0o600)
        self.assertTrue(self.execute("status", [])["platforms"]["hf"]["saved"])
        self.assertFalse(self.execute("logout", ["hf"])["saved"])

    def test_ms_persist_isolated(self):
        from requests.cookies import RequestsCookieJar

        jar = RequestsCookieJar()
        jar.set(
            "m_session_id", "test-only-placeholder", domain="modelscope.cn", path="/"
        )
        with (
            patch(
                "modelscope_hub._legacy_api.LegacyClient.login",
                return_value=({"Username": "fixture"}, jar),
            ),
            patch.object(
                HubApi, "whoami", return_value=SimpleNamespace(username="fixture")
            ),
        ):
            self.assertTrue(self.execute("login", ["ms", "--stdin"])["saved"])
        self.assertTrue(self.execute("status", [])["platforms"]["ms"]["saved"])
        self.assertFalse(self.execute("logout", ["ms"])["saved"])

    def test_peer_configuration(self):
        key = self.execute("peer", ["id"])["node_id"]
        uri = f"iroh://{key}@127.0.0.1:7341"
        self.execute("peer", ["add", uri])
        self.assertEqual(self.execute("peer", ["add", uri])["peers"], [uri])
        self.assertEqual(self.execute("peer", ["remove", uri])["peers"], [])

    def test_keychain_is_separate(self):
        with (
            patch("launch.vault") as keyring,
            patch("hubrelay.HfApi.whoami", return_value={"name": "test"}),
        ):
            self.assertTrue(
                self.execute("login", ["hf", "--stdin", "--keychain"])["saved"]
            )
            keyring.return_value.set_password.assert_called_once()
            self.assertFalse((self.root / "hf" / "token").exists())
            self.assertEqual(
                self.execute("status", [])["platforms"]["hf"]["storage"], "keychain"
            )
            self.assertFalse(self.execute("logout", ["hf"])["saved"])
            keyring.return_value.delete_password.assert_called_once()

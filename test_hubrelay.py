import hashlib
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch
from contextlib import redirect_stdout, redirect_stderr
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import hubrelay as h
import witness as w

REPO = "example/public"
REV = "1" * 40
DATA = b"sample artifact" * 1000
FILE = h.Artifact("model.safetensors", len(DATA), hashlib.sha256(DATA).hexdigest())


class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.local = self.root / FILE.path
        self.local.write_bytes(DATA)
        self.key = Ed25519PrivateKey.generate()
        self.pin = self.key.public_key().public_bytes_raw().hex()
        self.proof = w.attest(self.key, "hf", "model", REPO, REV, [FILE], self.root)
        self.a = NS(
            id=REPO,
            private=False,
            gated=False,
            disabled=False,
            sha=REV,
            card_data={"license": "apache-2.0"},
            siblings=[NS(rfilename=FILE.path, size=FILE.size, lfs=FILE)],
        )
        self.b = dict(
            id=REPO,
            private=False,
            gated=False,
            visibility="public",
            license="apache-2.0",
        )
        self.msfile = NS(
            is_dir=False, path=FILE.path, size=FILE.size, sha256=FILE.sha256
        )

    def check(self, rev=REV):
        return w.validate(self.proof, self.pin, "hf", "model", REPO, rev, self.root)

    def test_witness_forwarded_twice(self):
        self.proof = json.loads(json.dumps(json.loads(json.dumps(self.proof))))
        self.assertTrue(self.check()["matched_witness"])
        self.assertFalse(self.check()["access_granted_by_proof"])

    def test_stale_proof(self):
        with patch.object(
            w.time, "time", return_value=self.proof["statement"]["observed_at"] + 61
        ):
            with self.assertRaises(h.Refused):
                w.validate(
                    self.proof,
                    self.pin,
                    "hf",
                    "model",
                    REPO,
                    REV,
                    self.root,
                    max_age=60,
                )

    def test_changed_byte(self):
        self.local.write_bytes(b"T" + DATA[1:])
        with self.assertRaises(h.Refused):
            self.check()
        with self.assertRaises(h.Refused):
            w.attest(self.key, "hf", "model", REPO, REV, [FILE], self.root)

    def test_substitution(self):
        with self.assertRaises(h.Refused):
            self.check("2" * 40)
        self.proof["statement"]["revision"] = "2" * 40
        with self.assertRaises(InvalidSignature):
            self.check("2" * 40)

    def test_other_key(self):
        self.pin = Ed25519PrivateKey.generate().public_key().public_bytes_raw().hex()
        with self.assertRaises(InvalidSignature):
            self.check()

    def test_authenticated_adapters(self):
        with patch.object(w, "HfApi") as hf, patch.object(w, "preflight") as head:
            hf.return_value.repo_info.return_value = self.a
            self.assertEqual(
                w.official("hf", REPO, "model", [FILE.path]), (REV, [FILE])
            )
            hf.return_value.auth_check.assert_called_once()
            head.assert_called_once()
        with patch.object(w, "HubApi") as ms:
            api = ms.return_value
            api.get_dataset.return_value = self.b
            api.list_repo_revisions.return_value = [{"Revision": "master"}]
            api.list_repo_files.return_value = [self.msfile]
            self.assertEqual(
                w.official("ms", REPO, "dataset", [FILE.path]), ("master", [FILE])
            )
            api.whoami.assert_called_once()

    def test_bad_length_and_path(self):
        for bad in [b"", DATA[:-1], DATA + b"x"]:
            with self.assertRaises(h.Refused):
                h.verify(io.BytesIO(bad), FILE)
        for name in ["../x", "/x", "a/../../b", "a\\b"]:
            with self.assertRaises(h.Refused):
                h.Artifact(name, 1, FILE.sha256)

    def test_gated_or_unclear(self):
        for changes in [
            dict(gated=True),
            dict(private=True),
            dict(visibility=None),
            dict(license=None),
        ]:
            with self.assertRaises(h.Refused):
                h.compare(self.a, self.b | changes, [self.msfile], REPO, REV)
        self.a.gated = "manual"
        with self.assertRaises(h.Refused):
            h.compare(self.a, self.b, [self.msfile], REPO, REV)

    def test_dual_conflict(self):
        self.msfile.sha256 = "0" * 64
        evidence, items = h.compare(self.a, self.b, [self.msfile], REPO, REV)
        self.assertEqual(items, [])
        self.assertIn(FILE.path, evidence["excluded"])

    def run_cli(self, *args):
        stdout = io.StringIO()
        with (
            patch("sys.argv", ["hubrelay", *map(str, args)]),
            redirect_stdout(stdout),
            redirect_stderr(io.StringIO()),
        ):
            h.main()
        return stdout.getvalue()

    def test_refusal_before_peer(self):
        with (
            patch.object(h, "hubs", return_value=({"hf_commit": REV}, [FILE])),
            patch.object(h, "preflight", side_effect=PermissionError),
            patch.object(h, "obtain") as obtain,
        ):
            with self.assertRaises(PermissionError):
                self.run_cli(
                    "pull", REPO, "--peer", "ssh://example", "--out", self.root / "out"
                )
            obtain.assert_not_called()

    def test_two_hops_reject_bad_peer(self):
        a, b, c, wrong = [self.root / x for x in "abcw"]
        wrong.mkdir()
        (wrong / FILE.sha256).write_bytes(b"Z" + DATA[1:])
        meta = h.compare(self.a, self.b, [self.msfile], REPO, REV)
        with patch.object(h, "hubs", return_value=meta), patch.object(h, "preflight"):
            self.run_cli("import", REPO, "--from-dir", self.root, "--cache", a)
            r = self.run_cli(
                "pull",
                REPO,
                "--peer",
                wrong,
                "--peer",
                a,
                "--cache",
                b,
                "--out",
                self.root / "out1",
                "--json",
            )
            self.assertEqual(json.loads(r)["files"][0]["source"], "peer-2")
            self.run_cli(
                "pull", REPO, "--peer", b, "--cache", c, "--out", self.root / "out2"
            )
            self.assertEqual((self.root / "out2" / FILE.path).read_bytes(), DATA)
            self.assertIn(
                "本地文件已与双源对齐",
                self.run_cli("check", REPO, "--from-dir", self.root / "out2"),
            )
            with self.assertRaises(h.Refused):
                self.run_cli(
                    "pull",
                    REPO,
                    "--peer",
                    wrong,
                    "--mode",
                    "live",
                    "--cache",
                    self.root / "empty",
                    "--out",
                    self.root / "bad",
                )
            self.assertFalse((self.root / "bad").exists())

    def test_cli_sign_and_verify(self):
        key = self.root / "key"
        proof = self.root / "proof"
        args = [REPO, "--source", "hf", "--dir", str(self.root), "--proof", str(proof)]
        with (
            patch.object(w, "getpass", return_value="test-only"),
            patch.object(w, "official", return_value=(REV, [FILE])),
        ):

            def run(*cmd):
                output = io.StringIO()
                with patch("sys.argv", ["witness", *cmd]), redirect_stdout(output):
                    w.main()
                return output.getvalue()

            pin = run("keygen", str(key)).strip()
            run("attest", *args, "--file", FILE.path, "--key", str(key))
            self.assertIn(
                "见证签名有效", run("verify", *args, "--revision", REV, "--trust", pin)
            )

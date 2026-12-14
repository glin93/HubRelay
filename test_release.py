import tempfile
import unittest
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import relay_release as r
from unittest.mock import patch


class Release(unittest.TestCase):
    def test_threshold_and_history(self):
        with tempfile.TemporaryDirectory() as d:
            file = Path(d) / "app"
            file.write_bytes(b"release")
            keys = [Ed25519PrivateKey.generate() for _ in range(5)]
            policy = r.root([r.public(k) for k in keys], 3)
            pin = r.fingerprint(policy)
            history = []
            for ver in ("0.1.0", "0.2.0"):
                body = r.prepare(policy, history, ver, [file], 1)
                sigs = [r.sign(k, body) for k in keys[:3]]
                history.append({"body": body, "signatures": sigs})
            tip = r.verify(policy, history, pin, file, r.checkpoint(history[:1]))
            self.assertEqual(tip["count"], 2)
            with self.assertRaises(r.ReleaseError):
                r.verify(policy, history[:1], pin, file, tip)
            with self.assertRaises(r.ReleaseError):
                r.verify(policy, history, "f" * 64, file)
            with patch.object(r.time, "time", return_value=body["expires"] + 1):
                with self.assertRaises(r.ReleaseError):
                    r.verify(policy, history, pin, file)
            file.write_bytes(b"modified")
            with self.assertRaises(r.ReleaseError):
                r.verify(policy, history, pin, file)
            history[-1]["signatures"] = sigs[:2]
            with self.assertRaises(r.ReleaseError):
                r.audit(policy, history, pin)
            history[-1]["signatures"].append(sigs[0])
            with self.assertRaises(r.ReleaseError):
                r.audit(policy, history, pin)

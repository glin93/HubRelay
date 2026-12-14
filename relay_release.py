"""Offline release ceremonies. This module has no dependency on the download engine."""

import argparse
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from filelock import FileLock

PREFIX = b"HubRelay release 1\x00"


class ReleaseError(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise ReleaseError(message)


def canonical(value):
    return json.dumps(
        value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False
    ).encode()


def sha(b):
    return hashlib.sha256(b).hexdigest()


def tree(leaves):
    if not leaves:
        return sha(b"")
    if len(leaves) == 1:
        return sha(b"\x00" + leaves[0])
    split = 1 << ((len(leaves) - 1).bit_length() - 1)
    return sha(
        b"\x01"
        + bytes.fromhex(tree(leaves[:split]))
        + bytes.fromhex(tree(leaves[split:]))
    )


def version(value):
    require(
        re.fullmatch(r"(0|[1-9][0-9]{0,8})(\.(0|[1-9][0-9]{0,8})){2}", value),
        "Invalid version",
    )
    return tuple(map(int, value.split(".")))


def root(keys, threshold):
    require(
        type(threshold) is int
        and 1 <= threshold <= len(keys) <= 32
        and len(set(keys)) == len(keys),
        "Invalid threshold or duplicate keys",
    )
    for k in keys:
        require(re.fullmatch("[a-f0-9]{64}", k), "Invalid key")
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(k))
    return {"format": "hubrelay-root-1", "keys": sorted(keys), "threshold": threshold}


def fingerprint(policy):
    require(policy == root(policy["keys"], policy["threshold"]), "Invalid trust root")
    return sha(canonical(policy))


def public(key):
    return key.public_key().public_bytes_raw().hex()


def describe(path):
    with path.open("rb") as f:
        return {
            "name": path.name,
            "size": path.stat().st_size,
            "sha256": hashlib.file_digest(f, "sha256").hexdigest(),
        }


def checkpoint(history):
    leaves = [canonical(r["body"]) for r in history]
    return {
        "count": len(leaves),
        "head": sha(leaves[-1]) if leaves else "0" * 64,
        "merkle": tree(leaves),
    }


def prepare(policy, history, ver, files, days):
    version(ver)
    require(
        len(set(p.name for p in files)) == len(files) and files and 1 <= days <= 365,
        "Invalid files or lifetime",
    )
    return {
        "root": fingerprint(policy),
        "version": ver,
        "previous": checkpoint(history),
        "expires": int(time.time()) + 86400 * days,
        "files": [describe(p) for p in files],
    }


def sign(key, body):
    return {"key": public(key), "sig": key.sign(PREFIX + canonical(body)).hex()}


def audit(policy, history, pin, minimum=None):
    require(fingerprint(policy) == pin, "Unexpected root")
    prior = (-1, -1, -1)
    leaves = []
    for record in history:
        body = record["body"]
        require(
            body["root"] == pin
            and body["previous"]
            == {
                "count": len(leaves),
                "head": sha(leaves[-1]) if leaves else "0" * 64,
                "merkle": tree(leaves),
            },
            "Broken log chain",
        )
        require(version(body["version"]) > prior, "Version rollback")
        prior = version(body["version"])
        require(type(body["expires"]) is int and body["files"], "Invalid manifest")
        signed = set()
        for row in record["signatures"]:
            pub = row["key"]
            require(
                pub in policy["keys"] and pub not in signed,
                "Unexpected or repeated signer",
            )
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(pub)).verify(
                bytes.fromhex(row["sig"]), PREFIX + canonical(body)
            )
            signed.add(pub)
        require(len(signed) >= policy["threshold"], "Insufficient signers")
        leaves.append(canonical(body))
    if minimum:
        n = minimum["count"]
        require(
            0 < n <= len(history) and checkpoint(history[:n]) == minimum,
            "Rollback or fork detected",
        )
    return checkpoint(history)


def verify(policy, history, pin, artifact, minimum=None):
    tip = audit(policy, history, pin, minimum)
    require(
        history and history[-1]["body"]["expires"] > time.time(),
        "Release metadata expired",
    )
    require(describe(artifact) in history[-1]["body"]["files"], "Artifact mismatch")
    return tip


def load(path):
    return json.loads(path.read_bytes())


def write(path, value, replace=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        f.write(canonical(value) + b"\n")
        f.flush()
        os.fsync(f.fileno())
    try:
        if replace:
            os.replace(tmp, path)
        else:
            os.link(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def anchor(action, tip, submit):
    require(set(load(tip)) == {"head", "merkle", "count"}, "Expected checkpoint")
    require(action == "verify" or submit, "Explicit --submit required for timestamping")
    path = tip if action == "stamp" else Path(str(tip) + ".ots")
    proc = subprocess.run(
        ["ots", action, str(path.absolute())],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=120,
    )
    require(proc.returncode == 0, "OpenTimestamps failed or is pending")
    return {
        "operation": action,
        "status": "verified"
        if action == "verify"
        else "submitted"
        if action == "stamp"
        else "upgraded",
        "proof": str(tip) + ".ots",
    }


def command(argv):
    p = argparse.ArgumentParser(prog="hubrelay release")
    sub = p.add_subparsers(dest="op", required=True)
    gen = sub.add_parser("keygen")
    gen.add_argument("key", type=Path)
    r = sub.add_parser("root")
    r.add_argument("--threshold", required=True, type=int)
    r.add_argument("--out", required=True, type=Path)
    r.add_argument("keys", nargs="+")
    draft = sub.add_parser("prepare")
    draft.add_argument("--out", type=Path, required=True)
    draft.add_argument("--version", required=True)
    draft.add_argument("--days", type=int, default=30)
    draft.add_argument("files", type=Path, nargs="+")
    s = sub.add_parser("sign")
    s.add_argument("--key", type=Path, required=True)
    s.add_argument("--out", type=Path, required=True)
    s.add_argument("files", type=Path, nargs="+")
    a = sub.add_parser("append")
    a.add_argument("signatures", type=Path, nargs="+")
    a.add_argument("--checkpoint", required=True, type=Path)
    v = sub.add_parser("verify")
    v.add_argument("artifact", type=Path)
    v.add_argument("--state", type=Path, required=True)
    for cmd in [draft, s, a, v]:
        cmd.add_argument("--policy", type=Path, required=True)
        cmd.add_argument("--pin", required=True)
        cmd.add_argument("--log", type=Path, required=True)
    for cmd in (s, a):
        cmd.add_argument("--manifest", type=Path, required=True)
    ts = sub.add_parser("anchor")
    ts.add_argument("action", choices=["stamp", "upgrade", "verify"])
    ts.add_argument("checkpoint", type=Path)
    ts.add_argument("--submit", action="store_true")
    args = p.parse_args(argv)
    if args.op == "anchor":
        return anchor(args.action, args.checkpoint, args.submit)
    if args.op == "keygen":
        pw = getpass.getpass("New release key passphrase: ")
        require(pw and pw == getpass.getpass("Repeat: "), "Mismatched passphrases")
        key = Ed25519PrivateKey.generate()
        with os.fdopen(
            os.open(args.key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
        ) as f:
            f.write(
                key.private_bytes(
                    serialization.Encoding.PEM,
                    serialization.PrivateFormat.PKCS8,
                    serialization.BestAvailableEncryption(pw.encode()),
                )
            )
        return {"public": public(key)}
    if args.op == "root":
        policy = root(args.keys, args.threshold)
        write(args.out, policy)
        return {"pin": fingerprint(policy)}
    policy = load(args.policy)
    if args.op == "verify":
        args.state.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with FileLock(str(args.state) + ".lock", timeout=5):
            history = load(args.log)
            tip = verify(
                policy,
                history,
                args.pin,
                args.artifact,
                load(args.state) if args.state.exists() else None,
            )
            write(args.state, tip, True)
            return {
                "verified": True,
                "version": history[-1]["body"]["version"],
                "checkpoint": tip,
            }
    with FileLock(str(args.log) + ".lock", timeout=5):
        history = load(args.log) if args.log.exists() else []
        tip = audit(policy, history, args.pin)
        if args.op == "prepare":
            body = prepare(policy, history, args.version, args.files, args.days)
            write(args.out, body)
            return body
        body = load(args.manifest)
        require(
            body["root"] == args.pin
            and body["previous"] == tip
            and body["expires"] > time.time(),
            "Check manifest expiry and previous checkpoint",
        )
        if args.op == "sign":
            require(
                [describe(p) for p in args.files] == body["files"], "Artifact mismatch"
            )
            key = serialization.load_pem_private_key(
                args.key.read_bytes(),
                getpass.getpass("Release key passphrase: ").encode(),
            )
            require(public(key) in policy["keys"], "Not a signer")
            write(args.out, sign(key, body))
            return {"signed": public(key), "version": body["version"]}
        history.append(
            {"body": body, "signatures": [load(path) for path in args.signatures]}
        )
        tip = audit(policy, history, args.pin)
        require(not args.checkpoint.exists(), "Use a new checkpoint path")
        write(args.log, history, True)
        write(args.checkpoint, tip)
        return tip


def main(argv):
    from relay_ui import result

    result(command(argv))


if __name__ == "__main__":
    import sys

    print(json.dumps(command(sys.argv[1:])))

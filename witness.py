"""A personal observation of a Hub artifact. This is never a download credential."""

import argparse
from dataclasses import asdict
from getpass import getpass
import json
import os
from pathlib import Path
import re
import sys
import time

from cryptography.hazmat.primitives import serialization as keys
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from hubrelay import (
    Artifact,
    HF,
    MS,
    HfApi,
    HubApi,
    Refused,
    ms_listing,
    need,
    preflight,
    unique,
    verify,
)

DOMAIN = b"hubrelay/witness/v1\x00"


def keygen(path):
    password = getpass("New signing key passphrase: ")
    need(
        password and password == getpass("Repeat passphrase: "),
        "Passphrases must match",
    )
    key = Ed25519PrivateKey.generate()
    pem = key.private_bytes(
        keys.Encoding.PEM,
        keys.PrivateFormat.PKCS8,
        keys.BestAvailableEncryption(password.encode()),
    )
    with os.fdopen(
        os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
    ) as f:
        f.write(pem)
    print(key.public_key().public_bytes_raw().hex())


def official(source, repo, kind, names):
    """Authenticated metadata only. No file bytes or bearer secrets go into a statement."""
    if source == "hf":
        need(
            os.environ.get("HF_ENDPOINT", HF).rstrip("/") == HF,
            "Custom HF endpoint disabled",
        )
        api = HfApi(endpoint=HF, token=True)
        need(api.whoami(token=True).get("name"), "Run hf auth login")
        api.auth_check(repo, repo_type=kind, token=True)
        info = api.repo_info(repo, repo_type=kind, files_metadata=True, token=True)
        need(
            info.id == repo and re.fullmatch(r"[0-9a-f]{40}", info.sha),
            "Unexpected HF revision",
        )
        by_name = unique(info.siblings, lambda f: f.rfilename)
        items = []
        for name in names:
            f = by_name.get(name)
            need(
                f and f.lfs and f.lfs.size == f.size, "Need an HF LFS file with SHA-256"
            )
            item = Artifact(name, f.size, f.lfs.sha256)
            preflight(repo, kind, info.sha, item, token=True)
            items.append(item)
        return info.sha, items
    need(source == "ms", "Unknown source")
    api = HubApi(endpoint=MS)
    need(api.whoami().username, "Run ms-hub login")
    info = (api.get_model if kind == "model" else api.get_dataset)(repo)
    need(info["id"] == repo, "Unexpected MS repo")
    rev, listing = ms_listing(api, repo, kind)
    by_name = unique((f for f in listing if not f.is_dir), lambda f: f.path)
    items = []
    for name in names:
        f = by_name.get(name)
        need(f and f.sha256, "Need a ModelScope file with SHA-256")
        items.append(Artifact(name, f.size, f.sha256))
    return rev, items


def check_files(folder, items):
    for item in items:
        with (folder / item.path).open("rb") as src:
            verify(src, item)


def encode(doc):
    return (
        DOMAIN
        + json.dumps(
            doc, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode()
    )


def attest(key, source, kind, repo, revision, items, folder):
    check_files(folder, items)
    doc = {
        "purpose": "content-witness-v1",
        "source": source,
        "kind": kind,
        "repo": repo,
        "revision": revision,
        "observed_at": int(time.time()),
        "files": [asdict(x) for x in items],
    }
    return {"statement": doc, "signature": key.sign(encode(doc)).hex()}


def validate(proof, pin, source, kind, repo, revision, folder, max_age=None):
    doc = proof["statement"]
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(pin)).verify(
        bytes.fromhex(proof["signature"]), encode(doc)
    )
    need(
        doc["purpose"] == "content-witness-v1"
        and (doc["source"], doc["kind"], doc["repo"], doc["revision"])
        == (source, kind, repo, revision),
        "Wrong statement or release",
    )
    if max_age is not None:
        age = int(time.time()) - doc["observed_at"]
        need(0 <= age <= max_age, "Witness timestamp outside accepted window")
    items = [Artifact(**row) for row in doc["files"]]
    need(items, "Empty statement")
    unique(items, lambda f: f.path)
    check_files(folder, items)
    return {
        "matched_witness": True,
        "signer": pin,
        "access_granted_by_proof": False,
        **{
            k: doc[k]
            for k in ("source", "kind", "repo", "revision", "observed_at", "files")
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("keygen").add_argument("key", type=Path)
    sign = sub.add_parser("attest")
    check = sub.add_parser("verify")
    for command in (sign, check):
        command.add_argument("repo")
        command.add_argument("--kind", choices=["model", "dataset"], default="model")
        command.add_argument("--source", choices=["hf", "ms"], required=True)
        command.add_argument("--dir", type=Path, required=True)
        command.add_argument("--proof", type=Path, required=True)
    sign.add_argument("--file", action="append", required=True)
    sign.add_argument("--key", type=Path, required=True)
    check.add_argument(
        "--trust",
        required=True,
        help="Trusted witness public key (hex), obtained independently",
    )
    check.add_argument("--revision", required=True)
    check.add_argument("--json", action="store_true")
    check.add_argument("--max-age", type=int, help="Maximum age in seconds")
    args = parser.parse_args()
    if args.action == "keygen":
        return keygen(args.key)
    need(re.fullmatch(r"[\w-][\w.-]*/[\w-][\w.-]*", args.repo), "Expected owner/repo")
    if args.action == "attest":
        rev, items = official(args.source, args.repo, args.kind, sorted(set(args.file)))
        key = keys.load_pem_private_key(
            args.key.read_bytes(), password=getpass("Signing key passphrase: ").encode()
        )
        need(isinstance(key, Ed25519PrivateKey), "Expected Ed25519")
        proof = attest(key, args.source, args.kind, args.repo, rev, items, args.dir)
        with args.proof.open("x") as out:
            json.dump(proof, out, indent=2)
        print(
            json.dumps(
                {"revision": rev, "signer": key.public_key().public_bytes_raw().hex()}
            )
        )
    else:
        proof = json.loads(args.proof.read_bytes())
        result = validate(
            proof,
            args.trust,
            args.source,
            args.kind,
            args.repo,
            args.revision,
            args.dir,
            args.max_age,
        )
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            print(f"{args.source}  {args.repo}  @ {args.revision}")
            print(f"见证签名有效 · 本地 {len(result['files'])} 个文件与见证清单一致")
            print(f"见证人公钥  {args.trust}")
            print("离线验真，未直接核对平台。签名不授予下载权限。")
            for item in result["files"]:
                print(item["sha256"], item["path"])


if __name__ == "__main__":
    try:
        main()
    except Refused as exc:
        sys.exit(str(exc))
    except Exception as exc:
        sys.exit(
            f"Stopped ({type(exc).__name__}). Check login, file paths, key and signature."
        )

"""Hugging Face compatible read-only mirrors, isolated from all SDK credentials."""

import argparse
import certifi
import http.client
import json
import os
import re
import ssl
import tempfile
from urllib.parse import quote, urlsplit, urljoin
from filelock import FileLock
from hubrelay import need, Refused, Artifact, HfApi, HF
import relay_ui as ui


def normalize(url):
    parts = urlsplit(url)
    need(
        parts.scheme == "https"
        and parts.hostname
        and parts.username is None
        and not parts.query
        and not parts.fragment
        and re.fullmatch(r"[a-zA-Z0-9.-]+(:[0-9]+)?", parts.netloc)
        and re.fullmatch(r"[/a-zA-Z0-9_.-]*", parts.path)
        and ".." not in parts.path,
        "Expected HTTPS mirror base, without credentials or query",
    )
    return "https://" + parts.netloc.lower() + parts.path.rstrip("/")


def urls(home):
    path = home / "mirrors.json"
    return (
        [normalize(x) for x in json.loads(path.read_bytes())] if path.exists() else []
    )


def configure(argv, home):
    p = argparse.ArgumentParser(prog="hubrelay mirror")
    p.add_argument(
        "action", choices=["list", "add", "remove", "primary", "bootstrap", "discover"]
    )
    p.add_argument("urls", nargs="*")
    p.add_argument("--out", help="New well-known metadata file")
    p.add_argument("--router", action="append", default=[])
    opts = p.parse_args(argv)
    if opts.action == "bootstrap":
        import time
        from relay_net import identity

        need(opts.out and len(opts.urls) == 1, "Provide one base URL and --out")
        doc = descriptor(opts.urls[0], identity(home), opts.router, int(time.time()))
        with open(opts.out, "x") as stream:
            json.dump(doc, stream, indent=2)
        return ui.result(doc)
    if opts.action == "discover":
        import asyncio

        ids = asyncio.run(discover([normalize(x) for x in opts.urls] or urls(home), []))
        return ui.result({"routers": ids, "auto_trust": False})
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    with FileLock(str(home / "mirrors.lock"), timeout=5):
        rows = urls(home)
        if opts.action != "list":
            need(opts.urls, "Provide at least one HTTPS base URL")
            need(
                opts.action != "primary" or len(opts.urls) == 1,
                "Select one primary mirror",
            )
            for raw in opts.urls:
                base = normalize(raw)
                if opts.action == "primary":
                    rows = [base] + [x for x in rows if x != base]
                if opts.action == "add" and base not in rows:
                    rows.append(base)
                if opts.action == "remove" and base in rows:
                    rows.remove(base)
            need(len(rows) <= 12, "At most 12 mirrors")
            with tempfile.NamedTemporaryFile(dir=home, delete=False, mode="w") as f:
                json.dump(rows, f)
            os.replace(f.name, home / "mirrors.json")
        ui.result({"mirrors": rows, "primary": rows[0] if rows else None})


def metadata(repo, kind, revision):
    api = HfApi(endpoint=HF)
    api.auth_check(repo, repo_type=kind)
    info = api.repo_info(repo, repo_type=kind, revision=revision, files_metadata=True)
    need(
        info.id == repo
        and info.private is False
        and info.gated is False
        and info.disabled is False
        and re.fullmatch("[a-f0-9]{40}", info.sha),
        "Public HF metadata required",
    )
    items = []
    skip = {}
    for f in info.siblings:
        if f.lfs and f.lfs.size == f.size and f.lfs.sha256:
            items.append(Artifact(f.rfilename, f.size, f.lfs.sha256))
        else:
            skip[f.rfilename] = "missing SHA-256"
    return {"hf_commit": info.sha, "ms_revision": None, "excluded": skip}, items


class Mirror:
    def __init__(self, base, repo, kind, revision, item, context=None):
        self.base = normalize(base)
        self.size = item.size
        prefix = "datasets/" if kind == "dataset" else ""
        self.url = (
            f"{self.base}/{prefix}{quote(repo)}/resolve/{revision}/{quote(item.path)}"
        )
        self.context = context or ssl.create_default_context(cafile=certifi.where())
        self.client = self.host = None
        self.resolved = self.url

    def close(self):
        if self.client:
            self.client.close()
        self.host = self.client = None

    def read(self, start, length):
        try:
            return self._read(start, length)
        except (OSError, http.client.HTTPException, ValueError, Refused) as exc:
            self.close()
            self.resolved = self.url
            raise Refused("Mirror unavailable or invalid HTTP range") from exc

    def _read(self, start, length):
        end = start + length - 1
        for _ in range(6):
            p = urlsplit(self.resolved)
            need(
                p.scheme == "https"
                and p.hostname
                and p.username is None
                and not p.fragment,
                "Unsafe redirect",
            )
            if self.host != p.netloc:
                self.close()
                self.client = http.client.HTTPSConnection(
                    p.hostname, p.port, timeout=15, context=self.context
                )
                self.host = p.netloc
            self.client.request(
                "GET",
                p.path + ("?" + p.query if p.query else ""),
                headers={
                    "Range": f"bytes={start}-{end}",
                    "Accept-Encoding": "identity",
                    "User-Agent": "HubRelay/0.2",
                },
            )
            r = self.client.getresponse()
            if r.status in (301, 302, 303, 307, 308):
                dest = r.getheader("Location")
                self.close()
                need(dest, "Missing redirect")
                self.resolved = urljoin(self.resolved, dest)
                continue
            need(
                r.status == 206
                and r.getheader("Content-Range") == f"bytes {start}-{end}/{self.size}",
                "Wrong range or total size",
            )
            need(
                r.getheader("Content-Encoding", "identity") == "identity"
                and r.getheader("Content-Length", str(length)) == str(length),
                "Invalid range encoding or size",
            )
            buf = r.read(length + 1)
            need(len(buf) == length, "Short response")
            return buf
        raise Refused("Too many redirects")


# A mirror introduces candidate routers, never a replacement trust root.
def descriptor(base, key, others, now):
    from relay_wan import valid, encode
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    me = key.public().to_bytes().hex()
    routers = list(dict.fromkeys([me, *others]))
    need(len(routers) <= 8 and all(map(valid, routers)), "Up to eight router IDs")
    body = {
        "format": "hubrelay-seeds-v1",
        "base": normalize(base),
        "routers": routers,
        "issued": now,
        "expires": now + 30 * 86400,
    }
    sig = Ed25519PrivateKey.from_private_bytes(key.to_bytes()).sign(
        b"hubrelay/seed/1" + encode(body)
    )
    return {"body": body, "signature": sig.hex()}


def verify_descriptor(base, doc, now):
    from relay_wan import valid, encode
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    body = doc["body"]
    ids = body["routers"]
    need(
        body["format"] == "hubrelay-seeds-v1" and body["base"] == normalize(base),
        "Wrong mirror",
    )
    need(
        type(body["expires"]) is int
        and type(body["issued"]) is int
        and body["issued"] <= now + 60
        and now < body["expires"] <= body["issued"] + 30 * 86400,
        "Expired mirror metadata",
    )
    need(
        isinstance(ids, list) and 1 <= len(ids) <= 8 and all(map(valid, ids)),
        "Invalid routers",
    )
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(ids[0])).verify(
        bytes.fromhex(doc["signature"]), b"hubrelay/seed/1" + encode(body)
    )
    return ids


def lookup(base, context=None):
    import time
    from relay_wan import FAILURES

    try:
        p = urlsplit(normalize(base))
        client = http.client.HTTPSConnection(
            p.hostname,
            p.port,
            timeout=3,
            context=context or ssl.create_default_context(cafile=certifi.where()),
        )
        try:
            client.request(
                "GET",
                p.path + "/.well-known/hubrelay.json",
                headers={"Accept": "application/json", "Accept-Encoding": "identity"},
            )
            response = client.getresponse()
            if response.status != 200:
                return []
            raw = response.read(16385)
            if len(raw) > 16384:
                return []
            return verify_descriptor(base, json.loads(raw), int(time.time()))
        finally:
            client.close()
    except FAILURES + (http.client.HTTPException, IndexError):
        return []


async def discover(bases, seeds):
    import asyncio

    if not bases:
        return seeds
    responses = await asyncio.gather(
        *(asyncio.to_thread(lookup, url) for url in bases[:12])
    )
    # Round-robin prevents one mirror's address list dominating the shortlist.
    ids = list(seeds)
    for i in range(8):
        ids.extend(rows[i] for rows in responses if i < len(rows))
    ids = list(dict.fromkeys(ids))[:16]
    ui.emit("discovery", mirrors=sum(bool(r) for r in responses), routers=len(ids))
    return ids

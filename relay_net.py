"""Local transports, with opt-in iroh WAN and provider discovery."""

import asyncio
import json
import time
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.exceptions import InvalidSignature
from dataclasses import asdict
import hashlib
import ipaddress
import os
import re
import struct

import iroh
import relay_tls
import relay_wan as wan_net
from functools import partial as bind_args
from filelock import FileLock
from hubrelay import need, verify, Refused, HEX, Artifact, unique
from relay_ui import emit

ALPN = b"hubrelay/1"
CHUNK = 4 * 1024 * 1024
REQUEST = struct.Struct("!32sI")
QUERY = (1 << 32) - 1
CATALOG = QUERY - 1
MAX_CATALOG = 8 * 1024 * 1024


def identity(home):
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = home / "node.key"
    with FileLock(str(home / "identity.lock"), timeout=5):
        if not path.exists():
            key = iroh.SecretKey.generate()
            with os.fdopen(
                os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
            ) as f:
                f.write(key.to_bytes())
        need(
            not path.is_symlink() and not (path.stat().st_mode & 0o077),
            "Node key must be private",
        )
        return iroh.SecretKey.from_bytes(path.read_bytes())


def address(text, bind=False):
    ip, sep, port = text.rpartition(":")
    need(
        sep and port.isdigit() and (0 if bind else 1) <= int(port) <= 65535,
        "Use IPv4:port",
    )
    addr = ipaddress.IPv4Address(ip)
    need(
        not addr.is_multicast and not addr.is_unspecified,
        "Specify a concrete IPv4 address",
    )
    return f"{addr}:{int(port)}"


def parse(peer):
    if peer.startswith("wan://") and wan_net.valid(peer[6:]):
        return wan_net.resolve(peer[6:])
    key, sep, addr = peer.removeprefix("iroh://").partition("@")
    need(sep and re.fullmatch(HEX, key), "Use iroh://<node-id>@<IPv4>:<port>")
    return iroh.EndpointAddr(
        iroh.EndpointId.from_bytes(bytes.fromhex(key)), None, [address(addr)]
    )


async def endpoint(key, bind="0.0.0.0:0", serve=False):
    return await iroh.Endpoint.bind(
        iroh.EndpointOptions(
            preset=iroh.preset_minimal(),
            bind_addr=bind,
            secret_key=key.to_bytes(),
            relay_mode=iroh.RelayMode.disabled(),
            alpns=[ALPN] if serve else [],
        )
    )


async def response(objects, digest, index):
    if index == CATALOG:
        return objects.get((CATALOG, digest.hex()), b"")
    entry = objects.get(digest.hex())
    if entry is None:
        return b""
    path, size, *identity = entry
    if index == QUERY:
        return struct.pack("!Q", size)
    if index * CHUNK >= size:
        return b""

    def load():
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as f:
            st = os.fstat(f.fileno())
            need(
                not identity or (st.st_dev, st.st_ino, st.st_mtime_ns) == identity[0],
                "Snapshot changed",
            )
            f.seek(index * CHUNK)
            return f.read(min(CHUNK, size - index * CHUNK))

    return await asyncio.to_thread(load)


async def _reply(stream, objects):
    async with asyncio.timeout(30):
        params = REQUEST.unpack(await stream.recv().read_to_end(REQUEST.size))
        tx = stream.send()
        data = await response(objects, *params)
        if data:
            await tx.write_all(data)
        await tx.finish()


async def _accept(incoming, allow, objects, table=None):
    conn = None
    try:
        async with asyncio.timeout(10):
            conn = await (await incoming.accept()).connect()
        if table is not None and conn.alpn() == wan_net.PROTO:
            await wan_net.handle_conn(conn, table)
            return
        if conn.alpn() != ALPN:
            return
        if allow is not None and conn.remote_id().to_bytes().hex() not in allow:
            return
        conn.set_max_concurrent_bi_streams(2)
        while True:
            stream = await asyncio.wait_for(conn.accept_bi(), 90)
            await _reply(stream, objects)
    except wan_net.FAILURES + (struct.error,):
        pass
    finally:
        if conn is not None:
            conn.close(0, b"end")


async def serve(ep, allow, objects, wan=False, table=None):
    tasks = set()
    try:
        while (incoming := await ep.accept_next()) is not None:
            # iroh can open a second IPv6 socket even for an IPv4-only bind.
            # Only serve the explicitly configured IPv4 listener.
            if not wan:
                remote = await incoming.remote_addr()
                host = next(
                    a for a in ep.bound_sockets() if not a.startswith("[")
                ).split(":")[0]
                ip = getattr(remote, "addr", "").split(":")[0]
                if (
                    not ip
                    or ip.startswith("[")
                    or (
                        ipaddress.ip_address(host).is_loopback
                        and not ipaddress.ip_address(ip).is_loopback
                    )
                ):
                    await incoming.refuse()
                    continue
            if len(tasks) >= 24:
                await incoming.refuse()
                continue
            task = asyncio.create_task(_accept(incoming, allow, objects, table))
            tasks.add(task)
            task.add_done_callback(tasks.discard)
    finally:
        for task in list(tasks):
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def catalog_id(repo, kind):
    return hashlib.sha256(f"hubrelay-v1/{kind}/{repo}".encode()).hexdigest()


def sign_catalog(key, repo, kind, evidence, items):
    doc = {
        "format": "hubrelay-public-1",
        "repo": repo,
        "kind": kind,
        "hf_commit": evidence["hf_commit"],
        "ms_revision": evidence["ms_revision"],
        "issued": int(time.time()),
        "files": [asdict(x) for x in items],
    }
    raw = json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()
    need(len(raw) + 64 <= MAX_CATALOG, "Select fewer files")
    return (
        Ed25519PrivateKey.from_private_bytes(key.to_bytes()).sign(b"catalog/1" + raw)
        + raw
    )


def verify_catalog(raw, peer, repo, kind):
    pub = parse(peer).id().to_bytes()
    Ed25519PublicKey.from_public_bytes(pub).verify(raw[:64], b"catalog/1" + raw[64:])
    doc = json.loads(raw[64:])
    need(
        doc["format"] == "hubrelay-public-1"
        and (doc["repo"], doc["kind"]) == (repo, kind),
        "Wrong catalog",
    )
    need(
        re.fullmatch("[a-f0-9]{40}", doc["hf_commit"])
        and (
            doc["ms_revision"] == "master"
            or re.fullmatch("[a-f0-9]{40}", doc["ms_revision"])
        ),
        "Invalid catalog version",
    )
    items = [Artifact(**x) for x in doc["files"]]
    unique(items, lambda x: x.path)
    need(items, "Empty catalog")
    return {
        "witness": pub.hex(),
        "issued": doc["issued"],
        "hf_commit": doc["hf_commit"],
        "ms_revision": doc["ms_revision"],
        "excluded": {},
    }, items


async def catalog(ep, key, peers, repo, kind, transport):
    for peer in peers:
        addr = parse(peer)
        for route in routes(ep, transport):
            if route == "tls" and peer.startswith("wan://"):
                continue
            conn = None
            try:
                async with asyncio.timeout(8):
                    conn = await (
                        ep.connect(addr, ALPN)
                        if route == "quic"
                        else relay_tls.Session.connect(addr, key)
                    )
                    data = await request(
                        conn, catalog_id(repo, kind), CATALOG, MAX_CATALOG
                    )
                    return verify_catalog(data, peer, repo, kind)
            except NETWORK_ERRORS + (
                InvalidSignature,
                KeyError,
                TypeError,
                ValueError,
                AttributeError,
            ):
                emit("retry", source=route, reason="catalog_unavailable")
            finally:
                if conn is not None:
                    conn.close(0, b"done")
    raise Refused("No matching signed catalog on configured peers")


def routes(ep, transport):
    if transport == "auto":
        return ["quic", "tls"] if ep else ["tls"]
    return [transport]


async def share(
    key,
    bind,
    allow,
    cache,
    items,
    transport,
    repo,
    kind,
    evidence,
    lan=False,
    wan=False,
    seeds=(),
):
    need(all(re.fullmatch(HEX, x) for x in allow), "Invalid node ID")
    allowed = set(allow) if allow else None
    objects = {}
    for item in items:
        path = cache / item.sha256
        need(
            path.is_file() and not path.is_symlink(), "First import the selected files"
        )
        with path.open("rb") as f:
            verify(f, item)
        objects[item.sha256] = (path, item.size)
    objects[CATALOG, catalog_id(repo, kind)] = sign_catalog(
        key, repo, kind, evidence, items
    )
    await host(
        key,
        bind,
        allowed,
        objects,
        [wan_net.digest_key(repo, kind)],
        transport,
        lan,
        wan,
        seeds,
    )


async def host(
    key, bind, allowed, objects, topics, transport, lan, wan, seeds, router=False
):
    count = len(objects) - len(topics)
    if wan:
        ep = await wan_net.bind(key, [ALPN, wan_net.PROTO] if router else [ALPN])
        try:
            me = ep.id().to_bytes().hex()
            table = wan_net.Table(me) if router else None
            overlay = wan_net.Overlay(ep, seeds, table)
            emit("listening", peer="wan://" + me, wan=True, files=count, router=router)
            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(serve(ep, allowed, objects, wan=True, table=table))
                if router:
                    tasks.create_task(overlay.refresh())
                if seeds or router:
                    tasks.create_task(overlay.renew_all(key, topics))
        finally:
            await ep.close()
        return
    addr = address(bind, True)
    ep = None
    server = None
    announcer = None
    try:
        if transport != "tls":
            try:
                ep = await endpoint(key, addr, True)
                addr = next(a for a in ep.bound_sockets() if not a.startswith("["))
            except iroh.IrohError:
                if transport == "quic":
                    raise
                emit("retry", reason="udp_unavailable")
        if transport != "quic":
            server = await relay_tls.listen(
                addr, key, allowed, REQUEST, bind_args(response, objects)
            )
            addr = ":".join(map(str, server.sockets[0].getsockname()))
        if lan:
            from relay_discovery import announce

            announcer = await asyncio.to_thread(
                announce, addr, key.public().to_bytes().hex()
            )
        emit(
            "listening",
            lan=lan,
            peer=f"iroh://{key.public().to_bytes().hex()}@{addr}",
            files=count,
            quic=bool(ep),
            tls=bool(server),
        )
        if ep:
            await serve(ep, allowed, objects)
        else:
            await server.serve_forever()
    finally:
        if announcer:
            await asyncio.to_thread(announcer.close)
        if server:
            server.close()
            await server.wait_closed()
        if ep:
            await ep.close()


NETWORK_ERRORS = (
    iroh.IrohError,
    TimeoutError,
    Refused,
    OSError,
    asyncio.IncompleteReadError,
)


async def request(conn, digest, index, limit):
    async with asyncio.timeout(30):
        if isinstance(conn, relay_tls.Session):
            data = await conn.read(REQUEST.pack(bytes.fromhex(digest), index), limit)
            need(index == CATALOG or len(data) == limit, "Incomplete TLS response")
            return data
        stream = await conn.open_bi()
        tx = stream.send()
        await tx.write_all(REQUEST.pack(bytes.fromhex(digest), index))
        await tx.finish()
        data = await stream.recv().read_to_end(limit)
        need(index == CATALOG or len(data) == limit, "Incomplete peer response")
        return data


async def probe(ep, peer, item, tls_key=None):
    if tls_key and peer.startswith("wan://"):
        return None
    conn = None
    try:
        addr = parse(peer)
        conn = await asyncio.wait_for(
            relay_tls.Session.connect(addr, tls_key)
            if tls_key
            else ep.connect(addr, ALPN),
            5,
        )
        size = await request(conn, item.sha256, QUERY, 8)
        if struct.unpack("!Q", size)[0] == item.size:
            return conn
    except NETWORK_ERRORS:
        pass
    if conn is not None:
        conn.close(0, b"unavailable")
    return None


class Partial:
    """A sparse data file and per-piece checksums. Only the final official digest is trusted."""

    def __init__(self, cache, item):
        self.item = item
        self.path = cache / (item.sha256 + ".part")
        self.journal = cache / (item.sha256 + ".parts")

    def length(self, i):
        return min(CHUNK, self.item.size - i * CHUNK)

    def missing(self, fd):
        count = (self.item.size + CHUNK - 1) // CHUNK
        hashes = {}
        if self.journal.is_file() and not self.journal.is_symlink():
            with self.journal.open("rb") as log:
                for row in log:
                    try:
                        text, digest = row.split()
                        index = int(text)
                        if 0 <= index < count:
                            hashes[index] = digest
                    except ValueError:
                        continue
        return [
            i
            for i in range(count)
            if i not in hashes
            or hashlib.sha256(os.pread(fd, self.length(i), i * CHUNK))
            .hexdigest()
            .encode()
            != hashes[i]
        ]

    def put(self, fd, idx, data):
        need(os.pwrite(fd, data, idx * CHUNK) == len(data), "Short disk write")
        with os.fdopen(
            os.open(
                self.journal,
                os.O_CREAT | os.O_NOFOLLOW | os.O_APPEND | os.O_WRONLY,
                0o600,
            ),
            "ab",
        ) as log:
            log.write(f"{idx} {hashlib.sha256(data).hexdigest()}\n".encode())


async def fetch(ep, peers, cache, item, tls_key=None, mirrors=()):
    route = "tls" if tls_key else "quic"
    conns = await asyncio.gather(*(probe(ep, p, item, tls_key) for p in peers))
    active = [(n, c) for n, c in enumerate(conns, 1) if c is not None]
    by_label = {f"mirror-{i}": m for i, m in enumerate(mirrors, 1)}
    active = list(by_label.items()) + active
    if not active:
        return None
    partial = Partial(cache, item)
    stats = {}
    try:
        with os.fdopen(
            os.open(partial.path, os.O_RDWR | os.O_NOFOLLOW | os.O_CREAT, 0o600), "r+b"
        ) as file:
            file.truncate(item.size)
            fd = file.fileno()
            pending = await asyncio.to_thread(partial.missing, fd)
            resumed = item.size - sum(map(partial.length, pending))
            if resumed:
                emit("resume", path=item.path, bytes=resumed)
            pending.reverse()

            async def worker(n, conn):
                while pending:
                    i = pending.pop()
                    try:
                        if n in by_label:
                            data = await asyncio.to_thread(
                                conn.read, i * CHUNK, partial.length(i)
                            )
                        else:
                            data = await request(
                                conn, item.sha256, i, partial.length(i)
                            )
                    except NETWORK_ERRORS:
                        pending.append(i)
                        emit(
                            "retry",
                            source=n if n in by_label else f"{route}-{n}",
                            reason="range_unavailable",
                            piece=i,
                        )
                        return
                    partial.put(fd, i, data)
                    stats[n] = stats.get(n, 0) + len(data)
                    emit(
                        "progress",
                        path=item.path,
                        source=n if n in by_label else f"{route}-{n}",
                        completed=resumed + sum(stats.values()),
                        total=item.size,
                    )
                return True

            while pending and active:
                async with asyncio.TaskGroup() as group:
                    tasks = [group.create_task(worker(*pair)) for pair in active]
                if pending:
                    active = [
                        pair
                        for pair, task in zip(active, tasks)
                        if task.result() is True
                    ]
            if pending:
                return None
            file.seek(0)
            try:
                await asyncio.to_thread(verify, file, item)
            except Refused:
                partial.path.unlink(missing_ok=True)
                partial.journal.unlink(missing_ok=True)
                emit("retry", path=item.path, reason="digest_mismatch")
                return None
        partial.path.chmod(0o400)
        os.replace(partial.path, cache / item.sha256)
        partial.journal.unlink(missing_ok=True)
        parts = {n if n in by_label else route: 0 for n in stats}
        for n, value in stats.items():
            parts[n if n in by_label else route] += value
        return {
            "source": next(iter(parts)) if len(parts) == 1 else "mixed",
            "peer_bytes": {n: v for n, v in stats.items() if n not in by_label},
            "parts": parts,
            "resumed_bytes": resumed,
        }
    finally:
        for m in mirrors:
            m.close()
        for c in conns:
            if c is not None:
                c.close(0, b"done")

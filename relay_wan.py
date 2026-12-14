"""Small Kademlia-style provider overlay over authenticated iroh connections.

Routing records carry node IDs, never dialable hostnames or LAN addresses.
Only a record's owner can store it. A router carries no model bytes.
"""

import argparse
import asyncio
import hashlib
import json
import re
import secrets
import time
from collections import OrderedDict

import iroh
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from hubrelay import HEX, Refused, need
from relay_ui import emit

PROTO = b"hubrelay/routing/1"
K = 8
TTL = 900
LIMIT = 32768
FAILURES = (
    iroh.IrohError,
    Refused,
    TypeError,
    KeyError,
    ValueError,
    TimeoutError,
    OSError,
    InvalidSignature,
    RecursionError,
    AttributeError,
)


def valid(s):
    return isinstance(s, str) and bool(re.fullmatch(HEX, s))


def digest_key(repo, kind):
    return hashlib.sha256(f"hubrelay/provider/1/{kind}/{repo}".encode()).hexdigest()


def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()


def announce(key, target):
    data = {
        "provider": key.public().to_bytes().hex(),
        "topic": target,
        "issued": int(time.time()),
    }
    private = Ed25519PrivateKey.from_private_bytes(key.to_bytes())
    return dict(
        data, signature=private.sign(b"hubrelay/provider/1" + encode(data)).hex()
    )


def validate(record, target):
    need(
        isinstance(record, dict)
        and set(record) == {"provider", "topic", "issued", "signature"},
        "Invalid provider record",
    )
    data = dict(record)
    signature = bytes.fromhex(data.pop("signature"))
    need(
        valid(data["provider"]) and data["topic"] == target,
        "Unexpected topic or provider",
    )
    need(
        type(data["issued"]) is int and -30 <= time.time() - data["issued"] < TTL,
        "Stale provider",
    )
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(data["provider"])).verify(
        signature, b"hubrelay/provider/1" + encode(data)
    )
    return data["provider"]


def nearest(nodes, target):
    return sorted(nodes, key=lambda x: int(x, 16) ^ int(target, 16))[:K]


class Table:
    def __init__(self, me):
        self.me = me
        self.buckets = {}
        self.providers = OrderedDict()

    def remember(self, node):
        if not valid(node) or node == self.me:
            return
        i = (int(node, 16) ^ int(self.me, 16)).bit_length()
        bucket = self.buckets.setdefault(i, OrderedDict())
        bucket[node] = time.monotonic()
        bucket.move_to_end(node)
        if len(bucket) > K:
            bucket.popitem(last=False)

    def contacts(self):
        return [
            n
            for b in self.buckets.values()
            for n, t in b.items()
            if time.monotonic() - t < 3600
        ]

    def handle(self, sender, msg):
        topic = msg["topic"]
        need(valid(topic), "Invalid lookup key")
        if msg["op"] == "store":
            record = msg["record"]
            need(validate(record, topic) == sender, "Only owners may advertise")
            records = self.providers.setdefault(topic, OrderedDict())
            need(
                record["issued"] >= records.get(sender, {}).get("issued", 0),
                "Older advertisement",
            )
            records[sender] = record
            records.move_to_end(sender)
            if len(records) > K:
                records.popitem(last=False)
            self.providers.move_to_end(topic)
            if len(self.providers) > 2048:
                self.providers.popitem(last=False)
            return {"stored": True}
        need(msg["op"] == "find", "Unknown method")
        if msg.get("router") is True:
            self.remember(sender)
        rows = [
            r
            for r in self.providers.get(topic, {}).values()
            if time.time() - r["issued"] < TTL
        ]
        return {
            "closer": nearest(set(self.contacts()) - {sender}, topic),
            "providers": rows,
        }


async def handle_conn(conn, table):
    async with asyncio.timeout(8):
        stream = await conn.accept_bi()
        body = await stream.recv().read_to_end(2048)
        answer = table.handle(conn.remote_id().to_bytes().hex(), json.loads(body))
        tx = stream.send()
        await tx.write_all(encode(answer))
        await tx.finish()
        await tx.stopped()


async def call(ep, address, msg):
    conn = None
    try:
        async with asyncio.timeout(7):
            conn = await ep.connect(address, PROTO)
            stream = await conn.open_bi()
            tx = stream.send()
            await tx.write_all(encode(msg))
            await tx.finish()
            data = json.loads(await stream.recv().read_to_end(LIMIT))
            need(isinstance(data, dict), "Unexpected routing reply")
            return data
    except FAILURES:
        return {}
    finally:
        if conn is not None:
            conn.close(0, b"end")


def resolve(node):
    return iroh.EndpointAddr(iroh.EndpointId.from_bytes(bytes.fromhex(node)), None, [])


class Overlay:
    def __init__(self, ep, bootstrap, table=None, resolver=resolve):
        self.ep = ep
        self.me = ep.id().to_bytes().hex()
        self.seeds = set(bootstrap) - {self.me}
        need(
            len(self.seeds) <= 16 and all(valid(x) for x in self.seeds),
            "Bootstrap must be a 64-hex node ID",
        )
        self.table = table
        self.resolve = resolver

    async def query(self, node, msg):
        try:
            return await call(self.ep, self.resolve(node), msg)
        except FAILURES:
            return {}

    async def lookup(self, topic):
        known = set(self.seeds)
        if self.table:
            known.update(self.table.contacts())
        contacted = set()
        alive = set()
        providers = set()
        for _ in range(5):
            todo = [x for x in nearest(known, topic) if x not in contacted][:3]
            if not todo:
                break
            contacted.update(todo)
            msg = {"op": "find", "topic": topic, "router": self.table is not None}
            replies = await asyncio.gather(*(self.query(x, msg) for x in todo))
            for node, reply in zip(todo, replies):
                if not isinstance(reply.get("closer"), list) or not isinstance(
                    reply.get("providers"), list
                ):
                    continue
                alive.add(node)
                if self.table:
                    self.table.remember(node)
                known.update(
                    x for x in reply["closer"][:K] if valid(x) and x != self.me
                )
                for row in reply["providers"][:K]:
                    try:
                        providers.add(validate(row, topic))
                    except FAILURES:
                        continue
        return nearest(providers - {self.me}, topic), nearest(alive, topic)

    async def advertise(self, key, topic):
        _, nodes = await self.lookup(topic)
        msg = {"op": "store", "topic": topic, "record": announce(key, topic)}
        if self.table:
            self.table.handle(self.me, msg)
        receipts = await asyncio.gather(*(self.query(n, msg) for n in nodes))
        return sum(r.get("stored") is True for r in receipts)

    async def renew_all(self, key, topics):
        while True:
            total = 0
            for i in range(0, len(topics), 4):
                total += sum(
                    await asyncio.gather(
                        *(self.advertise(key, t) for t in topics[i : i + 4])
                    )
                )
            emit("advertised", external_replicas=total, topics=len(topics), ttl=TTL)
            await asyncio.sleep(300 if total or self.table else 30)

    async def refresh(self):
        while True:
            await self.lookup(secrets.token_hex(32))
            await asyncio.sleep(180)


async def bind(key, alpns):
    # n0 enables its signed address discovery, automatic path upgrades and relays.
    ep = await iroh.Endpoint.bind(
        iroh.EndpointOptions(
            preset=iroh.preset_n0(), secret_key=key.to_bytes(), alpns=alpns
        )
    )
    try:
        await asyncio.wait_for(ep.online(), 25)
        return ep
    except BaseException:
        await ep.close()
        raise


async def router(args, home):
    import relay_net as net

    key = net.identity(home)
    ep = await bind(key, [PROTO])
    try:
        me = ep.id().to_bytes().hex()
        overlay = Overlay(ep, args.bootstrap, Table(me))
        emit("listening", router=me, wan=True)
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(net.serve(ep, None, {}, wan=True, table=overlay.table))
            tasks.create_task(overlay.refresh())
    finally:
        await ep.close()


def main(argv, home):
    p = argparse.ArgumentParser(prog="hubrelay router")
    p.add_argument(
        "--wan",
        action="store_true",
        required=True,
        help="Join iroh public discovery and relays",
    )
    p.add_argument("--bootstrap", action="append", default=[])
    args = p.parse_args(argv)
    asyncio.run(router(args, home))

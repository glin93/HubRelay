import asyncio
import os
import time
import unittest
import iroh
import relay_wan as w
from relay_net import serve
from unittest.mock import patch


class Provider(unittest.TestCase):
    def test_owner_ttl(self):
        key = iroh.SecretKey.generate()
        me = key.public().to_bytes().hex()
        topic = w.digest_key("demo/data", "dataset")
        msg = dict(op="store", topic=topic, record=w.announce(key, topic))
        t = w.Table("0" * 64)
        self.assertTrue(t.handle(me, msg)["stored"])
        with self.assertRaises(w.Refused):
            t.handle("1" * 64, msg)
        with patch.object(w.time, "time", return_value=time.time() + 1000):
            self.assertFalse(t.handle(me, dict(op="find", topic=topic))["providers"])
            with self.assertRaises(w.Refused):
                t.handle(me, msg)

    @unittest.skipUnless(os.getenv("HUBRELAY_TEST_NETWORK") == "1", "loopback")
    def test_three_hop(self):
        asyncio.run(self.exchange())

    async def exchange(self):
        keys = [iroh.SecretKey.generate() for _ in range(4)]
        eps = [
            await iroh.Endpoint.bind(
                iroh.EndpointOptions(
                    preset=iroh.preset_minimal(),
                    relay_mode=iroh.RelayMode.disabled(),
                    secret_key=k.to_bytes(),
                    bind_addr="127.0.0.1:0",
                    alpns=[w.PROTO],
                )
            )
            for k in keys
        ]
        ids = [e.id().to_bytes().hex() for e in eps]
        resolve = {
            i: iroh.EndpointAddr(ep.id(), None, [ep.bound_sockets()[0]])
            for i, ep in zip(ids, eps)
        }.get
        tables = [w.Table(i) for i in ids[:2]]
        tasks = [
            asyncio.create_task(serve(e, None, {}, True, t))
            for e, t in zip(eps, tables)
        ]
        try:
            topic = w.digest_key("demo/data", "dataset")
            self.assertEqual(
                await w.Overlay(eps[2], [ids[1]], resolver=resolve).advertise(
                    keys[2], topic
                ),
                1,
            )
            self.assertFalse(
                (await w.Overlay(eps[3], [ids[0]], resolver=resolve).lookup(topic))[0]
            )
            await w.Overlay(eps[1], [ids[0]], tables[1], resolve).lookup(topic)
            result, responders = await w.Overlay(
                eps[3], [ids[0]], resolver=resolve
            ).lookup(topic)
            self.assertEqual(result, [ids[2]])
            self.assertEqual(set(responders), set(ids[:2]))
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await asyncio.gather(*(e.close() for e in eps))

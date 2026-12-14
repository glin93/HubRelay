"""Direct TLS 1.3 transport for networks where UDP isn't usable."""

import asyncio
from datetime import datetime, timezone
import os
from pathlib import Path
import ssl
import struct
from tempfile import TemporaryDirectory

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from hubrelay import need, Refused

DOMAIN = b"hubrelay/tls-client/1\x00"


def context(key):
    private = Ed25519PrivateKey.from_private_bytes(key.to_bytes())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "HubRelay")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(private.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(datetime(2025, 1, 1, tzinfo=timezone.utc))
        .not_valid_after(datetime(2050, 1, 1, tzinfo=timezone.utc))
        .sign(private, None)
    )
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    with TemporaryDirectory() as directory:
        path = Path(directory) / "chain"
        with os.fdopen(
            os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb"
        ) as out:
            out.write(cert.public_bytes(serialization.Encoding.PEM))
            out.write(
                private.private_bytes(
                    serialization.Encoding.PEM,
                    serialization.PrivateFormat.PKCS8,
                    serialization.NoEncryption(),
                )
            )
        ctx.load_cert_chain(path)
    return ctx


def bound(writer):
    binding = writer.get_extra_info("ssl_object").get_channel_binding()
    need(binding, "Missing TLS channel binding")
    return DOMAIN + binding


async def listen(bind, key, allow, request, respond):
    clients = set()

    async def handle(reader, writer):
        task = asyncio.current_task()
        try:
            if len(clients) >= 24:
                return
            clients.add(task)
            async with asyncio.timeout(8):
                nonce = os.urandom(32)
                writer.write(nonce)
                await writer.drain()
                pub = await reader.readexactly(32)
                if allow is not None and pub.hex() not in allow:
                    return
                signature = await reader.readexactly(64)
                Ed25519PublicKey.from_public_bytes(pub).verify(
                    signature, bound(writer) + nonce
                )
            while True:
                async with asyncio.timeout(90):
                    raw = await reader.readexactly(request.size)
                    data = await respond(*request.unpack(raw))
                    writer.write(struct.pack("!I", len(data)))
                    writer.write(data)
                    await writer.drain()
        except (
            TimeoutError,
            InvalidSignature,
            OSError,
            asyncio.IncompleteReadError,
            Refused,
        ):
            pass
        finally:
            clients.discard(task)
            writer.close()

    ip, port = bind.rsplit(":", 1)
    return await asyncio.start_server(
        handle, ip, int(port), ssl=context(key), ssl_handshake_timeout=8
    )


class Session:
    def __init__(self, reader, writer):
        self.reader, self.writer = reader, writer

    @classmethod
    async def connect(cls, address, key):
        ip, port = address.direct_addresses()[0].rsplit(":", 1)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_3
        # A pinned Ed25519 public key replaces Web PKI for literal IP addresses.
        # Authenticate the remote key before sending any application bytes.
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        reader, writer = await asyncio.open_connection(ip, int(port), ssl=ctx)
        try:
            der = writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
            pub = x509.load_der_x509_certificate(der).public_key()
            need(
                isinstance(pub, Ed25519PublicKey)
                and pub.public_bytes_raw() == address.id().to_bytes(),
                "Unexpected TLS peer",
            )
            nonce = await reader.readexactly(32)
            private = Ed25519PrivateKey.from_private_bytes(key.to_bytes())
            writer.write(key.public().to_bytes() + private.sign(bound(writer) + nonce))
            await writer.drain()
            return cls(reader, writer)
        except BaseException:
            writer.close()
            raise

    async def read(self, request, limit):
        self.writer.write(request)
        await self.writer.drain()
        size = struct.unpack("!I", await self.reader.readexactly(4))[0]
        need(0 < size <= limit, "Invalid TLS peer response")
        return await self.reader.readexactly(size)

    def close(self, *_):
        self.writer.close()

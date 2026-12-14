"""Link-local DNS-SD for peers. Discovery does not establish content provenance."""

import ipaddress
import re
import time

import ifaddr
from zeroconf import IPVersion, ServiceBrowser, ServiceInfo, Zeroconf

from hubrelay import HEX, need

TYPE = "_hubrelay._udp.local."


def interfaces(ip):
    available = {}
    for adapter in ifaddr.get_adapters():
        for addr in adapter.ips:
            if not addr.is_IPv4:
                continue
            host = ipaddress.IPv4Address(addr.ip)
            if ip and str(host) != ip:
                continue
            if not ip and (
                not host.is_private or host.is_loopback or host.is_link_local
            ):
                continue
            if addr.network_prefix < 8 or addr.network_prefix > 30:
                continue
            available[str(host)] = ipaddress.ip_network(
                (addr.ip, addr.network_prefix), strict=False
            )
    need(available, "Specify a local IPv4 interface with --interface")
    return available


def announce(endpoint, node):
    ip, port = endpoint.split(":")
    interfaces(ip)
    z = Zeroconf(interfaces=[ip], ip_version=IPVersion.V4Only)
    try:
        name = f"hr-{node[:18]}-{port}"
        info = ServiceInfo(
            TYPE,
            f"{name}.{TYPE}",
            server=f"{name}.local.",
            port=int(port),
            parsed_addresses=[ip],
            properties={"v": "1", "id": node},
        )
        z.register_service(info, ttl=60)
        return z
    except BaseException:
        z.close()
        raise


class Listener:
    def __init__(self, nets):
        self.nets = nets
        self.records = {}

    def add_service(self, zc, typ, name):
        if len(self.records) >= 16:
            return
        info = zc.get_service_info(typ, name, timeout=500)
        if not info or info.properties.get(b"v") != b"1" or not info.port:
            return
        pub = info.properties.get(b"id")
        if not pub or not re.fullmatch(HEX.encode(), pub):
            return
        for ip in info.parsed_addresses(IPVersion.V4Only):
            host = ipaddress.ip_address(ip)
            if any(
                host in net and host not in (net.network_address, net.broadcast_address)
                for net in self.nets.values()
            ):
                self.records[name] = f"iroh://{pub.decode()}@{ip}:{info.port}"
                return

    update_service = add_service

    def remove_service(self, zc, typ, name):
        self.records.pop(name, None)


def discover(ip=None, seconds=2.0):
    nets = interfaces(ip)
    listener = Listener(nets)
    z = Zeroconf(interfaces=list(nets), ip_version=IPVersion.V4Only)
    try:
        browser = ServiceBrowser(z, TYPE, listener=listener)
        try:
            time.sleep(seconds)
        finally:
            browser.cancel()
    finally:
        z.close()
    return sorted(set(listener.records.values()))


def candidates(configured, found, offline):
    """On peer-only reads, restrict signers to keys pinned out of band."""
    pinned = {p.split("@")[0] for p in configured}
    fresh = [p for p in found if p.split("@")[0] in pinned]
    if not offline:
        fresh.extend(found)
    return list(dict.fromkeys(configured + fresh))[:16]

"""Serve an explicit, verified subset of a mirror's existing read-only snapshots."""

import argparse
import asyncio
from fnmatch import fnmatchcase
from pathlib import Path
import json
import re

from hubrelay import hubs, need, preflight, verify
import relay_net as net
import relay_wan as wan
from relay_ui import emit


def index(entries, key):
    need(
        isinstance(entries, list) and 1 <= len(entries) <= 128,
        "Specify 1 to 128 repositories",
    )
    objects = {}
    topics = []
    for entry in entries:
        repo, kind = entry["repo"], entry.get("kind", "model")
        need(
            kind in ("dataset", "model")
            and re.fullmatch(r"[\w-][\w.-]*/[\w-][\w.-]*", repo),
            "Invalid repository",
        )
        topic = wan.digest_key(repo, kind)
        need(topic not in topics, "One snapshot per repository")
        path = Path(entry["directory"]).expanduser()
        need(
            path.is_absolute() and path.is_dir(),
            "Use an existing absolute snapshot directory",
        )
        pattern = entry["file"]
        evidence, items = hubs(repo, kind)
        if entry.get("revision"):
            need(evidence["hf_commit"] == entry["revision"], "Revision mismatch")
        selected = [item for item in items if fnmatchcase(item.path, pattern)]
        need(
            selected and not any(fnmatchcase(f, pattern) for f in evidence["excluded"]),
            "Select matching, verifiable files",
        )
        for item in selected:
            preflight(repo, kind, evidence["hf_commit"], item)
            src = (path / item.path).resolve(strict=True)
            need(
                src.is_file() and src.is_relative_to(path.resolve()),
                "File outside snapshot",
            )
            with src.open("rb") as f:
                verify(f, item)
            stat = src.stat()
            objects[item.sha256] = (
                src,
                item.size,
                (stat.st_dev, stat.st_ino, stat.st_mtime_ns),
            )
        objects[net.CATALOG, net.catalog_id(repo, kind)] = net.sign_catalog(
            key, repo, kind, evidence, selected
        )
        topics.append(topic)
        emit(
            "plan", repo=repo, files=len(selected), bytes=sum(i.size for i in selected)
        )
    return objects, topics


def main(argv, home):
    p = argparse.ArgumentParser(prog="hubrelay station")
    p.add_argument("config", type=Path)
    p.add_argument("--bind", default="127.0.0.1:7443")
    p.add_argument("--lan", action="store_true")
    p.add_argument("--wan", action="store_true")
    p.add_argument(
        "--router", action="store_true", help="Also participate in provider routing"
    )
    p.add_argument("--bootstrap", action="append", default=[])
    p.add_argument("--check", action="store_true")
    args = p.parse_args(argv)
    need(
        not (args.wan and args.lan)
        and (args.wan or not (args.router or args.bootstrap)),
        "Choose LAN or WAN",
    )
    key = net.identity(home)
    objects, topics = index(json.loads(args.config.read_bytes()), key)
    if args.check:
        from relay_ui import result

        return result(
            {"repositories": len(topics), "objects": len(objects) - len(topics)}
        )
    asyncio.run(
        net.host(
            key,
            args.bind,
            None,
            objects,
            topics,
            "auto",
            args.lan,
            args.wan,
            args.bootstrap,
            args.router,
        )
    )

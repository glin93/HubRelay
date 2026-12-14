"""Verify public artifacts against Hub metadata."""

if __name__ == "__main__":
    from launch import entry

    raise SystemExit(entry())

import argparse
import asyncio
import relay_ui as ui
from filelock import FileLock
from huggingface_hub import hf_hub_download, snapshot_download
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import re
import select
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import asdict, dataclass

from huggingface_hub import HfApi, get_hf_file_metadata, hf_hub_url
from modelscope_hub import HubApi

HF = "https://huggingface.co"
MS = "https://modelscope.cn"
CACHE = Path.home() / ".cache/hubrelay/objects"
HEX = r"[0-9a-f]{64}"


class Refused(Exception):
    pass


def need(ok, why):
    if not ok:
        raise Refused(why)


@dataclass(frozen=True)
class Artifact:
    path: str
    size: int
    sha256: str

    def __post_init__(self):
        need(
            isinstance(self.path, str)
            and all(
                re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._+-]*", s)
                for s in self.path.split("/")
            ),
            "Unsafe artifact name",
        )
        need(type(self.size) is int and self.size > 0, "Invalid size")
        need(
            isinstance(self.sha256, str) and re.fullmatch(HEX, self.sha256),
            "Invalid SHA-256",
        )


def unique(items, key):
    result = {}
    for item in items:
        name = key(item)
        need(name not in result, "Duplicate path")
        result[name] = item
    return result


def compare(hf, ms, ms_files, repo, ms_rev):
    need(hf.id == ms.get("id") == repo, "Unexpected repository identity")
    need(
        hf.gated is False
        and hf.private is False
        and hf.disabled is False
        and ms.get("private") is False
        and ms.get("gated") is False
        and ms.get("visibility") == "public",
        "Only public, ungated repositories are supported",
    )
    need(
        hf.card_data
        and hf.card_data.get("license") == ms.get("license") == "apache-2.0",
        "This prototype only supports matching apache-2.0 metadata",
    )
    need(re.fullmatch(r"[0-9a-f]{40}", hf.sha), "Missing HF commit")
    left = unique(hf.siblings, lambda f: f.rfilename)
    right = unique((f for f in ms_files if not f.is_dir), lambda f: f.path)
    matched, excluded = [], {}
    for name in sorted(left.keys() | right.keys()):
        a, b = left.get(name), right.get(name)
        if a is None or b is None:
            excluded[name] = "single source"
        elif a.size != b.size:
            excluded[name] = "size differs"
        elif not a.lfs or not a.lfs.sha256 or not b.sha256:
            excluded[name] = "missing SHA-256"
        elif a.lfs.sha256 != b.sha256 or a.lfs.size != a.size:
            excluded[name] = "digest or LFS size differs"
        else:
            matched.append(Artifact(name, a.size, b.sha256))
    return {"hf_commit": hf.sha, "ms_revision": ms_rev, "excluded": excluded}, matched


def hubs(repo, kind):
    need(
        os.environ.get("HF_ENDPOINT", HF).rstrip("/") == HF,
        "Custom HF endpoint disabled",
    )
    hf, ms = HfApi(endpoint=HF), HubApi(endpoint=MS)
    hf.auth_check(repo, repo_type=kind)
    h = hf.repo_info(repo, repo_type=kind, files_metadata=True)
    m = (ms.get_model if kind == "model" else ms.get_dataset)(repo)
    rev, files = ms_listing(ms, repo, kind)
    return compare(h, m, files, repo, rev)


def ms_listing(ms, repo, kind):
    # The ModelScope dataset API may return a branch without a commit.
    refs = ms.list_repo_revisions(repo, kind)
    ref = next((r for r in refs if r.get("Revision") == "master"), None)
    need(ref is not None, "Missing ModelScope master")
    rev = ref.get("Sha") or "master"
    need(rev == "master" or re.fullmatch(r"[0-9a-f]{40}", rev), "Invalid MS revision")
    files = ms.list_repo_files(repo, kind, revision=rev)
    return rev, files


def preflight(repo, kind, commit, item, token=None):
    url = hf_hub_url(repo, item.path, repo_type=kind, revision=commit, endpoint=HF)
    meta = get_hf_file_metadata(url, endpoint=HF, token=token)
    need(
        (meta.commit_hash, meta.size, meta.etag) == (commit, item.size, item.sha256),
        "HF file permission or metadata could not be confirmed",
    )


class TimedPipe:
    def __init__(self, pipe):
        self.pipe = pipe

    def read(self, count):
        need(select.select([self.pipe], [], [], 45)[0], "Peer stalled")
        return os.read(self.pipe.fileno(), count)


@contextmanager
def source(peer, item):
    if peer.startswith("ssh://"):
        host = peer[6:]
        need(
            re.fullmatch(r"(?:[a-zA-Z0-9_][\w.-]*@)?[a-zA-Z0-9][\w.-]*", host),
            "Use an SSH host alias or user@host",
        )
        cmd = [
            "ssh",
            "-T",
            "-oBatchMode=yes",
            "-oStrictHostKeyChecking=yes",
            "-oForwardAgent=no",
            "-oForwardX11=no",
            "-oSendEnv=-*",
            "-oClearAllForwardings=yes",
            "-oConnectTimeout=8",
            "-oServerAliveInterval=15",
            "-oServerAliveCountMax=2",
            "--",
            host,
            "cat .cache/hubrelay/objects/" + item.sha256,
        ]
        with subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            env={
                k: os.environ[k]
                for k in ("HOME", "USER", "PATH", "SSH_AUTH_SOCK")
                if k in os.environ
            },
        ) as child:
            try:
                yield TimedPipe(child.stdout)
                need(child.wait(timeout=10) == 0, "Peer transfer failed")
            finally:
                if child.poll() is None:
                    child.kill()
    else:
        with (Path(peer) / item.sha256).open("rb") as stream:
            yield stream


def verify(stream, item, output=None):
    digest = hashlib.sha256()
    left = item.size
    while left:
        data = stream.read(min(left, 1024 * 1024))
        need(data, "Truncated file")
        digest.update(data)
        if output is not None:
            output.write(data)
        left -= len(data)
    need(not stream.read(1), "Oversized file")
    need(digest.hexdigest() == item.sha256, "Content mismatch")


def obtain(item, cache, peers, local=None):
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = cache / item.sha256
    if target.exists() and not target.is_symlink():
        try:
            with target.open("rb") as f:
                verify(f, item)
            return target, "cache"
        except Refused:
            pass
    for i, peer in enumerate([None] if local else peers, 1):
        try:
            with tempfile.TemporaryDirectory(dir=cache) as tmp:
                stage = Path(tmp) / "incoming"
                src = (local / item.path).open("rb") if local else source(peer, item)
                with src as stream, stage.open("xb") as output:
                    verify(stream, item, output)
                stage.chmod(0o400)
                os.replace(stage, target)
                return target, "import" if local else f"peer-{i}"
        except (OSError, Refused, subprocess.SubprocessError) as error:
            print(f"Source {i} rejected ({type(error).__name__})", file=sys.stderr)
    raise Refused("No valid peer copy available")


def from_origin(repo, kind, evidence, item, cache, origin):
    with tempfile.TemporaryDirectory(dir=cache) as tmp:
        if origin == "hf":
            file = hf_hub_download(
                repo,
                item.path,
                repo_type=kind,
                revision=evidence["hf_commit"],
                local_dir=tmp,
                endpoint=HF,
            )
        else:
            file = HubApi(endpoint=MS).download_file(
                repo,
                kind,
                item.path,
                revision=evidence["ms_revision"],
                local_dir=tmp,
                expected_sha256=item.sha256,
                file_size=item.size,
            )
        file = Path(file)
        need(
            file.is_file()
            and not file.is_symlink()
            and file.resolve().is_relative_to(Path(tmp).resolve()),
            "Unexpected SDK output",
        )
        with file.open("rb") as stream:
            verify(stream, item)
        file.chmod(0o400)
        os.replace(file, cache / item.sha256)
    return {"source": origin}


def download(args):
    need(
        not args.out.exists() and not args.out.is_symlink(),
        "Choose a new output directory",
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    patterns = [args.file] if args.file else None
    ui.emit("plan", source=args.origin, repo=args.repo)
    with tempfile.TemporaryDirectory(dir=args.out.parent) as tmp:
        out = Path(tmp) / "snapshot"
        if args.origin == "hf":
            api = HfApi(endpoint=HF)
            api.auth_check(args.repo, repo_type=args.kind)
            rev = api.repo_info(
                args.repo, repo_type=args.kind, revision=args.revision
            ).sha
            snapshot_download(
                args.repo,
                repo_type=args.kind,
                revision=rev,
                allow_patterns=patterns,
                local_dir=out,
                endpoint=HF,
                max_workers=args.jobs,
            )
        else:
            api = HubApi(endpoint=MS)
            rev = args.revision or "master"
            api.download_repo(
                args.repo,
                args.kind,
                revision=rev,
                local_dir=out,
                allow_patterns=patterns,
                max_workers=args.jobs,
            )
        files = [
            x
            for x in out.rglob("*")
            if x.is_file()
            and not any(part.startswith(".") for part in x.relative_to(out).parts)
        ]
        need(files, "No matching files in SDK output")
        size = sum(x.stat().st_size for x in files)
        need(not args.out.exists(), "Output appeared during download")
        out.rename(args.out)
    ui.result(
        dict(
            repo=args.repo,
            revision=rev,
            source=args.origin,
            alignment="sdk_only",
            files=len(files),
            bytes=size,
            out=str(args.out),
        )
    )


def export_files(items, cache, out):
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        export = Path(tmp) / "export"
        export.mkdir(mode=0o700)
        for item in items:
            dest = export / item.path
            dest.parent.mkdir(parents=True, exist_ok=True)
            with (cache / item.sha256).open("rb") as src, dest.open("xb") as dst:
                verify(src, item, dst)
        need(not out.exists(), "Output appeared during export")
        export.rename(out)


async def transfer(args, evidence, item, peers, ep, key):
    import relay_net as net

    cache = args.cache
    regular = [p for p in args.peer if not p.startswith(("iroh://", "wan://"))]
    target = cache / item.sha256
    if args.action == "check":

        def check():
            with (args.from_dir / item.path).open("rb") as f:
                verify(f, item)

        await asyncio.to_thread(check)
        return {"source": "local"}
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    with FileLock(str(cache / (item.sha256 + ".lock")), timeout=0):
        if args.action == "import":
            # Always check the supplied copy, even on a cache hit.
            with (args.from_dir / item.path).open("rb") as f:
                await asyncio.to_thread(verify, f, item)
            await asyncio.to_thread(obtain, item, cache, [], args.from_dir)
            return {"source": "import"}
        if target.is_file() and not target.is_symlink():
            try:
                with target.open("rb") as f:
                    await asyncio.to_thread(verify, f, item)
                return {"source": "cache"}
            except Refused:
                ui.emit("retry", path=item.path, reason="cache_mismatch")
        mirrors = getattr(args, "mirror", None) or []
        if peers or mirrors:
            from relay_mirrors import Mirror

            for idx, route in enumerate(net.routes(ep, args.transport)):
                if idx and not peers:
                    break
                sources = (
                    [
                        Mirror(url, args.repo, args.kind, evidence["hf_commit"], item)
                        for url in mirrors
                    ]
                    if not idx
                    else []
                )
                row = await net.fetch(
                    ep, peers, cache, item, key if route == "tls" else None, sources
                )
                if row:
                    return row
                ui.emit("retry", path=item.path, source=route, reason="no_valid_copy")
            if mirrors and args.mode == "mirrors":
                for n, url in enumerate(mirrors, 1):
                    row = await net.fetch(
                        None,
                        [],
                        cache,
                        item,
                        mirrors=[
                            Mirror(
                                url, args.repo, args.kind, evidence["hf_commit"], item
                            )
                        ],
                    )
                    if row:
                        row["source"] = f"mirror-{n}"
                        row["parts"] = {row["source"]: item.size - row["resumed_bytes"]}
                        return row
        if regular:
            try:
                _, source_label = await asyncio.to_thread(obtain, item, cache, regular)
                return {"source": source_label}
            except Refused:
                if args.mode != "auto":
                    raise
        need(args.mode == "auto", "No verified copy available from peers")
        ui.emit("source", path=item.path, source=args.origin)
        result = await asyncio.to_thread(
            from_origin, args.repo, args.kind, evidence, item, cache, args.origin
        )
        parts = net.Partial(cache, item)
        parts.path.unlink(missing_ok=True)
        parts.journal.unlink(missing_ok=True)
        return result


async def run(args):
    import relay_net as net
    from launch import HOME

    import relay_wan as wan_net

    wan = getattr(args, "wan", False)
    seeds = getattr(args, "bootstrap", [])
    need(not seeds or wan, "--bootstrap requires --wan")
    need(
        not wan or (not getattr(args, "lan", False) and args.transport != "tls"),
        "Use --wan with QUIC and without --lan",
    )
    need(all(wan_net.valid(s) for s in seeds), "Invalid bootstrap ID")
    direct = list(
        dict.fromkeys(
            p
            for p in args.peer
            if p.startswith("iroh://") or (wan and p.startswith("wan://"))
        )
    )
    need(len(direct) <= 16, "Maximum 16 direct peers")
    for peer in direct:
        net.parse(peer)
    if getattr(args, "lan", False) and args.action != "share":
        from relay_discovery import discover, candidates

        try:
            found = await asyncio.to_thread(discover, args.interface)
        except OSError:
            found = []
            ui.emit("retry", reason="multicast_unavailable")
        direct = candidates(direct, found, args.mode == "peers")
        ui.emit("discovery", found=len(found), candidates=len(direct))
    if wan and not args.no_mirrors and args.action in ("pull", "share"):
        from relay_mirrors import discover, urls

        seeds = await discover(args.mirror or urls(HOME), seeds)
    ep = key = None
    if wan and args.action != "share":
        key = net.identity(HOME)
        try:
            ep = await wan_net.bind(key, [])
        except (TimeoutError, net.iroh.IrohError):
            if args.mode != "auto":
                raise
            ui.emit("retry", reason="wan_offline")
            direct = []
    elif direct:
        key = net.identity(HOME)
        if args.transport != "tls":
            try:
                ep = await net.endpoint(key)
            except net.iroh.IrohError:
                if args.transport == "quic":
                    raise
                ui.emit("retry", reason="udp_unavailable")
    try:
        offline = args.mode == "peers"
        if offline:
            need(
                direct and args.action in ("pull", "inspect", "check"),
                "Peer mode requires a pinned iroh:// peer",
            )
            evidence, items = await net.catalog(
                ep, key, direct, args.repo, args.kind, args.transport
            )
        elif args.mode == "mirrors":
            import relay_mirrors

            evidence, items = await asyncio.to_thread(
                relay_mirrors.metadata, args.repo, args.kind, args.revision
            )
        else:
            evidence, items = await asyncio.to_thread(hubs, args.repo, args.kind)
        if wan and ep and seeds and args.action == "pull":
            nodes, _ = await wan_net.Overlay(ep, seeds).lookup(
                wan_net.digest_key(args.repo, args.kind)
            )
            direct = list(dict.fromkeys(direct + ["wan://" + x for x in nodes]))[:16]
            ui.emit("discovery", found=len(nodes), candidates=len(direct))
        if args.revision and args.mode != "mirrors":
            need(args.revision == evidence["hf_commit"], "Expected HF revision differs")
        if args.file:

            def selected(name):
                return fnmatch.fnmatchcase(name, args.file)

            items = [x for x in items if selected(x.path)]
            need(
                not any(selected(n) for n in evidence.get("excluded", {})),
                "Pattern includes unverified files. Inspect and narrow --file.",
            )
            need(items, "No verified match")
        report = {
            "repo": args.repo,
            "kind": args.kind,
            **evidence,
            "bytes": sum(x.size for x in items),
            "files": [asdict(x) for x in items],
        }
        if getattr(args, "mirror", None):
            report["mirrors"] = {
                f"mirror-{i}": url for i, url in enumerate(args.mirror, 1)
            }
        ui.emit(
            "plan",
            files=len(items),
            bytes=report["bytes"],
            evidence="witness"
            if offline
            else ("hf" if args.mode == "mirrors" else "official"),
        )
        if args.action == "inspect":
            report["alignment"] = "witness_metadata" if offline else "metadata_only"
            return report
        if args.action == "share":
            for item in items:
                await asyncio.to_thread(
                    preflight, args.repo, args.kind, evidence["hf_commit"], item
                )
            await net.share(
                net.identity(HOME),
                args.bind,
                args.allow,
                args.cache,
                items,
                args.transport,
                args.repo,
                args.kind,
                evidence,
                args.lan,
                wan,
                seeds,
            )
            return
        gate = asyncio.Semaphore(args.jobs)
        content_locks = {}

        async def work(row, item):
            async with gate, content_locks.setdefault(item.sha256, asyncio.Lock()):
                if not offline:
                    await asyncio.to_thread(
                        preflight, args.repo, args.kind, evidence["hf_commit"], item
                    )
                row.update(await transfer(args, evidence, item, direct, ep, key))
                ui.emit(
                    "file",
                    path=item.path,
                    source=row["source"],
                    verified_bytes=item.size,
                )

        tasks = [
            asyncio.create_task(work(row, item))
            for row, item in zip(report["files"], items)
        ]
        try:
            await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        if args.out:
            ui.emit("export", out=str(args.out))
            await asyncio.to_thread(export_files, items, args.cache, args.out)
            report["out"] = str(args.out)
        report["alignment"] = "bytes_match_witness" if offline else "bytes_match_both"
        if args.mode == "mirrors":
            report["alignment"] = "bytes_match_hf"
        totals = {}
        for row in report["files"]:
            label = row["source"]
            for source, count in row.get(
                "parts", {label: row["size"] - row.get("resumed_bytes", 0)}
            ).items():
                totals[source] = totals.get(source, 0) + count
            if row.get("resumed_bytes"):
                totals["resumed"] = totals.get("resumed", 0) + row["resumed_bytes"]
        report["source_bytes"] = totals
        return report
    finally:
        if ep is not None:
            await ep.close()


def main():
    from launch import peers, activate

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "action", choices=["inspect", "check", "import", "pull", "share", "download"]
    )
    p.add_argument("repo")
    p.add_argument("--kind", choices=["model", "dataset"], default="model")
    p.add_argument(
        "--file", help="Path or glob. Model transfers default to *.safetensors."
    )
    p.add_argument(
        "--revision", help="Expected HF commit, or SDK revision for download"
    )
    p.add_argument("--from-dir", type=Path)
    p.add_argument(
        "--peer",
        action="append",
        default=[],
        help="iroh://NODE@IP:PORT, ssh://alias or object directory",
    )
    p.add_argument(
        "--mode",
        choices=["auto", "peers", "live", "mirrors"],
        default="auto",
        help="auto: peer first then SDK. peers: signed catalog only. live: official metadata, peer bytes only. mirrors: HF metadata + mirrors",
    )
    p.add_argument("--transport", choices=["auto", "quic", "tls"], default="auto")
    p.add_argument(
        "--wan",
        action="store_true",
        help="Opt in to public iroh discovery, NAT traversal and relays",
    )
    p.add_argument(
        "--bootstrap",
        action="append",
        default=os.environ.get("HUBRELAY_BOOTSTRAP", "").split()
        if "--wan" in sys.argv
        else [],
        help="Router ID, repeatable",
    )
    p.add_argument(
        "--mirror",
        action="append",
        default=[],
        help="HF-compatible HTTPS base. Repeat to combine.",
    )
    p.add_argument("--no-mirrors", action="store_true")
    p.add_argument("--origin", choices=["hf", "ms"], default="hf")
    p.add_argument("--jobs", type=int, default=3)
    p.add_argument("--bind", default="127.0.0.1:7443", help="share address")
    p.add_argument(
        "--lan", action="store_true", help="Use DNS-SD to discover or advertise on LAN"
    )
    p.add_argument("--interface", help="Select local IPv4 for discovery")
    p.add_argument(
        "--allow", action="append", default=[], help="Optional client node ID"
    )
    p.add_argument("--cache", type=Path, default=CACHE)
    p.add_argument("--cache-only", action="store_true")
    p.add_argument("--out", type=Path, help="New export directory")
    p.add_argument("--json", action="store_true")
    args = p.parse_args()
    need(re.fullmatch(r"[\w-][\w.-]*/[\w-][\w.-]*", args.repo), "Expected owner/repo")
    need(1 <= args.jobs <= 12, "Use 1 to 12 parallel files")
    import relay_mirrors
    from launch import HOME

    if args.mode == "mirrors":
        need(
            args.action == "pull" and not (args.peer or args.wan or args.lan),
            "Use pull --mode mirrors without peers",
        )
    if (
        args.action == "pull"
        and args.mode in ("auto", "mirrors")
        and not args.no_mirrors
    ):
        args.mirror = list(
            dict.fromkeys(map(relay_mirrors.normalize, args.mirror))
        ) or relay_mirrors.urls(HOME)
        need(
            len(args.mirror) <= 12 and (args.mode != "mirrors" or args.mirror),
            "Configure up to 12 mirrors",
        )
    else:
        need(not args.mirror and args.mode != "mirrors", "Invalid mirror options")
    if args.action in ("pull", "download"):
        need(
            not args.from_dir and not (args.cache_only and args.out),
            "Invalid output arguments",
        )
        if not args.cache_only:
            args.out = args.out or Path(args.repo.split("/")[-1])
            need(
                not args.out.exists() and not args.out.is_symlink(),
                "Choose a new --out directory",
            )
        if args.action == "download":
            need(
                args.mode == "auto" and not args.peer and not args.cache_only,
                "download is official SDK only",
            )
            activate([args.origin])
            return download(args)
    if (args.action == "pull" and args.mode != "mirrors") or args.mode == "peers":
        args.peer = args.peer or os.environ.get("HUBRELAY_PEERS", "").split() or peers()
    if args.action in ("import", "check"):
        need(args.from_dir and not args.out, "Specify --from-dir")
    if args.action != "inspect" and not args.file:
        need(args.kind == "model", "Specify --file (glob) for dataset")
        args.file = "*.safetensors"
    if args.mode != "peers":
        activate(["hf"] if args.mode == "mirrors" else ["hf", "ms"])
    report = asyncio.run(run(args))
    if not report:
        return
    if args.json:
        return ui.result(report)
    print(f"{args.repo}  ·  {args.file or '全部路径'}")
    print(f"HF  {report['hf_commit']}\nMS  {report['ms_revision']}")
    count = len(report["files"])
    if args.mode == "mirrors":
        print("HF 官方摘要，镜像并发下载")
    elif "witness" in report:
        print(f"见证人签名有效  {report['witness']}  ·  未直接查询官方")
    else:
        print(f"双源 SHA-256 与大小一致  {count} 个文件  {report['bytes']:,} 字节")
    if args.action == "inspect":
        print("仅检查元数据，未校验本地文件。")
        for name, why in report["excluded"].items():
            if not args.file:
                print(f"  跳过 {ascii(name)} ({why})")
    else:
        label = (
            "见证清单"
            if "witness" in report
            else ("HF" if args.mode == "mirrors" else "双源")
        )
        print(f"本地文件已与{label}对齐  {count}/{count}  ·  仅限所选文件")
        print("来源（字节）", json.dumps(report["source_bytes"]))
        if args.out:
            print(f"导出目录  {args.out}")
    print("使用 --json 查看逐文件摘要和来源。")

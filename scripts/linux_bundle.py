"""Package and smoke-test native glibc builds. Run on the target architecture."""

import argparse
import hashlib
import http.client
import importlib.metadata
import json
import os
import platform
from pathlib import Path
import selectors
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib

ROOT = Path(__file__).resolve().parents[1]
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
OUT = ROOT / "dist" / VERSION


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def notices(path):
    with path.open("w", encoding="utf-8") as stream:
        print("HubRelay build and runtime notices", file=stream)
        print(sys.version, file=stream)
        python_license = Path(os.__file__).parent / "LICENSE.txt"
        if python_license.exists():
            print(python_license.read_text(errors="replace"), file=stream)
        else:
            print("https://docs.python.org/3/license.html", file=stream)
        for dist in sorted(
            importlib.metadata.distributions(), key=lambda d: d.name.lower()
        ):
            print(dist.name, dist.version, file=stream)
            for file in dist.files or ():
                if ".dist-info/" in str(file) and file.name.lower().startswith(
                    ("license", "notice", "copying")
                ):
                    print(
                        Path(dist.locate_file(file)).read_text(errors="replace"),
                        file=stream,
                    )


def api_smoke(binary, directory, env, web):
    proc = subprocess.Popen(
        [binary, "ui" if web else "core", "--events"],
        cwd=directory,
        env=env,
        stdout=subprocess.PIPE,
        start_new_session=True,
    )
    try:
        # Read raw bytes to keep the randomly generated API secret out of CI logs.
        buf = b""
        with selectors.DefaultSelector() as poll:
            poll.register(proc.stdout, selectors.EVENT_READ)
            deadline = time.monotonic() + 35
            while buf.count(b"\n") < 2:
                require(
                    poll.select(max(0, deadline - time.monotonic())), "No startup event"
                )
                chunk = os.read(proc.stdout.fileno(), 32768)
                require(chunk and len(buf) < 65536, "Incomplete startup")
                buf += chunk
        info = json.loads(buf.splitlines()[1])
        require(
            info["event"] == "listening"
            and info["url"].startswith("http://127.0.0.1:"),
            "Unexpected listener",
        )

        def query(method, route, payload=None, auth=True):
            conn = http.client.HTTPConnection(info["url"].split("//")[1], timeout=10)
            try:
                headers = {"Content-Type": "application/json"}
                if auth:
                    headers["Authorization"] = "Bearer " + info["secret"]
                conn.request(
                    method, route, json.dumps(payload) if payload else None, headers
                )
                response = conn.getresponse()
                return response.status, response.read()
            finally:
                conn.close()

        require(
            query("GET", "/v1/info", auth=False)[0] == 401,
            "API accepted missing credentials",
        )
        require(
            json.loads(query("GET", "/v1/info")[1])["version"] == VERSION,
            "API version mismatch",
        )
        if web:
            for route in ("/", "/app.css", "/app.js"):
                status, body = query("GET", route, auth=False)
                require(status == 200 and len(body) > 500, f"Missing UI asset {route}")
        else:
            require(
                query("GET", "/", auth=False)[0] != 200, "Core unexpectedly serves UI"
            )
        status, raw = query("POST", "/v1/jobs", {"action": "status"})
        require(status == 202, "Could not start a status job")
        job = json.loads(raw)["id"]
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            state = json.loads(query("GET", "/v1/jobs/" + job)[1])["state"]
            if state != "running":
                require(state == "complete", "Packaged child failed")
                return
            time.sleep(0.2)
        raise RuntimeError("Status job timed out")
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGINT)
        try:
            proc.wait(timeout=12)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
        proc.stdout.close()


def bundle(arch, web):
    program = "hubrelay" if web else "hubrelay-core"
    name = ("HubRelay" if web else "HubRelay-Core") + f"-{VERSION}-linux-{arch}"
    archive = OUT / (name + ".tar.gz")
    with tempfile.TemporaryDirectory() as tmp:
        temp = Path(tmp)
        root = temp / name
        if web:
            shutil.copytree(OUT / "portable" / program, root, symlinks=True)
        else:
            root.mkdir()
            shutil.copy2(OUT / program, root / program)
        for f in [*ROOT.glob("*.md"), ROOT / "LICENSE", ROOT / "NOTICE"]:
            shutil.copy2(f, root / f.name)
        for folder in ("docs", "examples"):
            shutil.copytree(ROOT / folder, root / folder)
        notices(root / "THIRD_PARTY.txt")
        for f in root.rglob("*"):
            if f.is_symlink():
                require(
                    f.resolve(strict=True).is_relative_to(root.resolve()),
                    "External link in bundle",
                )
            require(
                f.name not in {"token", "stored_tokens", "cookies", ".env", "node.key"},
                "Unexpected credentials",
            )
        with tarfile.open(archive, "w:gz", compresslevel=6) as tar:
            tar.add(root, arcname=name)
        unpacked = temp / "test"
        unpacked.mkdir()
        with tarfile.open(archive) as tar:
            tar.extractall(unpacked, filter="data")
        binary = unpacked / name / program
        env = {"PATH": "/usr/bin:/bin", "HOME": tmp, "LANG": "C.UTF-8", "TMPDIR": tmp}
        result = subprocess.check_output(
            [binary, "--version"], cwd=unpacked, env=env, timeout=25
        )
        require(result.decode().strip() == VERSION, "Unexpected version")
        api_smoke(binary, unpacked, env, web)
    with archive.open("rb") as file:
        print(hashlib.file_digest(file, "sha256").hexdigest(), archive.name, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", choices=["x86_64", "aarch64"], required=True)
    args = parser.parse_args()
    require(
        sys.platform == "linux" and platform.machine() == args.arch,
        "Build on native Linux hardware",
    )
    print(platform.platform(), platform.libc_ver(), flush=True)
    bundle(args.arch, True)
    bundle(args.arch, False)

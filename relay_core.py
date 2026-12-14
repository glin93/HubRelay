"""Authenticated, loopback-only process API for HubRelay front ends."""

import argparse
from collections import OrderedDict
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import re
import secrets
import signal
import subprocess
import sys
from threading import RLock, Thread
from urllib.parse import urlsplit
import webbrowser

import relay_ui as ui

ASSETS = Path(__file__).parent / "hubrelay_web"
ACTIONS = {"inspect", "check", "pull", "download", "import", "share"}
SETTINGS = {"login", "logout", "status", "peer", "mirror"}
OPTIONS = {
    "kind",
    "file",
    "revision",
    "from-dir",
    "out",
    "mode",
    "origin",
    "mirror",
    "no-mirrors",
    "peer",
    "jobs",
    "bind",
    "allow",
    "transport",
    "bootstrap",
    "wan",
    "lan",
    "interface",
    "cache-only",
}
BIN = (
    [sys.executable]
    if getattr(sys, "frozen", False)
    else [sys.executable, str(Path(__file__).with_name("launch.py"))]
)


def arguments(obj, folder):
    if not isinstance(obj, dict):
        raise ValueError()
    action = obj.get("action")
    if not isinstance(action, str) or action not in ACTIONS | SETTINGS:
        raise ValueError()
    args = [action]
    if action in ACTIONS:
        repo = obj.get("repo", "")
        if not re.fullmatch(r"[\w-][\w.-]*/[\w-][\w.-]*", repo):
            raise ValueError()
        args.append(repo)
        opt = obj.get("options", {})
        if not isinstance(opt, dict):
            raise ValueError()
        for name, value in opt.items():
            if name not in OPTIONS:
                raise ValueError()
            if name in ("lan", "wan", "no-mirrors", "cache-only"):
                if type(value) is not bool:
                    raise ValueError()
                if value:
                    args.append("--" + name)
                continue
            for v in value if isinstance(value, list) else [value]:
                if type(v) not in (int, str) or not str(v) or len(str(v)) > 1024:
                    raise ValueError()
                if name == "peer" and not str(v).startswith(("iroh://", "wan://")):
                    raise ValueError()
                if name in ("out", "from-dir"):
                    v = Path(v).expanduser()
                    if not v.is_absolute():
                        v = folder / v
                args.append("--" + name + "=" + str(v))
        if (
            action in ("pull", "download")
            and "out" not in opt
            and not opt.get("cache-only")
        ):
            args.append("--out=" + str(folder / repo.split("/")[-1]))
    elif action in ("login", "logout"):
        service = obj.get("platform")
        if service not in ("hf", "ms"):
            raise ValueError()
        args.append(service)
        if action == "login":
            token = obj.get("token", "")
            if (
                not isinstance(token, str)
                or not 0 < len(token) < 8192
                or any(c.isspace() for c in token)
            ):
                raise ValueError()
            args.append("--stdin")
            if obj.get("keychain"):
                args.append("--keychain")
    elif action == "status":
        if obj.get("online"):
            args.append("--online")
    else:
        op = obj.get("operation")
        if op not in (
            ["list", "id", "discover", "add", "remove"]
            if action == "peer"
            else ["list", "add", "remove", "primary", "discover"]
        ):
            raise ValueError()
        args.append(op)
        if op in ("add", "remove", "primary"):
            value = obj.get("value")
            if not isinstance(value, str) or not value or value.startswith("-"):
                raise ValueError()
            args.append(value)
    return args + ["--events"]


class Manager:
    def __init__(self, folder):
        self.folder = folder
        self.jobs = OrderedDict()
        self.running = {}
        self.lock = RLock()

    def start(self, body):
        args = arguments(body, self.folder)
        action = args[0]
        uid = secrets.token_hex(8)
        with self.lock:
            if len(self.running) >= 8:
                raise ValueError()
            while len(self.jobs) >= 32:
                done = next(k for k in self.jobs if k not in self.running)
                del self.jobs[done]
            env = dict(os.environ)
            if getattr(sys, "frozen", False):
                env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
            proc = subprocess.Popen(
                BIN + args,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                env=env,
            )
            self.running[uid] = proc
            self.jobs[uid] = {
                "id": uid,
                "action": action,
                "repo": body.get("repo", "") if action in ACTIONS else "",
                "state": "running",
                "progress": {},
                "done": 0,
                "sources": {},
            }
            try:
                if action == "login":
                    proc.stdin.write((body["token"] + "\n").encode())
                proc.stdin.close()
            except BrokenPipeError:
                pass
            Thread(target=self.watch, args=(uid, proc), daemon=True).start()
        return uid

    def watch(self, uid, proc):
        job = self.jobs[uid]
        try:
            for line in proc.stdout:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(row, dict) or row.get("v") != 1:
                    continue
                event = row.get("event")
                with self.lock:
                    job["event"] = event
                    if event == "result":
                        job["result"] = row["data"]
                    elif event == "error":
                        job["error"] = row["message"]
                    elif event == "progress":
                        job["progress"][row["path"]] = row["completed"]
                    elif event == "file":
                        job["progress"].pop(row["path"], None)
                        job["done"] += row["verified_bytes"]
                        src = row["source"]
                        job["sources"][src] = (
                            job["sources"].get(src, 0) + row["verified_bytes"]
                        )
                    elif event in (
                        "discovery",
                        "plan",
                        "listening",
                        "advertised",
                        "retry",
                        "source",
                    ):
                        job[event] = row
        finally:
            proc.stdout.close()
            rc = proc.wait()
            with self.lock:
                self.running.pop(uid, None)
                job["state"] = (
                    "cancelled"
                    if job["state"] == "stopping"
                    else ("complete" if rc == 0 and "result" in job else "failed")
                )

    def cancel(self, uid):
        with self.lock:
            proc = self.running.get(uid)
            if proc and proc.poll() is None:
                self.jobs[uid]["state"] = "stopping"
                try:
                    os.killpg(proc.pid, signal.SIGINT)
                except ProcessLookupError:
                    pass

                def expire():
                    try:
                        proc.wait(timeout=6)
                    except subprocess.TimeoutExpired:
                        try:
                            os.killpg(proc.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass

                Thread(target=expire, daemon=True).start()

    def shutdown(self):
        with self.lock:
            running = list(self.running.items())
        for uid, _ in running:
            self.cancel(uid)
        for _, p in running:
            try:
                p.wait(timeout=9)
            except subprocess.TimeoutExpired:
                pass

    def get(self, uid=None):
        with self.lock:
            if uid:
                if uid not in self.jobs:
                    raise ValueError()
                return json.loads(json.dumps(self.jobs[uid]))
            return [
                {
                    **{k: v for k, v in row.items() if k not in ("progress", "result")},
                    "received": row["done"] + sum(row["progress"].values()),
                }
                for row in reversed(self.jobs.values())
            ]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def send(self, status, data, mime="application/json"):
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
        )
        self.end_headers()
        try:
            self.wfile.write(data)
        except OSError:
            pass

    def do_request(self):
        srv = self.server
        if (
            self.headers.get("Host") != srv.host
            or self.headers.get("Origin", srv.origin) != srv.origin
        ):
            return self.send(403, {})
        path = urlsplit(self.path).path
        static = {
            "/": ("index.html", "text/html"),
            "/app.js": ("app.js", "text/javascript"),
            "/app.css": ("app.css", "text/css"),
        }
        if srv.web and path in static and self.command == "GET":
            name, mime = static[path]
            return self.send(200, (ASSETS / name).read_bytes(), mime)
        auth = self.headers.get("Authorization", "")
        if not secrets.compare_digest(auth.encode(), ("Bearer " + srv.token).encode()):
            return self.send(401, {})
        manager = srv.manager
        try:
            if path == "/v1/info" and self.command == "GET":
                from launch import VERSION

                return self.send(
                    200,
                    {
                        "api": 1,
                        "version": VERSION,
                        "folder": str(manager.folder),
                        "actions": sorted(ACTIONS | SETTINGS),
                        "keychain": sys.platform == "darwin",
                    },
                )
            if path == "/v1/jobs":
                if self.command == "GET":
                    return self.send(200, manager.get())
                if self.command == "POST":
                    n = int(self.headers.get("Content-Length", 0))
                    if (
                        self.headers.get_content_type() != "application/json"
                        or not 0 < n <= 65536
                    ):
                        raise ValueError()
                    return self.send(
                        202, {"id": manager.start(json.loads(self.rfile.read(n)))}
                    )
            if re.fullmatch("/v1/jobs/[0-9a-f]{16}", path):
                uid = path.split("/")[-1]
                if self.command == "DELETE":
                    manager.cancel(uid)
                return self.send(200, manager.get(uid))
            self.send(404, {})
        except (OSError, TypeError, ValueError, RecursionError):
            self.send(400, {"error": "Invalid job, parameters or capacity"})

    do_GET = do_POST = do_DELETE = do_request


def server(port, folder, web):
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.host = "127.0.0.1:" + str(srv.server_port)
    srv.origin = "http://" + srv.host
    srv.token = secrets.token_urlsafe(32)
    srv.manager = Manager(folder)
    srv.web = web
    return srv


def main(argv, cmd):
    p = argparse.ArgumentParser(prog="hubrelay " + cmd)
    p.add_argument("--port", type=int, default=0)
    p.add_argument(
        "--folder", type=Path, default=Path.home() / "Downloads" / "HubRelay"
    )
    p.add_argument("--open", action="store_true")
    args = p.parse_args(argv)
    with server(args.port, args.folder.expanduser().resolve(), cmd == "ui") as srv:
        url = srv.origin + "/#" + srv.token
        if ui.events:
            ui.emit("listening", url=srv.origin, secret=srv.token)
        else:
            print(url if srv.web else f"{srv.origin}  Bearer {srv.token}", flush=True)
        if args.open and srv.web:
            webbrowser.open(url)
        try:
            srv.serve_forever()
        finally:
            srv.manager.shutdown()

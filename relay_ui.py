"""Versioned local CLI protocol. Never serialize SDK exceptions or peer credentials."""

import json
import sys
import threading
import time

_lock = threading.Lock()
events = False
machine = False
started = time.monotonic()
seq = 0


def emit(event, **fields):
    global seq
    with _lock:
        if events:
            seq += 1
            print(
                json.dumps(
                    {
                        "v": 1,
                        "seq": seq,
                        "event": event,
                        "elapsed_ms": round((time.monotonic() - started) * 1000),
                        **fields,
                    },
                    ensure_ascii=False,
                ),
                flush=True,
            )
        elif not machine and event in ("file", "listening", "retry", "plan", "resume"):
            print(
                f"[{event}] " + "  ".join(f"{k}={v}" for k, v in fields.items()),
                file=sys.stderr,
                flush=True,
            )


def result(value):
    if events:
        emit("result", data=value)
    else:
        print(json.dumps(value, ensure_ascii=False, indent=2))


def fail(code, message):
    if events:
        emit("error", code=code, message=message)
    elif machine:
        print(
            json.dumps(
                {"error": {"code": code, "message": message}}, ensure_ascii=False
            )
        )
    else:
        print(f"{code} · {message}", file=sys.stderr)

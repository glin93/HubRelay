"""HubRelay command line. Configure private SDK stores before lazy SDK imports."""

import os
from pathlib import Path
import sys
import argparse
import getpass
import logging
import json
import tempfile

import relay_ui as ui

VERSION = "0.2.0"
HOME = (
    Path(os.getenv("HUBRELAY_HOME", Path.home() / ".config/hubrelay"))
    .expanduser()
    .absolute()
)
HELP = """HubRelay  ·  模型与数据集验真、P2SP 下载

  hubrelay ui                                启动本地界面和核心 API
  hubrelay core                              仅启动本地核心 API
  hubrelay router --wan                      运行公网发现路由节点
  hubrelay release --help                    多签、透明日志、时间戳
  hubrelay inspect Qwen/Qwen4-35B-A3B       对比两个官方仓库的文件摘要
  hubrelay pull Qwen/Qwen4-35B-A3B          优先从节点获取，缺少的文件由官方 SDK 补齐
  hubrelay pull OWNER/NAME --mode peers     仅节点，按固定节点公钥核对签名清单
  hubrelay download OWNER/NAME --origin hf  仅官方 SDK 下载完整仓库
  hubrelay check OWNER/NAME --from-dir DIR  核对本地内容
  hubrelay import OWNER/NAME --from-dir DIR 导入已核对内容
  hubrelay share OWNER/NAME                 显式分享选中的已核对文件
  hubrelay mirror add URL ... | primary URL | list | remove URL  配置主镜像和备选镜像
  hubrelay mirror discover                  从镜像站发现路由节点
  hubrelay station FILE                     以镜像站已有目录运行多仓库常驻节点
  hubrelay peer discover                     查找同一局域网的分享节点
  hubrelay peer add URI | list | remove URI 配置节点
  hubrelay login hf | ms                    保存官方平台令牌
  hubrelay status [--online]                查看配置或验证登录
  hubrelay logout hf | ms                   清除本工具保存的登录
  hubrelay witness --help                   独立的签名与离线验真

  --json 返回 JSON，--events 输出逐行 JSON 事件。用子命令 --help 查看参数。"""


def setup():
    os.umask(0o077)
    os.environ.update(
        HF_TOKEN_PATH=str(HOME / "hf" / "token"),
        MODELSCOPE_HOME=str(HOME / "ms"),
        HF_ENDPOINT="https://huggingface.co",
        MODELSCOPE_ENDPOINT="https://modelscope.cn",
        HF_HUB_DISABLE_TELEMETRY="1",
        HF_HUB_DISABLE_PROGRESS_BARS="1",
        HF_HUB_VERBOSITY="error",
        TQDM_DISABLE="1",
    )
    os.environ.pop("HUGGINGFACE_CO_STAGING", None)
    logging.disable(logging.WARNING)


def vault():
    if sys.platform != "darwin":
        raise ValueError("macOS only")
    from keyring.backends.macOS import Keyring

    return Keyring()


def label():
    from hashlib import sha256

    return "HubRelay-" + sha256(str(HOME).encode()).hexdigest()[:16]


def activate(services):
    for service in services:
        name = "HF_TOKEN" if service == "hf" else "MODELSCOPE_API_TOKEN"
        if (HOME / service / "keychain").is_file() and not os.getenv(name):
            token = vault().get_password(label(), service)
            if not token:
                raise ValueError("Keychain item unavailable")
            os.environ[name] = token


def saved():
    from modelscope_hub import HubConfig

    return {
        "hf": (HOME / "hf" / "keychain").is_file() or (HOME / "hf" / "token").is_file(),
        "ms": (HOME / "ms" / "keychain").is_file()
        or bool(HubConfig(config_dir=HOME / "ms").load_token()),
    }


def peers():
    path = HOME / "peers.json"
    return json.loads(path.read_text()) if path.exists() else []


def utility(cmd, argv):
    from hubrelay import need, HF, MS, HfApi, HubApi, Refused
    from modelscope_hub import HubConfig
    from huggingface_hub import login, constants
    from filelock import FileLock
    from relay_net import identity, parse

    p = argparse.ArgumentParser(prog="hubrelay " + cmd)
    if cmd == "status":
        p.add_argument("--online", action="store_true")
        opts = p.parse_args(argv)
        config = saved()
        platforms = {}
        for service, env in (
            ("hf", ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN")),
            ("ms", ("MODELSCOPE_API_TOKEN",)),
        ):
            row = {
                "saved": config[service],
                "environment": any(os.getenv(name) for name in env),
            }
            row["storage"] = (
                "keychain"
                if (HOME / service / "keychain").is_file()
                else "sdk"
                if config[service]
                else None
            )
            if opts.online and (row["saved"] or row["environment"]):
                try:
                    activate([service])
                    user = (
                        HfApi(endpoint=HF).whoami(token=True)["name"]
                        if service == "hf"
                        else HubApi(endpoint=MS).whoami().username
                    )
                    row.update(verified=bool(user), account=user)
                except Exception:
                    row.update(verified=False)
            platforms[service] = row
        node = (
            identity(HOME).public().to_bytes().hex()
            if (HOME / "node.key").exists()
            else None
        )
        return ui.result(
            {
                "version": VERSION,
                "platforms": platforms,
                "node_id": node,
                "peers": peers(),
            }
        )
    if cmd == "peer":
        p.add_argument("action", choices=["add", "remove", "list", "id", "discover"])
        p.add_argument("uri", nargs="?")
        p.add_argument("--interface", help="IPv4 address for mDNS")
        opts = p.parse_args(argv)
        if opts.action == "discover":
            from relay_discovery import discover

            return ui.result({"peers": discover(opts.interface), "auto_trust": False})
        if opts.action == "id":
            return ui.result({"node_id": identity(HOME).public().to_bytes().hex()})
        HOME.mkdir(parents=True, exist_ok=True, mode=0o700)
        with FileLock(str(HOME / "peers.lock"), timeout=5):
            rows = peers()
            if opts.action != "list":
                need(
                    opts.uri and opts.uri.startswith(("iroh://", "wan://")),
                    "Specify iroh://NODE_ID@IPv4:PORT",
                )
                parse(opts.uri)
                if opts.action == "add" and opts.uri not in rows:
                    rows.append(opts.uri)
                if opts.action == "remove" and opts.uri in rows:
                    rows.remove(opts.uri)
                need(len(rows) <= 16, "Maximum 16 direct peers")
                with tempfile.NamedTemporaryFile(mode="w", dir=HOME, delete=False) as f:
                    json.dump(rows, f)
                os.replace(f.name, HOME / "peers.json")
            return ui.result({"peers": rows})
    p.add_argument("platform", choices=["hf", "ms"])
    if cmd == "login":
        p.add_argument(
            "--keychain",
            action="store_true",
            help="Verify with SDK and store in macOS Keychain",
        )
        p.add_argument(
            "--stdin", action="store_true", help="Read token from an anonymous pipe"
        )
    opts = p.parse_args(argv)
    service = opts.platform
    store = HOME / service
    store.mkdir(mode=0o700, parents=True, exist_ok=True)
    need(
        Path(constants.HF_TOKEN_PATH) == HOME / "hf" / "token"
        and Path(constants.HF_STORED_TOKENS_PATH) == HOME / "hf" / "stored_tokens",
        "Unexpected credential store",
    )
    config = HubConfig(endpoint=MS, config_dir=HOME / "ms")
    with FileLock(str(store / "auth.lock"), timeout=5):
        if cmd == "login":
            if opts.stdin:
                need(not sys.stdin.isatty(), "Use interactive login or pipe a token")
                token = sys.stdin.readline(8192).strip()
            else:
                need(sys.stdin.isatty(), "Use --stdin to read a token from a pipe")
                url = (
                    "https://huggingface.co/settings/tokens"
                    if service == "hf"
                    else "https://modelscope.cn/my/access/token"
                )
                print("请使用官方只读 Token · " + url, file=sys.stderr)
                token = getpass.getpass("Token (输入隐藏) > ").strip()
            need(token and not any(x.isspace() for x in token), "Invalid token format")
            if opts.keychain:
                if service == "hf":
                    need(
                        HfApi(endpoint=HF, token=token).whoami(token=token).get("name"),
                        "Invalid HF token",
                    )
                else:
                    need(
                        HubApi(endpoint=MS, token=token).whoami().username,
                        "Invalid MS token",
                    )
                vault().set_password(label(), service, token)
                (store / "keychain").touch(mode=0o600)
                if service == "hf":
                    for f in ("token", "stored_tokens"):
                        (store / f).unlink(missing_ok=True)
                else:
                    config.clear_token()
            elif (store / "keychain").exists():
                raise Refused("Logout before switching storage")
            elif service == "hf":
                login(token=token, add_to_git_credential=False, skip_if_logged_in=False)
            else:
                HubApi(config=config).login(token)
            for path in store.rglob("*"):
                if path.is_file() and not path.is_symlink():
                    path.chmod(0o600)
        elif (store / "keychain").exists():
            vault().delete_password(label(), service)
            (store / "keychain").unlink()
        elif service == "hf":
            # SDK logout also erases unrelated Git credentials. Only remove our own files.
            for file in ("token", "stored_tokens"):
                (store / file).unlink(missing_ok=True)
        else:
            config.clear_token()
        state = saved()[service]
        need(
            state == (cmd == "login"),
            "Credential store did not reflect the requested change",
        )
        ui.result({"platform": service, "saved": state})


def dispatch():
    argv = sys.argv[1:]
    if Path(sys.argv[0]).name == "hubrelay-core" and (
        not argv or argv[0] in ("--port", "--folder")
    ):
        argv.insert(0, "core")
    if not argv or argv[0] in ("--help", "-h"):
        print(HELP)
        return
    if argv[0] == "--version":
        print(VERSION)
        return
    cmd = argv.pop(0)
    ui.events = "--events" in argv
    ui.machine = ui.events or "--json" in argv
    argv = [x for x in argv if x not in ("--events", "--json")]
    setup()
    ui.emit("start", command=cmd if cmd in HELP.split() else "command", version=VERSION)
    if cmd in ("login", "logout", "status", "peer"):
        return utility(cmd, argv)
    if cmd == "mirror":
        from relay_mirrors import configure

        return configure(argv, HOME)
    if cmd in ("core", "ui"):
        import relay_core

        if cmd == "ui" and not (relay_core.ASSETS / "index.html").exists():
            from hubrelay import Refused

            raise Refused("Core-only build. Use core or the portable UI build.")
        return relay_core.main(argv, cmd)
    if cmd == "station":
        import relay_station

        activate(["hf", "ms"])
        return relay_station.main(argv, HOME)
    if cmd == "router":
        import relay_wan

        return relay_wan.main(argv, HOME)
    if cmd == "release":
        import relay_release

        return relay_release.main(argv)
    if cmd == "witness":
        if argv and argv[0] == "attest":
            activate(["hf", "ms"])
        import witness
        from contextlib import redirect_stdout
        import io

        sys.argv = ["hubrelay witness", *argv]
        if not ui.machine or "--help" in argv:
            return witness.main()
        if argv and argv[0] == "verify":
            sys.argv.append("--json")
        buf = io.StringIO()
        with redirect_stdout(buf):
            witness.main()
        return ui.result(
            {"public_key": buf.getvalue().strip()}
            if argv[0] == "keygen"
            else json.loads(buf.getvalue())
        )
    import hubrelay

    sys.argv = ["hubrelay", cmd, *argv] + (["--json"] if ui.machine else [])
    return hubrelay.main()


def entry():
    try:
        dispatch()
    except SystemExit as error:
        if error.code and ui.machine:
            ui.fail("invalid_arguments", "命令参数错误，请查看对应命令的 --help")
        return error.code
    except KeyboardInterrupt:
        ui.fail("cancelled", "已中断，可再次执行原命令续传")
        return 130
    except Exception as error:
        from hubrelay import Refused

        code = type(error).__name__
        message = (
            str(error)
            if isinstance(error, Refused)
            else "操作未完成，请检查凭据、仓库、路径及网络连接"
        )
        if isinstance(error, OSError) and error.errno == 28:
            message = "磁盘空间不足"
        ui.fail(code, message)
        return 1


if __name__ == "__main__":
    from multiprocessing import freeze_support

    freeze_support()
    sys.exit(entry())

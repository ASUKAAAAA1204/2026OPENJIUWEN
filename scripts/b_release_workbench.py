"""Serve the Vue workbench locally with one or three native SDK workers."""
from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from assurance_ledger.config import PlatformConfig, WorkerConfig


def filesystem_path(path: Path) -> Path:
    """Windows setup subprocesses inherit this path, including the long-path prefix."""
    absolute = str(path.resolve())
    if os.name != "nt" or absolute.startswith("\\\\?\\"):
        return Path(absolute)
    if absolute.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + absolute[2:])
    return Path("\\\\?\\" + absolute)


def initialize(state: Path) -> None:
    if state.is_relative_to((ROOT / "ui/dist").resolve()):
        raise ValueError("请选择网页构建目录以外的位置保存本地实例。")
    if state.exists():
        raise ValueError("该实例目录已存在。启动它请用 serve，新建实例请选一个新目录。")
    state.parent.mkdir(parents=True, exist_ok=True)
    # Existing setup commands use their working directory for the database and keys.
    # Stage both together so an interrupted setup can be retried at the same path.
    with tempfile.TemporaryDirectory(dir=filesystem_path(state.parent)) as temp:
        stage = Path(temp) / "instance"
        stage.mkdir(mode=0o700)
        env = {k: v for k, v in os.environ.items() if not k.startswith("TEMIS_")}
        admin = [sys.executable, str(ROOT / "scripts/create_admin.py"), "--username", "reviewer",
                 "--display-name", "演示评审"]
        if os.environ.get("TEMIS_DEMO_ADMIN_PASSWORD"):
            env["TEMIS_DEMO_ADMIN_PASSWORD"] = os.environ["TEMIS_DEMO_ADMIN_PASSWORD"]
            admin.extend(["--password-env", "TEMIS_DEMO_ADMIN_PASSWORD"])
        subprocess.run(admin, cwd=stage, env=env, check=True)
        env.pop("TEMIS_DEMO_ADMIN_PASSWORD", None)
        subprocess.run([sys.executable, str(ROOT / "scripts/init_checkpoint_key.py")],
                       cwd=stage, env=env, check=True, stdout=subprocess.DEVNULL)
        stage.rename(filesystem_path(state))
    print(f"实例已创建。登录名 reviewer，验签公钥在 {state / 'data/keys/checkpoint-public.pem'}")


def serve(state: Path, interpreter: Path, env_file: Path, port: int, *,
          frameworks_python: Path | None = None) -> None:
    import uvicorn
    from starlette.staticfiles import StaticFiles

    from assurance_ledger.api.app import create_app
    from assurance_ledger.rail.model_config import load_deepseek_settings

    config = PlatformConfig.load(root=state, environ={})
    if os.name == "nt":
        # SQLite, keys and exports may be deep below the instance directory. The
        # tool workspace keeps its ordinary local path for the platform's Gate.
        storage = PlatformConfig.load(root=filesystem_path(state), environ={}).storage
        config = replace(config, storage=storage)
    if not all(path.is_file() for path in (config.database, config.storage.checkpoint_private_key_path,
                                           config.storage.checkpoint_public_key_path)):
        raise ValueError("实例缺少数据库或签名密钥，请选择已初始化的实例目录。")
    ui = ROOT / "ui/dist"
    if state.is_relative_to(ui.resolve()) or env_file.is_relative_to(ui.resolve()):
        raise ValueError("实例和模型配置须保存在网页构建目录之外。")
    if not (ui / "index.html").is_file():
        raise ValueError("尚未构建工作台，请在 ui 目录运行 npm ci 和 npm run build。")
    if not interpreter.is_file():
        raise ValueError("找不到 openJiuwen 环境的 Python 解释器。")
    workers = [WorkerConfig("openjiuwen", "openJiuwen", str(interpreter))]
    if frameworks_python is not None:
        if not frameworks_python.is_file():
            raise ValueError("找不到 LangGraph 和 OpenAI Agents SDK 共用的 Python 解释器。")
        workers.extend((
            WorkerConfig("graph", "LangGraph", str(frameworks_python)),
            WorkerConfig("agents", "OpenAI Agents SDK", str(frameworks_python)),
        ))
    if not env_file.is_file():
        raise ValueError("找不到本地模型配置文件。")
    load_deepseek_settings(env_file, environ={})
    if not 1 <= port <= 65535:
        raise ValueError("端口须在 1 到 65535 之间。")
    address = f"127.0.0.1:{port}"
    # The worker registers via HTTP once the server is accepting requests.
    config = replace(config, server=replace(config.server, bind=address, internal_bind=address,
                                             public_origin=f"http://{address}", startup_wait_seconds=0),
                     start_workers=True, workers=tuple(workers))
    # This local example takes model settings from the chosen file and has no external tool destinations.
    for name in tuple(os.environ):
        if name.startswith(("MODEL_", "DEEPSEEK_", "TEMIS_WORKER_GIT_AUTH_")) or name in {
            "TEMIS_DEMO_ADMIN_PASSWORD", "TEMIS_DEMO_REQUESTER_PASSWORD", "TEMIS_WORKER_GIT_TARGETS",
            "TEMIS_WORKER_NOTICE_URL",
        }:
            del os.environ[name]
    os.environ["MODEL_ENV_FILE"] = str(env_file)
    app = create_app(config)
    app.mount("/", StaticFiles(directory=ui, html=True), name="workbench")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", port))
        # Allow an approval window to finish, then let the platform close its
        # writer and stop its worker even if an idle HTTP connection lingers.
        drain = config.security.approval_timeout_seconds + config.server.shutdown_grace_seconds
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, access_log=False,
                                              timeout_graceful_shutdown=drain))
        print(f"工作台 http://{address}  登录名 reviewer  工作区 {config.workspaces[0].path}", flush=True)
        server.run(sockets=[listener])
        if not server.started:
            raise ValueError("中央服务启动失败，请查看上方的启动日志。")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    init = commands.add_parser("init", help="创建独立的本地账号、数据库和签名密钥")
    run = commands.add_parser("serve", help="启动真实工作台与受控文件 worker")
    for command in (init, run):
        command.add_argument("--state-dir", type=Path, default=ROOT / "outputs/b-release-workbench")
    run.add_argument("--openjiuwen-python", required=True, type=Path)
    run.add_argument("--frameworks-python", type=Path, help="另启动 LangGraph 和 OpenAI Agents SDK")
    run.add_argument("--env-file", required=True, type=Path)
    run.add_argument("--port", type=int, default=8081)
    args = parser.parse_args(argv)
    try:
        state = args.state_dir.resolve()
        if args.action == "init":
            initialize(state)
        else:
            # An absolute interpreter path must retain a POSIX venv's symlink.
            serve(state, args.openjiuwen_python.absolute(), args.env_file.resolve(), args.port,
                  frameworks_python=args.frameworks_python.absolute() if args.frameworks_python else None)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"启动准备失败：{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

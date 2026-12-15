"""D3 本地生命周期演练：多轮启动 / 健康检查 / 停止 + 备份恢复。

只使用本机回环端口与独立临时目录，不启动框架 worker、不联网、不调用模型。
Docker 镜像级演练不在本脚本范围内：本脚本验证的是同一中央应用的裸机生命周期。

用法：<python> scripts/verify_platform_lifecycle.py --output outputs/d3-<ts>
退出码：0 PASS；3 有任何一轮或备份恢复失败。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from assurance_ledger.ledger.chain import verify_database  # noqa: E402
from assurance_ledger.ledger.migrations import LATEST_VERSION  # noqa: E402

EXIT_PASS = 0
EXIT_FAIL = 3


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _get(url: str, timeout: float = 2.0) -> tuple[int, dict | None]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            body = response.read()
            try:
                parsed = json.loads(body.decode("utf-8"))
            except ValueError:
                parsed = None
            return response.status, parsed
    except urllib.error.HTTPError as error:
        body = error.read()
        try:
            parsed = json.loads(body.decode("utf-8"))
        except ValueError:
            parsed = None
        return error.code, parsed


def _port_closed(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) != 0


def _write_config(workdir: Path, port: int) -> Path:
    db = (workdir / "data" / "platform.db").as_posix()
    python = Path(sys.executable).as_posix()
    text = f"""[server]
bind = "127.0.0.1:{port}"
internal_bind = "127.0.0.1:{port}"
public_origin = "http://127.0.0.1:{port}"
start_workers = false
startup_wait_seconds = 5
shutdown_grace_seconds = 3
metrics_enabled = false

[storage]
database = "{db}"
outputs = "{(workdir / 'outputs').as_posix()}"
keys = "{(workdir / 'data' / 'keys').as_posix()}"
backups = "{(workdir / 'data' / 'backups').as_posix()}"
snapshots = "{(workdir / 'data' / 'snapshots').as_posix()}"

[security]
allowed_root = "{(workdir / 'workspaces').as_posix()}"
secure_cookies = false
operator_skills = ["code-assistant"]

[[workspaces]]
id = "workspace"
path = "{(workdir / 'workspaces' / 'workspace').as_posix()}"

[[skills]]
id = "code-assistant"
version = "1.0.0"

[workers.openjiuwen]
python = "{python}"
enabled = false

[workers.langgraph]
python = "{python}"
enabled = false

[workers.agents]
python = "{python}"
enabled = false
"""
    path = workdir / "config.toml"
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def _start_cycle(workdir: Path, config: Path, port: int, round_no: int) -> dict:
    log = workdir / f"round-{round_no}.log"
    env = dict(os.environ)
    env.update({"PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"})
    with log.open("wb") as stream:
        process = subprocess.Popen(
            [sys.executable, "scripts/run_platform.py", "--config", str(config),
             "--no-workers"],
            cwd=str(ROOT), env=env, stdout=stream, stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
    started = time.monotonic()
    health = None
    ready = None
    deadline = started + 60
    while time.monotonic() < deadline:
        if process.poll() is not None:
            break
        try:
            status, body = _get(f"http://127.0.0.1:{port}/healthz", timeout=1.0)
            if status == 200 and (body or {}).get("status") == "ok":
                health = {"status": status, "body": body}
                ready = _get(f"http://127.0.0.1:{port}/readyz", timeout=2.0)
                break
        except (urllib.error.URLError, OSError, TimeoutError):
            pass
        time.sleep(0.1)
    ready_seconds = round(time.monotonic() - started, 3)
    healthy = health is not None

    stopped = time.monotonic()
    exit_code = process.poll()
    if exit_code is None:
        # uvicorn 0.54 在 Windows 同时监听 SIGBREAK；用 CTRL_BREAK 触发 lifespan 正常收尾。
        try:
            process.send_signal(signal.CTRL_BREAK_EVENT)
        except (ValueError, OSError):
            process.terminate()
        try:
            exit_code = process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            process.kill()
            exit_code = process.wait(timeout=10)
            exit_code = exit_code if exit_code is not None else -9
    stop_seconds = round(time.monotonic() - stopped, 3)
    # 等端口真正释放，避免下一轮拿到同一端口时误判为已启动。
    closed = False
    close_deadline = time.monotonic() + 10
    while time.monotonic() < close_deadline:
        if _port_closed(port):
            closed = True
            break
        time.sleep(0.1)
    ready_status, ready_body = (ready if ready is not None else (None, None))
    checks = (ready_body or {}).get("checks", {}) if isinstance(ready_body, dict) else {}
    return {
        "round": round_no,
        "healthy": healthy,
        "ready_seconds": ready_seconds,
        "healthz": health,
        "readyz_status": ready_status,
        "readyz_mode": (ready_body or {}).get("mode") if isinstance(ready_body, dict) else None,
        "readyz_checks": checks,
        "stop_seconds": stop_seconds,
        "exit_code": exit_code,
        "port_closed": closed,
        "log": log.relative_to(ROOT).as_posix(),
    }


def _table_counts(path: Path) -> dict[str, int]:
    with sqlite3.connect(path) as db:
        names = [row[0] for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        return {name: db.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
                for name in names}


def _backup_and_restore(workdir: Path, config: Path, database: Path) -> dict:
    backup = workdir / "backup" / "platform.db"
    backup.parent.mkdir(parents=True, exist_ok=True)
    run = subprocess.run(
        [sys.executable, "scripts/backup_db.py", "--config", str(config),
         "--destination", str(backup), "--no-checkpoint"],
        cwd=str(ROOT), capture_output=True, text=True, timeout=120)
    result: dict = {
        "backup_exit": run.returncode,
        "backup_stdout": run.stdout.strip(),
        "backup_stderr": run.stderr.strip(),
    }
    if run.returncode != 0 or not backup.is_file():
        return {**result, "status": "FAIL", "reason": "backup-failed"}

    restored = workdir / "restore" / "platform.db"
    restored.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(backup, restored)
    with sqlite3.connect(restored) as db:
        integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
        version = db.execute(
            "SELECT COALESCE(MAX(version),0) FROM schema_version").fetchone()[0]
        chain = verify_database(db)
    source_counts = _table_counts(database)
    restored_counts = _table_counts(restored)
    digest = hashlib.sha256(restored.read_bytes()).hexdigest()
    status = (
        integrity == "ok"
        and int(version) >= LATEST_VERSION
        and chain["status"] in ("verified", "unverified")
        and source_counts == restored_counts
    )
    return {
        **result,
        "status": "PASS" if status else "FAIL",
        "backup_sha256": hashlib.sha256(backup.read_bytes()).hexdigest(),
        "restore_sha256": digest,
        "integrity_check": integrity,
        "schema_version": int(version),
        "chain_status": chain["status"],
        "table_counts_equal": source_counts == restored_counts,
        "table_count": len(source_counts),
        "rows": sum(source_counts.values()),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="verify_platform_lifecycle")
    parser.add_argument("--output", type=Path, required=True,
                        help="证据目录（必须不存在或为空）")
    parser.add_argument("--rounds", type=int, default=3, choices=[1, 2, 3, 5])
    args = parser.parse_args(argv)
    destination = args.output.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    if any(destination.iterdir()):
        print(f"证据目录非空：{destination}", file=sys.stderr)
        return EXIT_FAIL

    port = _free_port()
    config = _write_config(destination, port)
    rounds = []
    for index in range(1, args.rounds + 1):
        rounds.append(_start_cycle(destination, config, port, index))
        if not rounds[-1]["healthy"] or not rounds[-1]["port_closed"]:
            break

    healthy_rounds = [item for item in rounds if item["healthy"] and item["port_closed"]]
    database = destination / "data" / "platform.db"
    backup = (
        _backup_and_restore(destination, config, database)
        if database.is_file() else
        {"status": "FAIL", "reason": "database-missing"}
    )

    essential_checks = [
        item["readyz_checks"].get("database_writable") is True
        and item["readyz_checks"].get("schema_current") is True
        for item in rounds
    ]
    status = (
        len(healthy_rounds) == args.rounds
        and all(essential_checks)
        and backup.get("status") == "PASS"
    )
    report = {
        "status": "PASS" if status else "FAIL",
        "schema_version": "temisguard-d3-lifecycle-v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "scope": "central-only lifecycle; framework workers intentionally not started",
        "port": port,
        "rounds": rounds,
        "backup_restore": backup,
    }
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    (destination / "summary.json").write_text(text, encoding="utf-8", newline="\n")
    print(text, end="")
    return EXIT_PASS if status else EXIT_FAIL


if __name__ == "__main__":
    raise SystemExit(main())

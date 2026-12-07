"""D3 容器生命周期演练：镜像编排三轮启动 / 健康检查 / 停止。

依赖本机 Docker 守护进程与 docker-compose；不联网调用模型，不使用模型密钥。
镜像级动作全部通过 compose 项目隔离，命名卷保留数据并在停止后校验。

用法：python scripts/verify_docker_lifecycle.py --output outputs/d3-docker-<ts>
退出码：0 PASS；3 任一轮失败或数据卷缺失。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXIT_PASS = 0
EXIT_FAIL = 3
APP_IMAGE = "temisguard/app:v2.7"


def _compose(project: str, override: Path | None, args: list[str],
             timeout: int = 600) -> subprocess.CompletedProcess:
    files: list[str] = []
    if override is not None:
        files = ["-f", str(ROOT / "docker-compose.yml"), "-f", str(override)]
    return subprocess.run(
        ["docker-compose", *files, "-p", project, *args], cwd=str(ROOT),
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout)


def _docker(args: list[str], timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["docker", *args], cwd=str(ROOT), capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=timeout)


def _get(base: str, path: str) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(f"{base}{path}", timeout=5) as response:
            return response.status, response.read(4096).decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read(4096).decode("utf-8", "replace")


def _container_health(project: str) -> dict[str, str]:
    status = {}
    for service in ("app", "web"):
        name = f"{project}-{service}-1"
        result = _docker(["inspect", "--format", "{{.State.Health.Status}}", name])
        status[service] = result.stdout.strip() if result.returncode == 0 else "missing"
    return status


def _service_status(project: str, override: Path) -> list[dict]:
    result = _compose(project, override, ["ps", "--format", "json"])
    if result.returncode != 0:
        return []
    rows = []
    for line in result.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        rows.append({key: row.get(key) for key in ("Name", "Service", "State", "Health")})
    return rows


def _project_containers(project: str) -> list[str]:
    result = _docker(["ps", "-a", "--filter",
                      f"label=com.docker.compose.project={project}",
                      "--format", "{{.Names}}"])
    return [line for line in result.stdout.splitlines() if line.strip()]


def _cycle(project: str, override: Path, base: str, round_no: int) -> dict:
    started = time.monotonic()
    up = _compose(project, override, ["up", "-d", "--wait"], timeout=900)
    up_seconds = round(time.monotonic() - started, 2)
    record: dict = {
        "round": round_no,
        "up_exit": up.returncode,
        "up_seconds": up_seconds,
        "services": _service_status(project, override),
        "health": _container_health(project),
    }
    if up.returncode != 0:
        failed_down = _compose(project, override, ["down"], timeout=300)
        record.update({
            "status": "FAIL",
            "cleanup_exit": failed_down.returncode,
            "stderr": up.stderr[-2000:],
        })
        return record

    healthz = _get(base, "/healthz")
    readyz = _get(base, "/readyz")
    index = _get(base, "/")
    record.update({
        "http_healthz": {"status": healthz[0], "body": healthz[1][:300]},
        "http_readyz": {"status": readyz[0], "body": readyz[1][:600]},
        "http_index_status": index[0],
        "http_index_has_app": "TemisGuard" in index[1] or 'id="app"' in index[1],
    })

    stopped = time.monotonic()
    down = _compose(project, override, ["down"], timeout=300)
    down_seconds = round(time.monotonic() - stopped, 2)
    remaining = _project_containers(project)
    record.update({
        "down_exit": down.returncode,
        "down_seconds": down_seconds,
        "containers_after_down": remaining,
    })
    ok = (
        up.returncode == 0
        and down.returncode == 0
        and not remaining
        and healthz[0] == 200
        and index[0] == 200
        and record["health"].get("app") == "healthy"
        and record["health"].get("web") == "healthy"
    )
    record["status"] = "PASS" if ok else "FAIL"
    return record


def _volume_name(project: str, volume: str) -> str:
    listing = _docker(["volume", "ls", "--format", "{{.Name}}"]).stdout.splitlines()
    for name in listing:
        if name == f"{project}_{volume}":
            return name
    raise SystemExit(f"未找到数据卷：{project}_{volume}")


def _volume_probe(project: str) -> dict:
    volume = _volume_name(project, "temis-data")
    code = (
        "import sqlite3,sys;c=sqlite3.connect('/data/platform.db');"
        "print(c.execute('select coalesce(max(version),0) from schema_version').fetchone()[0])"
    )
    result = _docker(["run", "--rm", "--entrypoint", "python",
                      "-v", f"{volume}:/data", APP_IMAGE, "-c", code], timeout=180)
    return {
        "volume": volume,
        "exit": result.returncode,
        "schema_version": result.stdout.strip(),
        "stderr": result.stderr.strip()[-500:],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="verify_docker_lifecycle")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--project", default="temis-d3-20261207")
    parser.add_argument("--web-port", type=int, default=18080,
                        help="宿主机回环端口；默认 18080 避开本机其他 8080 服务")
    parser.add_argument("--rounds", type=int, default=3, choices=[1, 2, 3])
    args = parser.parse_args(argv)
    destination = args.output.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    if any(destination.iterdir()):
        print(f"证据目录非空：{destination}", file=sys.stderr)
        return EXIT_FAIL

    override = destination / "compose.override.yml"
    override.write_text(
        "services:\n"
        "  app:\n"
        "    environment:\n"
        f"      TEMIS_PUBLIC_ORIGIN: \"http://127.0.0.1:{args.web_port}\"\n"
        "  web:\n"
        "    ports: !override\n"
        f"      - \"127.0.0.1:{args.web_port}:8080\"\n",
        encoding="utf-8", newline="\n")
    base = f"http://127.0.0.1:{args.web_port}"
    docker = _docker(["info", "--format", "{{.ServerVersion}}"])
    compose = _compose(args.project, override, ["version"])
    records = []
    for index in range(1, args.rounds + 1):
        records.append(_cycle(args.project, override, base, index))
        if records[-1]["status"] != "PASS":
            break
    volume = _volume_probe(args.project) if len(records) == args.rounds else {}
    status = (
        docker.returncode == 0 and compose.returncode == 0
        and len(records) == args.rounds
        and all(item["status"] == "PASS" for item in records)
        and int(volume.get("schema_version") or 0) >= 5
    )
    report = {
        "status": "PASS" if status else "FAIL",
        "schema_version": "temisguard-d3-docker-v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "docker": docker.stdout.strip(),
        "compose": compose.stdout.strip(),
        "project": args.project,
        "rounds": records,
        "volume_probe": volume,
    }
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    (destination / "summary.json").write_text(text, encoding="utf-8", newline="\n")
    print(text, end="")
    return EXIT_PASS if status else EXIT_FAIL


if __name__ == "__main__":
    raise SystemExit(main())

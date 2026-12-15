"""D3 无密钥交付包：只打包 Git 跟踪文件，扫描凭据特征并生成清单。

不读取未跟踪文件，不打包 outputs/、data/、密钥、虚拟环境与依赖目录。
输出：<output>/temisguard-v27-<commit>.zip、manifest.json、secret-scan.json。
退出码：0 无凭据命中且包可读；1 有命中或包校验失败。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXIT_OK = 0
EXIT_FAIL = 1
FIXED_TIME = (1980, 1, 1, 0, 0, 0)
SKIP_NAMES = re.compile(
    r"(^|/)(\.env(\..*)?|.*\.(pem|key|pfx|p12)|id_rsa|id_ed25519)$", re.IGNORECASE)
PLACEHOLDERS = (b"not-a-real", b"placeholder", b"example", b"redacted",
                b"your_api_key_here", b"offline-test")
SECRET_PATTERNS = (
    ("private_key_pem", re.compile(
        rb"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("openai_key", re.compile(rb"\bsk-[A-Za-z0-9_-]{20,}")),
    ("github_token", re.compile(rb"\bgh[pousr]_[A-Za-z0-9]{20,}")),
    ("github_pat", re.compile(rb"\bgithub_pat_[A-Za-z0-9_]{20,}")),
    ("aws_access_key", re.compile(rb"\bAKIA[0-9A-Z]{16}\b")),
    ("bearer_token", re.compile(rb"\bBearer [A-Za-z0-9._~+/-]{24,}={0,2}")),
)


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True, check=True, text=True, encoding="utf-8",
    ).stdout.strip()


def _tracked_all(root: Path) -> list[str]:
    raw = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z"],
        capture_output=True, check=True,
    ).stdout
    return [item.decode("utf-8") for item in raw.split(b"\0") if item]


def _tracked(root: Path) -> list[str]:
    names = _tracked_all(root)
    return sorted(name for name in names if not SKIP_NAMES.search(name))


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="build_delivery_package")
    parser.add_argument("--output", type=Path, required=True,
                        help="证据目录（必须不存在或为空）")
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    root: Path = args.root.resolve()
    destination: Path = args.output.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    if any(destination.iterdir()):
        print(f"证据目录非空：{destination}", file=sys.stderr)
        return EXIT_FAIL

    commit = _git(root, "rev-parse", "--short=12", "HEAD")
    all_names = _tracked_all(root)
    names = sorted(name for name in all_names if not SKIP_NAMES.search(name))
    files = []
    hits = []
    placeholders = []
    archive = destination / f"temisguard-v27-{commit}.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED,
                         compresslevel=9) as bundle:
        for name in names:
            path = root / name
            if not path.is_file():
                raise SystemExit(f"跟踪文件缺失：{name}")
            data = path.read_bytes()
            info = zipfile.ZipInfo(name, date_time=FIXED_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            bundle.writestr(info, data)
            files.append({"path": name, "bytes": len(data), "sha256": _sha256(data)})
            for label, pattern in SECRET_PATTERNS:
                for match in pattern.finditer(data):
                    value = match.group(0).lower()
                    record = {"path": name, "pattern": label}
                    if any(marker in value for marker in PLACEHOLDERS):
                        placeholders.append(record)
                    else:
                        hits.append(record)

    with zipfile.ZipFile(archive) as bundle:
        bad = bundle.testzip()
        entries = len(bundle.namelist())
    readable = bad is None and entries == len(files)
    report = {
        "schema_version": "temisguard-delivery-v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_commit": commit,
        "archive": archive.name,
        "archive_bytes": archive.stat().st_size,
        "archive_sha256": _sha256(archive.read_bytes()),
        "file_count": len(files),
        "total_bytes": sum(item["bytes"] for item in files),
        "skipped_sensitive_names": sorted(set(all_names) - set(names)),
        "placeholder_hits": placeholders,
        "secret_hits": hits,
        "zip_readable": readable,
        "status": "PASS" if readable and not hits else "FAIL",
    }
    (destination / "manifest.json").write_text(
        json.dumps({**report, "files": files}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8", newline="\n")
    (destination / "secret-scan.json").write_text(
        json.dumps({k: report[k] for k in (
            "status", "secret_hits", "placeholder_hits", "skipped_sensitive_names",
            "source_commit")},
            ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8", newline="\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return EXIT_OK if report["status"] == "PASS" else EXIT_FAIL


if __name__ == "__main__":
    raise SystemExit(main())

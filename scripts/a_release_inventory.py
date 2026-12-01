"""Record measured Python metadata and locked UI dependencies for deployment handoff."""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import re
import sys
from pathlib import Path


def normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def license_fields(metadata) -> tuple[list[str], str | None]:
    for key in ("License-Expression", "License"):
        value = (metadata.get(key) or "").strip()
        if value.lower() not in ("", "unknown", "n/a") and "\n" not in value and len(value) <= 160:
            return [value], key
    classifiers = [value.rsplit(" :: ", 1)[-1] for value in metadata.get_all("Classifier", [])
                   if value.startswith("License :: ") and value.count(" :: ") > 1]
    return (sorted(set(classifiers)), "Classifier") if classifiers else ([], None)


def python_inventory(paths: list[Path] | None) -> dict:
    distributions = (importlib.metadata.distributions() if paths is None
                     else importlib.metadata.distributions(path=[str(path) for path in paths]))
    observed = {}
    shadowed = {}
    for dist in distributions:
        fields = dist.metadata
        name, version = fields.get("Name"), fields.get("Version")
        if not name or not version:
            raise ValueError("Python installation has distribution metadata without name/version")
        normalized = normalize(name)
        if normalized in observed:
            if observed[normalized]["version"] != version:
                shadowed.setdefault(normalized, set()).add(version)
            continue
        licenses, source = license_fields(fields)
        observed[normalized] = {
            "name": name, "version": version, "licenses": licenses,
            "license_source": source, "license_files": sorted(set(fields.get_all("License-File", []))),
        }
    if not observed:
        raise ValueError("no installed Python distribution metadata found")
    return {"components": [observed[key] for key in sorted(observed)],
            "missing_license": sorted(key for key, value in observed.items() if not value["licenses"]),
            "shadowed_versions": {key: sorted(values) for key, values in sorted(shadowed.items())}}


def npm_inventory(lock: Path) -> dict:
    raw = lock.read_bytes()
    value = json.loads(raw)
    if value.get("lockfileVersion") not in (2, 3) or not isinstance(value.get("packages"), dict):
        raise ValueError("unsupported npm lockfile; explicit packages table required")
    rows = []
    for location, entry in sorted(value["packages"].items()):
        if not location:
            continue
        if not isinstance(entry, dict) or not isinstance(entry.get("version"), str):
            raise ValueError("lock entry has no pinned version: " + location)
        license_name = entry.get("license")
        rows.append({
            "location": location, "name": entry.get("name") or location.rsplit("node_modules/", 1)[-1],
            "version": entry["version"], "licenses": [license_name] if isinstance(license_name, str) else [],
            "dev_only": entry.get("dev") is True, "optional": entry.get("optional") is True,
        })
    return {"lock_sha256": hashlib.sha256(raw).hexdigest(), "components": rows,
            "missing_license": [row["location"] for row in rows if not row["licenses"]]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    python = parser.add_mutually_exclusive_group(required=True)
    python.add_argument("--active-python", metavar="ROLE")
    python.add_argument("--python-site", nargs=2, metavar=("ROLE", "DIRECTORY"), action="append")
    parser.add_argument("--npm-lock", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        environments = {}
        if args.active_python:
            environments[args.active_python] = python_inventory(None)
        else:
            grouped = {}
            for role, raw in args.python_site:
                path = Path(raw).resolve(strict=True)
                if not path.is_dir():
                    raise ValueError("Python site path is not a directory")
                grouped.setdefault(role, []).append(path)
            environments = {role: python_inventory(paths) for role, paths in sorted(grouped.items())}
        report = {"format": "temisguard-dependency-inventory-v1",
                  "scope": {"python": "installed package metadata; excludes native OS and OCI base packages",
                            "npm": "resolved lockfile nodes including build-time and optional dependencies"},
                  "python": environments, "ui": npm_inventory(args.npm_lock) if args.npm_lock else None}
        payload = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as stream:
            stream.write(payload)
    except (OSError, ValueError) as exc:
        print(f"dependency inventory failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"python_components": {role: len(value["components"]) for role, value in environments.items()},
                      "missing_python_licenses": {role: len(value["missing_license"])
                                                  for role, value in environments.items()},
                      "npm_components": len(report["ui"]["components"]) if report["ui"] else None,
                      "missing_npm_licenses": len(report["ui"]["missing_license"]) if report["ui"] else None},
                     sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

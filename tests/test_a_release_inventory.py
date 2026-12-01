import json

import pytest

from scripts.a_release_inventory import main, npm_inventory, python_inventory


def package(directory, name, version, fields=""):
    location = directory / f"{name}-{version}.dist-info"
    location.mkdir(parents=True)
    (location / "METADATA").write_text(
        f"Metadata-Version: 2.4\nName: {name}\nVersion: {version}\n{fields}", encoding="utf-8")


def test_inventory_reports_actual_versions_metadata_and_unknowns(tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    package(first, "Demo_Core", "2.3.1", "License-Expression: Apache-2.0\nLicense-File: LICENSE\n")
    package(first, "demo-other", "1.0.0", "License: UNKNOWN\n")
    package(second, "demo-core", "1.0.0", "License: MIT\n")
    result = python_inventory([first, second])
    assert result["components"] == [
        {"name": "Demo_Core", "version": "2.3.1", "licenses": ["Apache-2.0"],
         "license_source": "License-Expression", "license_files": ["LICENSE"]},
        {"name": "demo-other", "version": "1.0.0", "licenses": [],
         "license_source": None, "license_files": []},
    ]
    assert result["missing_license"] == ["demo-other"]
    assert result["shadowed_versions"] == {"demo-core": ["1.0.0"]}


def test_npm_lock_preserves_nested_versions_and_no_overwrite(tmp_path):
    site, lock, output = tmp_path / "site", tmp_path / "package-lock.json", tmp_path / "export.json"
    package(site, "PyDemo", "3.1.4", "License: MIT\n")
    lock.write_text(json.dumps({"lockfileVersion": 3, "packages": {
        "": {"version": "1.0.0"},
        "node_modules/@test/dep": {"version": "1.2.3", "license": "MIT"},
        "node_modules/@test/dep/node_modules/@test/lib": {"version": "0.0.2", "dev": True},
    }}), encoding="utf-8")
    args = ["--python-site", "central", str(site), "--npm-lock", str(lock), "--output", str(output)]
    assert main(args) == 0
    content = output.read_bytes()
    report = json.loads(content)
    assert report["python"]["central"]["components"][0]["version"] == "3.1.4"
    assert [row["name"] for row in report["ui"]["components"]] == ["@test/dep", "@test/lib"]
    assert report["ui"]["missing_license"] == ["node_modules/@test/dep/node_modules/@test/lib"]
    assert main(args) == 1
    assert output.read_bytes() == content


def test_rejects_incomplete_npm_lock(tmp_path):
    lock = tmp_path / "package-lock.json"
    lock.write_text(json.dumps({"lockfileVersion": 3, "packages": {"node_modules/no-version": {}}}))
    with pytest.raises(ValueError, match="no pinned version"):
        npm_inventory(lock)

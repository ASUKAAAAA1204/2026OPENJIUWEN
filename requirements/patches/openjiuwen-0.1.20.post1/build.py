"""Build TemisGuard's explicitly versioned openJiuwen backport from the official source."""
import argparse
import hashlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
from urllib.request import urlopen


SOURCE_URL = (
    "https://files.pythonhosted.org/packages/58/18/"
    "e193c33f27def8b42311cc0a0f2898823b5f6d8c27da50f49eff5bc60c8b/openjiuwen-0.1.20.post1.tar.gz"
)
SOURCE_SHA256 = "ba98af23a858fc3d17e27e4420f0e158e65a5eed121810d312739a608e957ad4"
WHEEL_NAME = "openjiuwen-0.1.20.post1+temis.1-py3-none-any.whl"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, help="previously downloaded official source archive")
    parser.add_argument("--out", type=Path, required=True, help="destination for the built wheel")
    args = parser.parse_args()
    if args.source:
        compressed = args.source.read_bytes()
    else:
        with urlopen(SOURCE_URL, timeout=60) as response:
            compressed = response.read()
    if hashlib.sha256(compressed).hexdigest() != SOURCE_SHA256:
        parser.error("official source archive SHA-256 mismatch")

    destination = args.out.resolve()
    patch = Path(__file__).resolve().with_name("sdk.patch")
    with tempfile.TemporaryDirectory(prefix="temis-jiuwen-") as directory:
        area = Path(directory)
        with tarfile.open(fileobj=io.BytesIO(compressed), mode="r:gz") as archive:
            archive.extractall(area, filter="data")
        source = area / "openjiuwen-0.1.20.post1"
        env = {**os.environ, "GIT_CEILING_DIRECTORIES": str(area), "SOURCE_DATE_EPOCH": "315532800"}
        subprocess.run(["git", "apply", "--check", str(patch)], cwd=source, env=env, check=True)
        subprocess.run(["git", "apply", str(patch)], cwd=source, env=env, check=True)
        subprocess.run([sys.executable, "-m", "pip", "--disable-pip-version-check", "--no-cache-dir",
                        "wheel", "--no-index", "--no-deps", "--no-build-isolation",
                        "--wheel-dir", str(destination), "."], cwd=source, env=env, check=True)
    wheel = destination / WHEEL_NAME
    print(f"{hashlib.sha256(wheel.read_bytes()).hexdigest()}  {wheel.name}")


if __name__ == "__main__":
    main()

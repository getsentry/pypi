from __future__ import annotations

import argparse
import email
import functools
import hashlib
import itertools
import json
import os.path
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
import zipfile
from collections.abc import Sequence
from typing import NotRequired
from typing import TypedDict


class PackageInfo(TypedDict):
    filename: str
    hash: str
    core_metadata: str
    upload_timestamp: int
    uploaded_by: str
    requires_dist: NotRequired[list[str]]
    requires_python: NotRequired[str]


@functools.lru_cache(maxsize=1)
def _commit_info() -> tuple[str, int]:
    cmd = ("git", "show", "--no-patch", "--format=%h %ct")
    h, t = subprocess.check_output(cmd).decode().split()
    return h, int(t)


def _get_metadata_bytes(filename: str) -> bytes:
    with zipfile.ZipFile(filename) as zipf:
        (metadata,) = (
            name
            for name in zipf.namelist()
            if name.endswith(".dist-info/METADATA") and name.count("/") == 1
        )
        with zipf.open(metadata) as f:
            return f.read()


def _make_info(filename: str) -> PackageInfo:
    h, t = _commit_info()

    with open(filename, "rb") as f:
        sha256 = hashlib.sha256(f.read()).hexdigest()

    metadata_bytes = _get_metadata_bytes(filename)
    metadata_sha256 = hashlib.sha256(metadata_bytes).hexdigest()
    info = email.message_from_bytes(metadata_bytes)

    # this is intended to be exactly the structure dumb-pypi generates
    ret: PackageInfo = {
        "filename": os.path.basename(filename),
        "hash": f"sha256={sha256}",
        "core_metadata": f"sha256={metadata_sha256}",
        "upload_timestamp": t,
        "uploaded_by": f"git@{h}",
    }
    requires_dist = info.get_all("requires-dist")
    if requires_dist:
        ret["requires_dist"] = requires_dist
    requires_python = info.get("requires-python")
    if requires_python:
        ret["requires_python"] = requires_python
    return ret


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dist", default="dist")
    parser.add_argument("--pypi-url", required=True)
    parser.add_argument("--dest", required=True)
    args = parser.parse_args(argv)

    url = urllib.parse.urljoin(args.pypi_url, "packages.json")
    packages = [json.loads(line) for line in urllib.request.urlopen(url)]
    on_pypi = {package["filename"] for package in packages}

    shutil.rmtree(args.dest, ignore_errors=True)
    os.makedirs(args.dest, exist_ok=True)

    wheels_dir = os.path.join(args.dest, "wheels")
    os.makedirs(wheels_dir)

    new_packages = []
    # we may build purepy on different platforms / architectures
    # let the first one win
    seen = set()

    # walk is unordered, so we'll sort to ensure repeatability
    for filename in sorted(
        os.path.join(root, filename)
        for root, _, filenames in os.walk(args.dist)
        for filename in filenames
    ):
        basename = os.path.basename(filename)
        if basename in on_pypi:
            raise AssertionError(f"{basename}: already on pypi?")
        elif basename in seen:
            continue

        seen.add(basename)
        new_packages.append(_make_info(filename))
        shutil.copy(filename, wheels_dir)

        with open(f"{wheels_dir}/{basename}.metadata", "wb") as f:
            f.write(_get_metadata_bytes(filename))

    with tempfile.TemporaryDirectory() as tmpdir:
        prev_json = os.path.join(tmpdir, "previous.json")
        with open(prev_json, "w") as f:
            for package in packages:
                f.write(f"{json.dumps(package)}\n")

        packages_json = os.path.join(tmpdir, "packages.json")
        with open(packages_json, "w") as f:
            for package in itertools.chain(packages, new_packages):
                f.write(f"{json.dumps(package)}\n")

        subprocess.check_call(
            (
                sys.executable,
                "-mdumb_pypi.main",
                f"--previous-package-list-json={prev_json}",
                f"--package-list-json={packages_json}",
                f"--output-dir={args.dest}",
                f"--packages-url={urllib.parse.urljoin(args.pypi_url, 'wheels')}",
                "--title=sentry pypi",
                "--logo=https://avatars.githubusercontent.com/u/1396951?s=24",
                "--logo-width=36",
            )
        )

    # for now we don't utilize the json api
    shutil.rmtree(os.path.join(args.dest, "pypi"), ignore_errors=True)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

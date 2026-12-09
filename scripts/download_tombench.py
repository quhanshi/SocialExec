"""Download zhchen18/ToMBench zip archive if git clone failed."""

from __future__ import annotations

import shutil
import zipfile
from pathlib import Path

import httpx

from socialrsi.env import configure_workspace_env


def main() -> None:
    root = configure_workspace_env()
    target = root / "external" / "ToMBench"
    if (target / "data").exists():
        print(f"ToMBench already present at {target}")
        return

    tmp_zip = root / ".cache" / "tmp" / "tombench.zip"
    urls = [
        "https://github.com/zhchen18/ToMBench/archive/refs/heads/main.zip",
        "https://github.com/zhchen18/ToMBench/archive/refs/heads/master.zip",
    ]

    with httpx.Client(follow_redirects=True, timeout=120.0) as client:
        for url in urls:
            resp = client.get(url)
            if resp.status_code == 200 and resp.content[:2] == b"PK":
                tmp_zip.write_bytes(resp.content)
                print(f"Downloaded {len(resp.content)} bytes from {url}")
                break
        else:
            raise RuntimeError("Failed to download ToMBench archive from main or master branch")

    extract_dir = root / ".cache" / "tmp" / "tombench_extract"
    if extract_dir.exists():
        shutil.rmtree(extract_dir)
    with zipfile.ZipFile(tmp_zip, "r") as zf:
        zf.extractall(extract_dir)

    subdirs = [p for p in extract_dir.iterdir() if p.is_dir()]
    if len(subdirs) != 1:
        raise RuntimeError(f"Unexpected archive layout: {subdirs}")
    target.mkdir(parents=True, exist_ok=True)
    for source in subdirs[0].iterdir():
        destination = target / source.name
        if not destination.exists():
            shutil.move(str(source), str(destination))
    print(f"Extracted ToMBench to {target}")


if __name__ == "__main__":
    main()

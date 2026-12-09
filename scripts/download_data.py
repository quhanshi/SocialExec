"""Download HuggingFace datasets and record external repo / dataset manifest."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from datasets import get_dataset_config_names, load_dataset
from huggingface_hub import HfApi

from socialrsi.env import configure_workspace_env


def _git_info(repo_dir: Path) -> dict[str, Any]:
    if not (repo_dir / ".git").exists():
        return {"exists": False}
    def _run(args: list[str]) -> str:
        res = subprocess.run(
            ["git", *args],
            cwd=repo_dir,
            capture_output=True,
            text=True,
            check=False,
        )
        return res.stdout.strip()

    return {
        "exists": True,
        "remote_origin": _run(["config", "--get", "remote.origin.url"]),
        "commit": _run(["rev-parse", "HEAD"]),
        "commit_date": _run(["show", "-s", "--format=%ci", "HEAD"]),
        "branch": _run(["rev-parse", "--abbrev-ref", "HEAD"]),
    }


def _count_jsonl(path: Path) -> int:
    with path.open("r", encoding="utf-8") as f:
        return sum(1 for line in f if line.strip())


def main() -> None:
    root = configure_workspace_env()
    simpletom_dir = root / "data" / "simpletom"
    simpletom_dir.mkdir(parents=True, exist_ok=True)

    api = HfApi()
    ds_info = api.dataset_info("allenai/SimpleToM")
    configs = get_dataset_config_names("allenai/SimpleToM")

    simpletom_manifest: dict[str, Any] = {
        "dataset_id": "allenai/SimpleToM",
        "sha": ds_info.sha,
        "last_modified": str(ds_info.last_modified),
        "configs": {},
    }

    for cfg in configs:
        ds_dict = load_dataset("allenai/SimpleToM", cfg)
        cfg_entry: dict[str, Any] = {"splits": {}}
        for split_name, ds in ds_dict.items():
            out_path = simpletom_dir / f"{cfg}__{split_name}.jsonl"
            ds.to_json(str(out_path), orient="records", lines=True, force_ascii=False)
            cfg_entry["splits"][split_name] = {
                "num_rows": len(ds),
                "columns": list(ds.column_names),
                "file": str(out_path.relative_to(root)).replace("\\", "/"),
            }
        simpletom_manifest["configs"][cfg] = cfg_entry

    external_repos = {}
    for repo_name in ("SimpleToM", "Avalon-ToM-Bench", "ToMBench"):
        repo_path = root / "external" / repo_name
        info = _git_info(repo_path)
        data_files: dict[str, Any] = {}
        data_dir = repo_path / "data"
        if data_dir.exists():
            for p in sorted(data_dir.rglob("*")):
                if p.is_file():
                    rel = str(p.relative_to(root)).replace("\\", "/")
                    entry: dict[str, Any] = {"size_bytes": p.stat().st_size}
                    if p.suffix.lower() == ".jsonl":
                        entry["num_rows"] = _count_jsonl(p)
                    elif p.suffix.lower() == ".json":
                        try:
                            obj = json.loads(p.read_text(encoding="utf-8"))
                            if isinstance(obj, list):
                                entry["num_items"] = len(obj)
                            elif isinstance(obj, dict):
                                entry["keys"] = list(obj.keys())[:20]
                        except Exception as exc:
                            entry["parse_error"] = repr(exc)
                    data_files[rel] = entry
        info["data_files"] = data_files
        external_repos[repo_name] = info

    manifest = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "huggingface": {"allenai/SimpleToM": simpletom_manifest},
        "external_repos": external_repos,
    }

    manifest_path = root / "data" / "MANIFEST.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Wrote manifest to {manifest_path}")
    print(json.dumps(simpletom_manifest, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

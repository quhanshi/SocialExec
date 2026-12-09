"""Download official benchmark papers and OpenReview metadata into references/."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx

from socialrsi.env import configure_workspace_env


def _download_pdf(client: httpx.Client, url: str, dest: Path) -> dict[str, Any]:
    try:
        resp = client.get(url)
        is_pdf = resp.content[:5] == b"%PDF-"
        result: dict[str, Any] = {
            "url": url,
            "final_url": str(resp.url),
            "status_code": resp.status_code,
            "content_type": resp.headers.get("content-type", ""),
            "bytes": len(resp.content),
            "is_pdf": is_pdf,
        }
        if resp.status_code == 200 and is_pdf:
            dest.write_bytes(resp.content)
            result["saved_to"] = dest.name
        return result
    except Exception as exc:
        return {"url": url, "error": repr(exc), "is_pdf": False}


def _download_json(client: httpx.Client, url: str, dest: Path) -> dict[str, Any]:
    try:
        resp = client.get(url)
        result: dict[str, Any] = {
            "url": url,
            "final_url": str(resp.url),
            "status_code": resp.status_code,
            "content_type": resp.headers.get("content-type", ""),
            "bytes": len(resp.content),
        }
        if resp.status_code == 200:
            data = resp.json()
            dest.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            result["saved_to"] = dest.name
            if isinstance(data, dict) and "notes" in data:
                result["num_notes"] = len(data["notes"])
        return result
    except Exception as exc:
        return {"url": url, "error": repr(exc)}


def main() -> None:
    root = configure_workspace_env()
    refs_dir = root / "references"
    refs_dir.mkdir(parents=True, exist_ok=True)

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) SocialRSI-Research/0.1"
    }
    status: dict[str, Any] = {}

    with httpx.Client(follow_redirects=True, timeout=90.0, headers=headers) as client:
        status["SimpleToM_2410.13648"] = _download_pdf(
            client,
            "https://arxiv.org/pdf/2410.13648",
            refs_dir / "SimpleToM_2410.13648.pdf",
        )

        # Try 2610.31060 first, fallback to 2610.31048 if needed
        explicit_res = _download_pdf(
            client,
            "https://arxiv.org/pdf/2610.31060",
            refs_dir / "ExplicitToApplied_2610.31060.pdf",
        )
        if not explicit_res.get("is_pdf"):
            fallback_res = _download_pdf(
                client,
                "https://arxiv.org/pdf/2610.31048",
                refs_dir / "ExplicitToApplied_2610.31048.pdf",
            )
            status["ExplicitToApplied"] = {"primary_2610_31060": explicit_res, "fallback_2610_31048": fallback_res}
        else:
            status["ExplicitToApplied"] = {"primary_2610_31060": explicit_res}

        status["AvalonToMBench_2608.09638"] = _download_pdf(
            client,
            "https://arxiv.org/pdf/2608.09638",
            refs_dir / "AvalonToMBench_2608.09638.pdf",
        )

        status["ToMA_pdf"] = _download_pdf(
            client,
            "https://openreview.net/pdf?id=vOKy29Yi8S",
            refs_dir / "ToMA_vOKy29Yi8S.pdf",
        )

        notes_res = _download_json(
            client,
            "https://api2.openreview.net/notes?forum=vOKy29Yi8S",
            refs_dir / "ToMA_openreview_notes.json",
        )
        if notes_res.get("status_code") != 200 or notes_res.get("num_notes", 0) == 0:
            notes_v1 = _download_json(
                client,
                "https://api.openreview.net/notes?forum=vOKy29Yi8S",
                refs_dir / "ToMA_openreview_notes_v1.json",
            )
            status["ToMA_openreview_notes"] = {"api2": notes_res, "api1": notes_v1}
        else:
            status["ToMA_openreview_notes"] = {"api2": notes_res}

        status["ToMBench_acl"] = _download_pdf(
            client,
            "https://aclanthology.org/2024.acl-long.847.pdf",
            refs_dir / "ToMBench_2024.acl-long.847.pdf",
        )

    out_status = refs_dir / "download_status.json"
    out_status.write_text(json.dumps(status, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(status, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

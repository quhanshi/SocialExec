"""Primary-source audit over downloaded benchmark repos, datasets, and papers."""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from pypdf import PdfReader

from socialrsi.env import configure_workspace_env


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    with path.open("r", encoding="utf-8") as f:
        return [json.loads(ln) for ln in f if ln.strip()]


def _extract_pdf_text(pdf_path: Path, max_pages: int | None = None) -> list[str]:
    if not pdf_path.exists():
        return []
    reader = PdfReader(str(pdf_path))
    pages = reader.pages[:max_pages] if max_pages else reader.pages
    return [page.extract_text() or "" for page in pages]


def _extract_urls(text: str) -> list[str]:
    urls = re.findall(r"https?://[^\s\)\]>\"']+", text)
    cleaned = [u.rstrip(".,;:") for u in urls]
    return sorted(set(cleaned))


def audit_simpletom(root: Path) -> tuple[dict[str, Any], list[str]]:
    sdir = root / "data" / "simpletom"
    snippets: list[str] = ["=== SIMPLETOM PAPER EXTRACTS ==="]
    configs: dict[str, Any] = {}
    story_sets: dict[str, set[str]] = {}
    id_suffixes: dict[str, Counter[str]] = {}

    for p in sorted(sdir.glob("*.jsonl")):
        rows = _read_jsonl(p)
        cfg_name = p.stem
        cols = list(rows[0].keys()) if rows else []
        ans_dist = Counter(r.get("answerKey") for r in rows) if rows and "answerKey" in rows[0] else {}
        stories = {r.get("story", "") for r in rows if "story" in r}
        # Also inspect story_id or id prefix
        prefixes = {r["id"].rsplit("-", 1)[0] for r in rows if "id" in r and "-" in str(r["id"])}
        suffixes = Counter(r["id"].rsplit("-", 1)[1] for r in rows if "id" in r and "-" in str(r["id"]))
        story_sets[cfg_name] = stories
        id_suffixes[cfg_name] = suffixes
        configs[cfg_name] = {
            "num_rows": len(rows),
            "columns": cols,
            "answerKey_dist": dict(ans_dist),
            "unique_stories": len(stories),
            "unique_id_prefixes": len(prefixes),
            "id_suffixes": dict(suffixes),
            "sample_row": rows[0] if rows else None,
        }

    # Check 1-to-1 story pairing across the 3 QA configs
    qa_keys = [k for k in configs if "qa" in k]
    pairing_ok = False
    common_stories = 0
    if len(qa_keys) == 3:
        common = set.intersection(*(story_sets[k] for k in qa_keys))
        common_stories = len(common)
        pairing_ok = all(len(story_sets[k]) == common_stories == configs[k]["num_rows"] for k in qa_keys)

    # Check id prefix alignment too
    prefix_sets = {}
    for k in qa_keys:
        rows = _read_jsonl(sdir / f"{k}.jsonl")
        prefix_sets[k] = {r["id"].rsplit("-", 1)[0] for r in rows}
    common_prefixes = len(set.intersection(*prefix_sets.values())) if prefix_sets else 0

    for pdf_name in ("SimpleToM_2410.13648.pdf", "ExplicitToApplied_2610.31060.pdf", "ExplicitToApplied_2610.31048.pdf"):
        pdf_path = root / "references" / pdf_name
        if pdf_path.exists():
            pages = _extract_pdf_text(pdf_path)
            snippets.append(f"\n--- {pdf_name} (pages={len(pages)}) ---")
            for idx, txt in enumerate(pages, 1):
                if any(kw in txt.lower() for kw in ("table", "prompt", "reminder", "oracle", "gpt-4o", "o1-preview", "explicit", "behavior", "judgment", "intervention", "llama", "qwen")):
                    snippets.append(f"[Page {idx}]\n{txt[:3500]}")

    return {
        "configs": configs,
        "qa_configs_count": len(qa_keys),
        "common_unique_stories": common_stories,
        "common_id_prefixes": common_prefixes,
        "strict_1to1_story_pairing": pairing_ok,
    }, snippets


def audit_avalon(root: Path) -> tuple[dict[str, Any], list[str]]:
    ddir = root / "external" / "Avalon-ToM-Bench" / "data"
    tom_items = json.loads((ddir / "avalon_tom.json").read_text(encoding="utf-8"))
    rules_items = json.loads((ddir / "rules_exam.json").read_text(encoding="utf-8"))

    split_stats: dict[str, Any] = {}
    split_histories: dict[str, set[str]] = defaultdict(set)
    split_facts: dict[str, set[str]] = defaultdict(set)
    for it in tom_items:
        sp = it["split"]
        st = split_stats.setdefault(
            sp,
            {
                "n": 0,
                "true": 0,
                "false": 0,
                "clusters": set(),
                "tom_levels": Counter(),
                "controls": 0,
            },
        )
        st["n"] += 1
        ans = it["answer"][0]
        if ans == "True":
            st["true"] += 1
        elif ans == "False":
            st["false"] += 1
        cluster = "-".join(it["id"].split("-")[:2])
        st["clusters"].add(cluster)
        lvl = (it.get("metadata") or {}).get("tom_level") or "unknown"
        st["tom_levels"][lvl] += 1
        if (it.get("metadata") or {}).get("is_deduction_control"):
            st["controls"] += 1
        if it.get("history"):
            split_histories[sp].add(it["history"].strip())
        if it.get("fact"):
            split_facts[sp].add(it["fact"].strip())

    for sp, st in split_stats.items():
        st["num_clusters"] = len(st["clusters"])
        st["clusters"] = sorted(st["clusters"])[:10]
        st["tom_levels"] = dict(st["tom_levels"])

    # Check if there is any cross-split fact/history overlap (would indicate pairing)
    cross_split_fact_overlap = {}
    cross_split_hist_overlap = {}
    splits = sorted(split_stats.keys())
    for i in range(len(splits)):
        for j in range(i + 1, len(splits)):
            a, b = splits[i], splits[j]
            cross_split_fact_overlap[f"{a}__vs__{b}"] = len(split_facts[a] & split_facts[b])
            cross_split_hist_overlap[f"{a}__vs__{b}"] = len(split_histories[a] & split_histories[b])

    rules_ans = Counter(it["answer"][0] for it in rules_items)

    snippets = ["=== AVALON-TOM-BENCH PAPER EXTRACTS ==="]
    pdf_path = root / "references" / "AvalonToMBench_2608.09638.pdf"
    if pdf_path.exists():
        pages = _extract_pdf_text(pdf_path)
        snippets.append(f"\n--- AvalonToMBench_2608.09638.pdf (pages={len(pages)}) ---")
        for idx, txt in enumerate(pages, 1):
            if any(kw in txt.lower() for kw in ("table", "taxonomy", "epistemic", "motivational", "rules", "gemini", "gpt-5", "qwen")):
                snippets.append(f"[Page {idx}]\n{txt[:3000]}")

    return {
        "tom_total": len(tom_items),
        "rules_total": len(rules_items),
        "rules_answer_dist": dict(rules_ans),
        "splits": split_stats,
        "cross_split_fact_overlap": cross_split_fact_overlap,
        "cross_split_history_overlap": cross_split_hist_overlap,
    }, snippets


def audit_toma(root: Path) -> tuple[dict[str, Any], list[str]]:
    pdf_path = root / "references" / "ToMA_vOKy29Yi8S.pdf"
    pages = _extract_pdf_text(pdf_path)
    full_text = "\n".join(pages)
    urls = _extract_urls(full_text)

    notes_urls: list[str] = []
    notes_summary: list[dict[str, Any]] = []
    for nname in ("ToMA_openreview_notes.json", "ToMA_openreview_notes_v1.json"):
        npath = root / "references" / nname
        if npath.exists():
            data = json.loads(npath.read_text(encoding="utf-8"))
            for note in data.get("notes", []):
                content_str = json.dumps(note.get("content", {}), ensure_ascii=False)
                notes_urls.extend(_extract_urls(content_str))
                notes_summary.append(
                    {
                        "id": note.get("id"),
                        "replyto": note.get("replyto"),
                        "keys": list((note.get("content") or {}).keys()),
                        "snippet": content_str[:400],
                    }
                )

    all_urls = sorted(set(urls + notes_urls))
    code_or_data_urls = [
        u for u in all_urls
        if any(dom in u.lower() for dom in ("github", "huggingface", "4open", "osf.io", "drive.google", "dropbox", "gitlab", "zenodo"))
    ]

    snippets = [f"=== ToMA PAPER EXTRACTS (pages={len(pages)}) ==="]
    for idx, txt in enumerate(pages, 1):
        snippets.append(f"[Page {idx}]\n{txt[:3500]}")

    return {
        "pdf_pages": len(pages),
        "all_urls_found": all_urls,
        "code_or_data_urls": code_or_data_urls,
        "openreview_notes_count": len(notes_summary),
        "openreview_notes_summary": notes_summary[:10],
    }, snippets


def audit_tombench(root: Path) -> tuple[dict[str, Any], list[str]]:
    tb_dir = root / "external" / "ToMBench"
    data_dir = tb_dir / "data"
    files_info: dict[str, Any] = {}
    all_files = sorted([p for p in tb_dir.rglob("*") if p.is_file()]) if tb_dir.exists() else []
    data_files = sorted([p for p in data_dir.rglob("*") if p.is_file()]) if data_dir.exists() else []

    for p in data_files:
        rel = str(p.relative_to(tb_dir)).replace("\\", "/")
        info: dict[str, Any] = {"size_bytes": p.stat().st_size}
        if p.suffix.lower() == ".jsonl":
            rows = _read_jsonl(p)
            info["num_rows"] = len(rows)
            info["columns"] = list(rows[0].keys()) if rows else []
            if rows:
                info["sample_row"] = rows[0]
                for field in ("能力", "ABILITY", "ability", "task", "Task", "language", "lang"):
                    if field in rows[0]:
                        info[f"dist_{field}"] = dict(Counter(r.get(field) for r in rows))
        files_info[rel] = info

    snippets = ["=== ToMBench REPO & PAPER EXTRACTS ==="]
    pdf_path = root / "references" / "ToMBench_2024.acl-long.847.pdf"
    if pdf_path.exists():
        pages = _extract_pdf_text(pdf_path, max_pages=12)
        for idx, txt in enumerate(pages, 1):
            if any(kw in txt.lower() for kw in ("table", "prompt", "accuracy", "atoms", "task", "english", "chinese", "2,860", "2860")):
                snippets.append(f"[Page {idx}]\n{txt[:3000]}")

    return {
        "repo_files": [str(p.relative_to(tb_dir)).replace("\\", "/") for p in all_files],
        "data_files": files_info,
    }, snippets


def main() -> None:
    root = configure_workspace_env()
    out_dir = root / "results" / "probes"
    out_dir.mkdir(parents=True, exist_ok=True)

    st_audit, st_snip = audit_simpletom(root)
    av_audit, av_snip = audit_avalon(root)
    toma_audit, toma_snip = audit_toma(root)
    tb_audit, tb_snip = audit_tombench(root)

    audit = {
        "SimpleToM": st_audit,
        "AvalonToMBench": av_audit,
        "ToMA": toma_audit,
        "ToMBench": tb_audit,
    }
    (out_dir / "benchmark_audit.json").write_text(
        json.dumps(audit, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (out_dir / "extracted_paper_snippets.txt").write_text(
        "\n\n".join(st_snip + av_snip + toma_snip + tb_snip), encoding="utf-8"
    )
    print("Audit JSON and paper snippets written to results/probes/")
    print("SimpleToM pairing:", st_audit["strict_1to1_story_pairing"], "common stories:", st_audit["common_unique_stories"])
    print("Avalon ToM total:", av_audit["tom_total"], "Rules total:", av_audit["rules_total"])
    print("ToMA code/data URLs:", toma_audit["code_or_data_urls"])
    print("ToMBench data files:", list(tb_audit["data_files"].keys()))


if __name__ == "__main__":
    main()

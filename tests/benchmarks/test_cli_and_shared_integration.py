"""CLI, registry, preview, and HiddenBench non-regression tests."""
from __future__ import annotations

import json
from pathlib import Path

from socialrsi.experiments.cli import main


def test_cli_list_info_and_previews(capsys, tmp_path: Path) -> None:
    assert main(["list"]) == 0
    listed = json.loads(capsys.readouterr().out)
    ids = {row["experiment_id"] for row in listed}
    assert {"workspace/hiddenbench", "workspace/ncp_exploretom", "workspace/avalon"}.issubset(ids)

    assert main(["info", "workspace/ncp_exploretom"]) == 0
    info_ncp = json.loads(capsys.readouterr().out)
    assert info_ncp["status"] == "runnable"

    assert main(["info", "workspace/avalon"]) == 0
    info_av = json.loads(capsys.readouterr().out)
    assert info_av["status"] == "runnable"

    ncp_manifest = tmp_path / "ncp_preview.json"
    assert main(["ncp-exploretom", "preview", "--export-manifest", str(ncp_manifest)]) == 0
    ncp_prev = json.loads(capsys.readouterr().out)
    assert ncp_prev["episodes"] == 240
    assert ncp_prev["paired_units"] == 60
    assert ncp_prev["api_calls"] == 0
    assert ncp_manifest.is_file()

    av_manifest = tmp_path / "avalon_preview.json"
    assert main(["avalon", "preview", "--export-manifest", str(av_manifest)]) == 0
    av_prev = json.loads(capsys.readouterr().out)
    assert av_prev["episodes"] == 240
    assert av_prev["paired_units"] == 60
    assert av_prev["api_calls"] == 0
    assert av_manifest.is_file()

    # Non-regression on HiddenBench preview
    assert main(["hiddenbench", "preview"]) == 0
    hb_prev = json.loads(capsys.readouterr().out)
    assert hb_prev["experiment_id"] == "workspace/hiddenbench"
    assert hb_prev["api_calls"] == 0

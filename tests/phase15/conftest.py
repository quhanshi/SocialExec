import pytest

from socialrsi.phase15.sources import ROOT, RUN_DIRS


@pytest.fixture(scope="module")
def historical_sources():
    for run_dir in RUN_DIRS.values():
        if not (ROOT / run_dir / "episodes.jsonl").is_file():
            pytest.skip(f"Requires the local experiment archive at {run_dir}")

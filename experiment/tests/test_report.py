"""scripts/report.py on the committed final-1 results."""

import importlib.util

from runlib import config

spec = importlib.util.spec_from_file_location("report", config.REPO_ROOT / "scripts" / "report.py")
report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(report)


def test_final1_report_numbers():
    runs = report.load(config.RESULTS / "final-1")
    assert len(runs) == 64
    text = report.report("final-1", runs, None)
    assert "| **none** | 12/16 | 5/8 |" in text and "| **cpph** | 15/16 | 7/8 |" in text
    assert "| T05 (<0.5) | ❌0.56 / ❌0.65 | ✅0.25 / ✅0.26 |" in text
    assert "10 failed runs; 10 failed only the speed gate, and 5 of those were within 10%" in text
    assert "profile-rounds --batch final-1" in text


def test_chart_and_out(tmp_path):
    out = tmp_path / "REPORT.md"
    assert report.main(["--batch", "final-1", "--chart", "--out", str(out)]) == 0
    assert (tmp_path / "ratios.png").stat().st_size > 10_000 and "](ratios.png)" in out.read_text()
    assert report.main(["--batch", "final-1", "--chart"]) == 2

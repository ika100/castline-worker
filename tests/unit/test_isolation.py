from __future__ import annotations

from pathlib import Path

from castline_worker.isolation import violations


def test_clean(tmp_path: Path) -> None:
    assert violations({"PATH": "/bin", "AWSOME": "x"}, 10001, tmp_path / "none") == []


def test_every_violation_listed_names_only(tmp_path: Path) -> None:
    sa = tmp_path / "sa"
    sa.mkdir()
    found = violations({"GH_TOKEN": "sekret", "SMTP_HOST": "sekret"}, 0, sa)
    assert len(found) == 4
    text = "\n".join(found)
    assert "GH_TOKEN" in text and "SMTP_HOST" in text
    assert "sekret" not in text
    assert all("\n" not in line for line in found)

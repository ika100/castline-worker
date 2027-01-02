"""AC-002.2 (guard): the outcome is posted byte for byte, with readings and usage-limit fields."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

POINTS = {"used_percent": 83.5, "resets_at": "2026-12-24T15:45:00Z"}
WEEKLY = {"used_percent": 41.0, "resets_at": "2026-12-28T00:00:00Z"}

DOCS: dict[str, bytes] = {
    "readings": (
        b'{ "schema" : 1,\n  "outcome":"ready-to-land",'
        b' "admission_value":"admission-secret-value",\n'
        b'\t"readings": {"five_hour": '
        + json.dumps(POINTS).encode()
        + b', "week":  '
        + json.dumps(WEEKLY).encode()
        + b'},\n "note": "caf\xc3\xa9 \\u00e9"  }\n'
    ),
    "readings-null": (
        b'{"readings":null,"admission_value":"admission-secret-value","outcome":"done","schema":1}'
    ),
    "usage-limit": (
        b'{\n "schema": 1, "outcome": "usage-limit",\n'
        b' "admission_value": "admission-secret-value",\n'
        b' "reset_at": "2026-12-24T15:45:00Z",\n'
        b' "head_commit": "0123456789abcdef0123456789abcdef01234567",\n'
        b' "readings": {"five_hour": '
        + json.dumps(POINTS).encode()
        + b', "week": '
        + json.dumps(WEEKLY).encode()
        + b"}\n}\n"
    ),
    "usage-limit-null-reset": (
        b'{"schema":1,"outcome":"usage-limit","admission_value":"admission-secret-value",'
        b'"reset_at":null,"head_commit":"abc123","readings":null}'
    ),
}

BUILD = """
import sys
open(sys.argv[2], "a").write("started\\n")
sys.stdout.buffer.write(open(sys.argv[1], "rb").read())
sys.stdout.buffer.flush()
"""


@pytest.mark.parametrize("name", list(DOCS))
def test_ac_002_2_body_is_the_document_byte_for_byte(harness: Any, name: str) -> None:  # AC-002.2
    doc = DOCS[name]
    doc_file, started = harness.tmp / "outcome.json", harness.tmp / "started"
    doc_file.write_bytes(doc)
    argv = harness.script("doc_build", BUILD) + [str(doc_file), str(started)]
    fake = harness.control()
    assert harness.run(harness.worker(fake, argv)) == 0
    (request,) = fake.outcomes
    assert request.content == doc
    assert started.read_text().splitlines() == ["started"]  # no second session


@pytest.mark.parametrize("name", ["usage-limit", "usage-limit-null-reset"])
def test_ac_002_2_usage_limit_posts_at_once_and_exits(harness: Any, name: str) -> None:  # AC-002.2
    doc_file, started = harness.tmp / "outcome.json", harness.tmp / "started"
    doc_file.write_bytes(DOCS[name])
    argv = harness.script("doc_build", BUILD) + [str(doc_file), str(started)]
    fake = harness.control()
    fake.outcome_answers = [httpx.Response(200, json={"result": "reported"})]
    code = harness.run(harness.worker(fake, argv))
    assert code == 0  # exits 0 once control answered 200
    assert len(fake.outcomes) == 1
    assert len(fake.claims) == 1  # no claim for another session
    assert started.read_text().splitlines() == ["started"]
    assert 30 not in harness.sleeps  # no delay before (or retry of) the first attempt
    parsed = json.loads(fake.outcomes[0].content)
    assert parsed["outcome"] == "usage-limit"
    assert "reset_at" in parsed and "head_commit" in parsed
    order = [r.url.path for r in fake.requests if not r.url.path.endswith("/checks")]
    assert order[-1] == "/v1/claims/claim-1/outcome"


def test_ac_002_2_readings_keep_both_windows(harness: Any) -> None:  # AC-002.2
    doc_file, started = harness.tmp / "outcome.json", harness.tmp / "started"
    doc_file.write_bytes(DOCS["readings"])
    argv = harness.script("doc_build", BUILD) + [str(doc_file), str(started)]
    fake = harness.control()
    assert harness.run(harness.worker(fake, argv)) == 0
    readings = json.loads(fake.outcomes[0].content)["readings"]
    assert readings == {"five_hour": POINTS, "week": WEEKLY}

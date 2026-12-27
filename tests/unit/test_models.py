from __future__ import annotations

import hashlib
import json
from typing import Any

import pytest
from pydantic import ValidationError

from castline_worker.models import Check, ChecksReport, Claim, ItemToken, check_outcome_rules

SECRET = "adm-secret"


def _doc(**over: Any) -> dict[str, Any]:
    text = "hello\u00e9"
    doc: dict[str, Any] = {
        "schema": 1,
        "claim_id": "c1",
        "item": "o/r#1",
        "repo": "o/r",
        "branch": "unit/1",
        "admission_value": SECRET,
        "lease_expires_at": "2030-01-01T00:00:00+00:00",
        "extra_field": 5,
        "issue": {
            "number": 1,
            "title": "T",
            "body": text,
            "sha256": hashlib.sha256(("T\n" + text).encode()).hexdigest(),
        },
    }
    doc.update(over)
    return doc


def test_claim_keeps_extra_and_hides_secret() -> None:
    c = Claim.model_validate(_doc())
    assert c.model_extra == {"extra_field": 5}
    assert SECRET not in repr(c) + str(c.model_dump())
    assert c.issue_ok()


def test_claim_without_issue_is_ok() -> None:
    assert Claim.model_validate({k: v for k, v in _doc().items() if k != "issue"}).issue_ok()


def test_issue_hash_mismatch() -> None:
    bad = {"title": "T", "body": "x", "sha256": "0" * 64}
    assert not Claim.model_validate(_doc(issue=bad)).issue_ok()


def test_claim_rejects_naive_lease_and_long_admission() -> None:
    with pytest.raises(ValidationError):
        Claim.model_validate(_doc(lease_expires_at="2030-01-01T00:00:00"))
    with pytest.raises(ValidationError):
        Claim.model_validate(_doc(admission_value="x" * 4097))
    Claim.model_validate(_doc(admission_value="x" * 4096))


def test_check_fix_max_200() -> None:
    Check(name="a", status="ok", fix="x" * 200)
    with pytest.raises(ValidationError):
        Check(name="a", status="ok", fix="x" * 201)
    with pytest.raises(ValidationError):
        Check(name="a", status="maybe")  # type: ignore[arg-type]


def test_report_requires_version() -> None:
    with pytest.raises(ValidationError):
        ChecksReport(checks=[])  # type: ignore[call-arg]
    r = ChecksReport(sdlc_foundry_version="v1", checks=[])
    assert r.claude_credential_expires_at is None


def test_item_token() -> None:
    t = ItemToken.model_validate(
        {
            "token": "t",
            "expires_at": "2030-01-01T00:00:00Z",
            "repos": ["o/r"],
            "permissions": {"actions": "write"},
        }
    )
    assert t.permissions["actions"] == "write"


def _outcome(**over: Any) -> bytes:
    return json.dumps({"schema": 1, "outcome": "done", "admission_value": SECRET} | over).encode()


def test_outcome_rules() -> None:
    claim = Claim.model_validate(_doc())
    assert check_outcome_rules(_outcome(), claim) == []
    for outcome in ("ready-to-land", "escalated", "unfinished", "usage-limit"):
        assert check_outcome_rules(_outcome(outcome=outcome), claim) == []
    assert check_outcome_rules(_outcome(schema=True), claim)
    assert check_outcome_rules(_outcome(admission_value=5), claim)
    assert check_outcome_rules(b"[]", claim)
    assert check_outcome_rules(b"\xff", claim)

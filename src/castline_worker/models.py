"""Claim view, item token, checks report and the consumer-side outcome rules."""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, SecretStr

OUTCOMES = frozenset({"ready-to-land", "done", "escalated", "unfinished", "usage-limit"})
ADMISSION_MAX = 4096


class IssueText(BaseModel):
    """The claim's frozen issue (spec 265 `claim_docs`): sha256 of `title + "\\n" + body`."""

    model_config = ConfigDict(extra="allow")

    number: int | None = None
    title: str
    body: str
    sha256: str

    @property
    def text(self) -> str:
        return self.title + "\n" + self.body


class Claim(BaseModel):
    """A view of the spec 265 claim document; unknown fields are kept."""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    schema_: Literal[1] = Field(alias="schema")
    claim_id: str
    item: str
    repo: str
    branch: str
    admission_value: SecretStr = Field(max_length=ADMISSION_MAX)
    lease_expires_at: AwareDatetime
    resume: bool = False
    resume_commit: str | None = None
    issue: IssueText | None = None

    @property
    def item_id(self) -> str:
        """The dispatcher's item (`#12`, `spec 007`), as `cplat needs --json` names it."""
        return self.item

    def issue_ok(self) -> bool:
        """True when there is no issue text or its sha256 matches (constant-time compare)."""
        if self.issue is None:
            return True
        digest = hashlib.sha256(self.issue.text.encode("utf-8")).hexdigest()
        return hmac.compare_digest(digest.encode(), self.issue.sha256.lower().encode())


class ItemToken(BaseModel):
    token: str
    expires_at: AwareDatetime
    repos: list[str]
    permissions: dict[str, str]


class Check(BaseModel):
    name: str
    status: Literal["ok", "fail"]
    fix: str | None = Field(default=None, max_length=200)


class ChecksReport(BaseModel):
    sdlc_foundry_version: str = Field(min_length=1)
    checks: list[Check]
    claude_credential_expires_at: datetime | None = None


def check_outcome_rules(raw: bytes, claim: Claim) -> list[str]:
    """Consumer rules for the outcome document; empty list when valid."""
    try:
        doc: Any = json.loads(raw)
    except ValueError:
        return ["outcome is not valid JSON"]
    if not isinstance(doc, dict):
        return ["outcome is not a JSON object"]
    problems: list[str] = []
    schema = doc.get("schema")
    if schema != 1 or isinstance(schema, bool):
        problems.append("schema must be 1")
    if doc.get("outcome") not in OUTCOMES:
        problems.append("outcome is not one of " + ", ".join(sorted(OUTCOMES)))
    value = doc.get("admission_value")
    if not isinstance(value, str):
        problems.append("admission_value must be a string")
    elif len(value) > ADMISSION_MAX:
        problems.append(f"admission_value longer than {ADMISSION_MAX}")
    elif not hmac.compare_digest(
        value.encode("utf-8"), claim.admission_value.get_secret_value().encode("utf-8")
    ):
        problems.append("admission_value does not match the claim")
    return problems

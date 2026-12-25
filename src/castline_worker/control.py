"""Client for the four worker calls to castline-control (design.md, "Contract")."""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx
import structlog
from pydantic import SecretStr, ValidationError

from castline_worker.models import ChecksReport, Claim, ItemToken

log = structlog.get_logger()

ADMISSION_HEADER = "X-Castline-Admission-Value"
REASON_HEADER = "X-Castline-Reason"
CONNECT_TIMEOUT = 5.0
TOTAL_TIMEOUT = 10.0
CLAIM_TIMEOUT = 60.0
OUTCOME_TIMEOUT = 120.0
REDACTED = "[redacted]"
BODY_LOG_LIMIT = 2000


class ControlError(Exception):
    """Base of every answer the worker has to act on."""


class ControlUnavailable(ControlError):  # noqa: N818 - name fixed by the design's test seams
    """5xx, other 4xx, or a connect/timeout error: back off and retry."""


class WorkerAuthRefused(ControlError):  # noqa: N818 - name fixed by the design's test seams
    """401: the worker's bearer is wrong (configuration error)."""


class ClaimNotHeld(ControlError):  # noqa: N818 - name fixed by the design's test seams
    """403: this worker no longer holds the claim."""


class WorkerBug(ControlError):  # noqa: N818 - name fixed by the design's test seams
    """422, or 409 outcome_refused: the worker sent something control refuses for good."""

    def __init__(self, status: int, body: str) -> None:
        super().__init__(f"worker bug: control answered {status}")
        self.status = status
        self.body = body


@dataclass(frozen=True)
class Claimed:
    raw: bytes
    claim: Claim


@dataclass(frozen=True)
class NoClaim:
    reason: str


def _secret(value: str | SecretStr) -> str:
    return value.get_secret_value() if isinstance(value, SecretStr) else value


def _detail_code(response: httpx.Response) -> str | None:
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):
        return None
    if isinstance(detail, dict):
        code = detail.get("code")
        return code if isinstance(code, str) else None
    return None


class ControlClient:
    def __init__(
        self,
        base_url: str,
        auth: str | SecretStr,
        worker_id: str,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._auth = _secret(auth)
        self._worker_id = worker_id
        self._secrets: set[str] = {self._auth}
        self._lock = threading.Lock()
        # trust_env stays on: NO_PROXY routes control direct, never through the egress proxy.
        self._http = httpx.Client(base_url=base_url, transport=transport, trust_env=True)

    def close(self) -> None:
        self._http.close()

    def redact(self, text: str) -> str:
        """Replace every known secret (worker auth, admission values, tokens) in `text`."""
        with self._lock:
            secrets = sorted(self._secrets, key=len, reverse=True)
        for secret in secrets:
            if secret:
                text = text.replace(secret, REDACTED)
        return text

    def _remember(self, value: str) -> None:
        with self._lock:
            self._secrets.add(value)

    def _send(
        self,
        name: str,
        path: str,
        *,
        total: float,
        claim: Claim | None = None,
        json_body: Any = None,
        content: bytes | None = None,
    ) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self._auth}"}
        if claim is not None:
            value = claim.admission_value.get_secret_value()
            self._remember(value)
            headers[ADMISSION_HEADER] = value
        if content is not None:
            headers["Content-Type"] = "application/json"
        try:
            response = self._http.post(
                path,
                headers=headers,
                json=json_body if content is None else None,
                content=content,
                timeout=httpx.Timeout(total, connect=CONNECT_TIMEOUT),
            )
        except httpx.HTTPError as exc:
            log.warning("control_call_failed", call=name, error=type(exc).__name__)
            raise ControlUnavailable(f"{name}: {type(exc).__name__}") from exc
        log.info(
            "control_call",
            call=name,
            status=response.status_code,
            claim_id=claim.claim_id if claim else None,
            item_id=claim.item_id if claim else None,
            code=_detail_code(response),
        )
        return response

    def _bug(self, response: httpx.Response) -> WorkerBug:
        body = self.redact(response.text)[:BODY_LOG_LIMIT]
        log.error("worker_bug", status=response.status_code, body=body)
        return WorkerBug(response.status_code, body)

    def _raise_for(self, name: str, response: httpx.Response) -> None:
        """Map the shared failure statuses; returns for statuses the caller handles."""
        status = response.status_code
        if status == 401:
            raise WorkerAuthRefused(f"{name}: 401")
        if status == 422:
            raise self._bug(response)

    def claim(self) -> Claimed | NoClaim:
        response = self._send(
            "claim",
            "/v1/slots/claim",
            total=CLAIM_TIMEOUT,
            json_body={"worker_id": self._worker_id},
        )
        if response.status_code == 200:
            try:
                claim = Claim.model_validate_json(response.content)
            except ValidationError as exc:
                fields = [".".join(map(str, e["loc"])) for e in exc.errors()]
                log.error("claim_invalid", fields=fields)
                raise WorkerBug(200, "claim document does not match the claim view") from exc
            self._remember(claim.admission_value.get_secret_value())
            return Claimed(raw=response.content, claim=claim)
        if response.status_code == 204:
            return NoClaim(reason=response.headers.get(REASON_HEADER, ""))
        self._raise_for("claim", response)
        raise ControlUnavailable(f"claim: {response.status_code}")

    def mint_token(self, claim: Claim) -> ItemToken:
        path = f"/v1/claims/{quote(claim.claim_id, safe='')}/token"
        response = self._send(
            "token",
            path,
            total=TOTAL_TIMEOUT,
            claim=claim,
            json_body={"worker_id": self._worker_id},
        )
        if response.status_code == 201:
            try:
                token = ItemToken.model_validate_json(response.content)
            except ValidationError as exc:
                raise WorkerBug(201, "token document does not match the contract") from exc
            self._remember(token.token)
            return token
        if response.status_code == 403:
            raise ClaimNotHeld("token: 403")
        self._raise_for("token", response)
        raise ControlUnavailable(f"token: {response.status_code}")

    def report_outcome(self, claim: Claim, raw: bytes) -> str:
        path = f"/v1/claims/{quote(claim.claim_id, safe='')}/outcome"
        response = self._send("outcome", path, total=OUTCOME_TIMEOUT, claim=claim, content=raw)
        status = response.status_code
        if status == 200:
            try:
                result = json.loads(response.content).get("result")
            except (ValueError, AttributeError):
                result = None
            return result if isinstance(result, str) else "reported"
        if status == 403:
            raise ClaimNotHeld("outcome: 403")
        if status == 409 and _detail_code(response) == "outcome_refused":
            raise self._bug(response)
        self._raise_for("outcome", response)
        raise ControlUnavailable(f"outcome: {status}")

    def post_checks(self, report: ChecksReport) -> None:
        path = f"/v1/workers/{quote(self._worker_id, safe='')}/checks"
        response = self._send(
            "checks",
            path,
            total=TOTAL_TIMEOUT,
            json_body=report.model_dump(mode="json"),
        )
        if response.status_code != 204:
            raise ControlUnavailable(f"checks: {response.status_code}")

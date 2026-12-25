"""Smoke tests for health/ready/ping endpoints."""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_health_returns_ok(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ready_waits_for_control_without_a_worker(client: TestClient) -> None:
    # A plain TestClient does not run the lifespan: no worker thread, no claim answer yet.
    response = client.get("/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "waiting for control"}


def test_ping_returns_project_name(client: TestClient) -> None:
    response = client.get("/ping")
    assert response.status_code == 200
    assert response.json() == {"pong": "castline-worker"}

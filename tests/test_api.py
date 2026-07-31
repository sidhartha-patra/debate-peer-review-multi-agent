from __future__ import annotations

from fastapi.testclient import TestClient

from debate_peer_review_multi_agent.api import create_app


def test_health_endpoint_lists_debate_capabilities() -> None:
    client = TestClient(create_app())
    response = client.get("/health")
    assert response.status_code == 200
    assert "proposer" in response.json()["tools"]


def test_run_endpoint_executes_debate() -> None:
    client = TestClient(create_app())
    response = client.post(
        "/v1/agent/run",
        json={"prompt": "Review a proposal to add audit logging to a deployment API."},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "completed"

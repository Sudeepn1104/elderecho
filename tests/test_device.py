"""Tests for /api/device/fall — the physical pendant / IoT trigger endpoint."""
import pytest
from unittest.mock import patch

import backend.main as main


@pytest.fixture(autouse=True)
def reset_state():
    orig_running = main._incident_running
    yield
    main._incident_running = orig_running


# ── Happy path ────────────────────────────────────────────────────────────────

def test_device_fall_correct_secret_returns_200(client):
    """Correct secret + no incident running → 200 ok=True source=pendant."""
    main._incident_running = False
    async def noop(reason, source): pass
    with patch.object(main, "_escalate", new=noop):
        resp = client.post("/api/device/fall",
                           headers={"X-Device-Secret": main.DEVICE_SECRET})
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["source"] == "pendant"


def test_device_fall_triggers_pendant_source(client):
    """Device endpoint passes source='pendant' to _escalate (not 'fall')."""
    main._incident_running = False
    captured = []
    async def capture(reason, source):
        captured.append(source)
    with patch.object(main, "_escalate", new=capture):
        client.post("/api/device/fall",
                    headers={"X-Device-Secret": main.DEVICE_SECRET})
    assert captured == ["pendant"], f"expected ['pendant'], got {captured}"


# ── Auth failures ─────────────────────────────────────────────────────────────

def test_device_fall_wrong_secret_returns_403(client):
    """Wrong secret → 403."""
    resp = client.post("/api/device/fall",
                       headers={"X-Device-Secret": "wrong-secret"})
    assert resp.status_code == 403


def test_device_fall_missing_secret_header_returns_403(client):
    """Missing X-Device-Secret header → 403."""
    resp = client.post("/api/device/fall")
    assert resp.status_code == 403


def test_device_fall_no_secret_configured_returns_503(client, monkeypatch):
    """When DEVICE_SECRET is empty string (not configured), endpoint returns 503."""
    monkeypatch.setattr(main, "DEVICE_SECRET", "")
    resp = client.post("/api/device/fall",
                       headers={"X-Device-Secret": ""})
    assert resp.status_code == 503


# ── Conflict ──────────────────────────────────────────────────────────────────

def test_device_fall_409_when_incident_running(client):
    """Device fall → 409 when an incident is already in progress."""
    main._incident_running = True
    resp = client.post("/api/device/fall",
                       headers={"X-Device-Secret": main.DEVICE_SECRET})
    assert resp.status_code == 409


# ── Demo endpoints still work (no regression) ────────────────────────────────

def test_demo_fall_still_works_after_device_endpoint(client):
    """/api/demo/fall must still return 200 (device endpoint must not shadow it)."""
    main._incident_running = False
    async def noop(reason, source): pass
    with patch.object(main, "_escalate", new=noop):
        resp = client.post("/api/demo/fall")
    assert resp.status_code == 200
    assert resp.json()["ok"] is True

"""Tests for the call_family_member tool endpoint and _resolve_contact helper."""
import pytest
from fastapi.testclient import TestClient

import backend.main as main


# ── Fixtures ──────────────────────────────────────────────────────────────────

CONTACTS = [
    {"id": "ravi-rao",  "name": "Ravi Rao",  "relation": "son",       "phone": "+919900000001"},
    {"id": "priya-s",   "name": "Priya S",   "relation": "daughter",  "phone": "+919900000002"},
    {"id": "suresh-n",  "name": "Suresh N",  "relation": "neighbour", "phone": "+919900000003"},
    {"id": "ambulance", "name": "Ambulance", "relation": "ambulance", "phone": "108"},
]


@pytest.fixture(autouse=True)
def patch_profile(monkeypatch):
    monkeypatch.setitem(main.PROFILE, "contacts", CONTACTS)
    monkeypatch.setitem(main.PROFILE, "name", "Shantha Rao")
    monkeypatch.setitem(main.PROFILE, "call_name", "Amma")
    monkeypatch.setitem(main.PROFILE, "address", "12 MG Road, Bengaluru")


@pytest.fixture(autouse=True)
def no_active_incident(monkeypatch):
    monkeypatch.setattr(main, "_active_incident", None)


def _auth_headers():
    return {"Authorization": f"Bearer {main.TOOL_SECRET}"}


def _call_family(client, call_id="test-call-001", **kwargs):
    return client.post(
        f"/tools/{call_id}/call_family_member",
        json=kwargs,
        headers=_auth_headers(),
    )


# ── _resolve_contact (unit) ───────────────────────────────────────────────────

def test_resolve_by_id():
    assert main._resolve_contact("ravi-rao")["name"] == "Ravi Rao"


def test_resolve_by_name():
    assert main._resolve_contact("Ravi Rao")["name"] == "Ravi Rao"


def test_resolve_by_name_case_insensitive():
    assert main._resolve_contact("ravi rao")["name"] == "Ravi Rao"


def test_resolve_by_relation_son():
    assert main._resolve_contact("son")["name"] == "Ravi Rao"


def test_resolve_by_relation_daughter():
    assert main._resolve_contact("daughter")["name"] == "Priya S"


def test_resolve_by_relation_neighbour():
    assert main._resolve_contact("neighbour")["name"] == "Suresh N"


def test_resolve_kannada_son():
    assert main._resolve_contact("ಮಗ")["name"] == "Ravi Rao"


def test_resolve_kannada_son_full():
    assert main._resolve_contact("ಮಗನು")["name"] == "Ravi Rao"


def test_resolve_kannada_daughter():
    assert main._resolve_contact("ಮಗಳು")["name"] == "Priya S"


def test_resolve_kannada_neighbour():
    assert main._resolve_contact("ನೆರೆಹೊರೆ")["name"] == "Suresh N"


def test_resolve_kannada_neighbour_extended():
    assert main._resolve_contact("ನೆರೆಹೊರೆಯವರು")["name"] == "Suresh N"


def test_resolve_kannada_ambulance():
    assert main._resolve_contact("ಆಂಬ್ಯುಲೆನ್ಸ್")["id"] == "ambulance"


def test_resolve_kannada_ambulance_alt():
    assert main._resolve_contact("ಅಂಬ್ಯುಲೆನ್ಸ್")["id"] == "ambulance"


def test_resolve_unknown_returns_none():
    assert main._resolve_contact("nobody") is None


def test_resolve_empty_returns_none():
    assert main._resolve_contact("") is None


# ── /tools/{call_id}/call_family_member (HTTP) ───────────────────────────────

def test_call_by_contact_id(client):
    resp = _call_family(client, contact_id="ravi-rao")
    assert resp.status_code == 200
    assert resp.json()["ok"] is True


def test_call_by_who_name(client):
    resp = _call_family(client, who="Priya S")
    assert resp.status_code == 200
    assert resp.json()["ok"] is True


def test_call_by_who_relation(client):
    resp = _call_family(client, who="son")
    assert resp.status_code == 200


def test_call_by_who_kannada_son(client):
    resp = _call_family(client, who="ಮಗ")
    assert resp.status_code == 200
    assert resp.json()["ok"] is True


def test_call_by_who_kannada_daughter(client):
    resp = _call_family(client, who="ಮಗಳು")
    assert resp.status_code == 200


def test_call_by_who_kannada_neighbour(client):
    resp = _call_family(client, who="ನೆರೆಹೊರೆ")
    assert resp.status_code == 200


def test_call_ambulance_simulated(client):
    """Ambulance call must always be SIMULATED and return ok=True."""
    resp = _call_family(client, contact_id="ambulance")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert "SIMULATED" in body["message"]


def test_call_ambulance_via_who_kannada(client):
    """ಆಂಬ್ಯುಲೆನ್ಸ್ via 'who' field → SIMULATED ambulance."""
    resp = _call_family(client, who="ಆಂಬ್ಯುಲೆನ್ಸ್")
    assert resp.status_code == 200
    assert "SIMULATED" in resp.json()["message"]


def test_call_unknown_contact_returns_error(client):
    resp = _call_family(client, contact_id="nobody")
    assert resp.status_code == 200
    assert resp.json()["ok"] is False


def test_call_no_params_returns_error(client):
    """Neither contact_id nor who → error."""
    resp = _call_family(client)
    assert resp.status_code == 200
    assert resp.json()["ok"] is False


def test_call_message_contains_name(client):
    resp = _call_family(client, contact_id="ravi-rao")
    assert "Ravi" in resp.json()["message"]


def test_call_ambulance_message_contains_phone(client):
    resp = _call_family(client, contact_id="ambulance")
    assert "108" in resp.json()["message"]


# ── Timeline step added when active incident ──────────────────────────────────

def test_call_family_adds_timeline_step(monkeypatch, client):
    """When an incident is active, calling family adds a step with name·phone."""
    incident = {
        "id": "test-inc-001", "steps": [], "timeline": [],
        "reason": "test", "step": "detected", "step_at": "now",
        "started_at": "now",
    }
    monkeypatch.setattr(main, "_active_incident", incident)
    monkeypatch.setattr(main, "_persist_incident", lambda inc: None)

    _call_family(client, contact_id="ravi-rao")

    assert len(incident["timeline"]) == 1
    step_text = incident["timeline"][0]["text"]
    assert "Ravi Rao" in step_text
    assert "+919900000001" in step_text


def test_ambulance_timeline_step_marked_simulated(monkeypatch, client):
    incident = {
        "id": "test-inc-002", "steps": [], "timeline": [],
        "reason": "test", "step": "detected", "step_at": "now",
        "started_at": "now",
    }
    monkeypatch.setattr(main, "_active_incident", incident)
    monkeypatch.setattr(main, "_persist_incident", lambda inc: None)

    _call_family(client, contact_id="ambulance")

    assert len(incident["timeline"]) == 1
    assert incident["timeline"][0]["simulated"] is True

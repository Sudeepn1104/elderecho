"""Tests for Fix 1+2: GET /api/public/state (no auth); home.html + contact.html use it."""
import pytest
from fastapi.testclient import TestClient

import backend.main as main


# ── /api/public/state endpoint ────────────────────────────────────────────────

def test_public_state_exists(client):
    resp = client.get("/api/public/state")
    assert resp.status_code == 200


def test_public_state_no_auth_required(monkeypatch):
    """With LOGIN_REQUIRED=True the endpoint is accessible without a session cookie."""
    monkeypatch.setattr(main, "LOGIN_REQUIRED", True)
    with TestClient(main.app) as c:
        resp = c.get("/api/public/state")
    assert resp.status_code == 200


def test_public_state_has_required_fields(client):
    s = client.get("/api/public/state").json()
    for field in ("call_name", "gender", "language", "contacts", "active_incident"):
        assert field in s, f"Missing field: {field}"


def test_public_state_no_phone_numbers(client):
    s = client.get("/api/public/state").json()
    for c in s.get("contacts", []):
        assert "phone" not in c


def test_public_state_no_address(client):
    s = client.get("/api/public/state").json()
    assert "address" not in s


def test_public_state_no_profile_key(client):
    """The full 'profile' dict (which has phones/address) must not be in the response."""
    s = client.get("/api/public/state").json()
    assert "profile" not in s


def test_public_state_contacts_safe_fields_only(client):
    s = client.get("/api/public/state").json()
    for c in s.get("contacts", []):
        assert set(c.keys()) <= {"id", "name", "relation"}


def test_public_state_ambulance_excluded(client):
    """The ambulance entry must not appear in the public contacts list."""
    s = client.get("/api/public/state").json()
    ids = [c["id"] for c in s.get("contacts", [])]
    assert "ambulance" not in ids


def test_public_state_active_incident_null_when_none(client, monkeypatch):
    monkeypatch.setattr(main, "_active_incident", None)
    s = client.get("/api/public/state").json()
    assert s["active_incident"] is None


def test_public_state_active_incident_has_safe_fields(client, monkeypatch):
    inc = {"id": "i1", "status": "active", "reason": "Fall detected",
           "started_at": main._now(), "timeline": []}
    monkeypatch.setattr(main, "_active_incident", inc)
    s = client.get("/api/public/state").json()
    ai = s["active_incident"]
    assert ai is not None
    assert ai["id"] == "i1"
    assert "id" in ai and "status" in ai and "kind" in ai


# ── home.html uses /api/public/state ─────────────────────────────────────────

def test_home_html_uses_public_state():
    with open("web/home.html", encoding="utf-8") as f:
        content = f.read()
    assert "/api/public/state" in content


# ── contact.html uses /api/public/state ──────────────────────────────────────

def test_contact_html_uses_public_state():
    with open("web/contact.html", encoding="utf-8") as f:
        content = f.read()
    assert "/api/public/state" in content


# ── Fix 4: contact.html shows error for unknown who= id ──────────────────────

def test_contact_html_has_invalid_link_message():
    with open("web/contact.html", encoding="utf-8") as f:
        content = f.read()
    assert "no longer valid" in content

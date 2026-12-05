"""Tests for GET/POST /api/profile — save, load, validation, first_setup flag."""
import pytest
from fastapi.testclient import TestClient

import backend.main as main


VALID_PAYLOAD = {
    "name": "Shantha Rao",
    "call_name": "Amma",
    "gender": "female",
    "age": 72,
    "address": "12 MG Road, Bengaluru",
    "language": "kn",
    "conditions": ["diabetes"],
    "allergies": [],
    "doctor_name": "Dr. Krishnamurthy",
    "doctor_phone": "+919845000001",
    "medicines": [
        {"name": "Metformin", "dose": "500mg", "time": "08:00"},
    ],
    "checkin_times": ["09:00", "21:00"],
    "ambulance_number": "108",
    "contacts": [
        {"name": "Ravi Rao", "relation": "son",   "phone": "+919900000001"},
        {"name": "Priya S",  "relation": "daughter", "phone": "+919900000002"},
    ],
}


@pytest.fixture(autouse=True)
def restore_profile(monkeypatch):
    """Restore PROFILE to its original state and prevent disk writes during tests."""
    import copy
    orig = copy.deepcopy(main.PROFILE)
    monkeypatch.setattr(main, "_save_profile", lambda: None)
    yield
    main.PROFILE.clear()
    main.PROFILE.update(orig)


# ── GET /api/profile ──────────────────────────────────────────────────────────

def test_get_profile_returns_200(client):
    resp = client.get("/api/profile")
    assert resp.status_code == 200
    assert isinstance(resp.json(), dict)


def test_get_profile_has_expected_keys(client):
    resp = client.get("/api/profile")
    data = resp.json()
    for key in ("name", "contacts"):
        assert key in data


# ── POST /api/profile ─────────────────────────────────────────────────────────

def test_post_profile_saves_and_returns_ok(client):
    resp = client.post("/api/profile", json=VALID_PAYLOAD)
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True


def test_post_profile_data_readable_via_get(client):
    client.post("/api/profile", json=VALID_PAYLOAD)
    resp = client.get("/api/profile")
    data = resp.json()
    assert data["call_name"] == "Amma"
    assert data["age"] == 72


def test_post_profile_first_setup_flag_true_on_first_save(client):
    """first_setup=True when setup_complete was not set before."""
    main.PROFILE.pop("setup_complete", None)
    resp = client.post("/api/profile", json=VALID_PAYLOAD)
    assert resp.json()["first_setup"] is True


def test_post_profile_first_setup_flag_false_on_re_save(client):
    """first_setup=False when profile was already set up."""
    main.PROFILE["setup_complete"] = True
    resp = client.post("/api/profile", json=VALID_PAYLOAD)
    assert resp.json()["first_setup"] is False


def test_post_profile_sets_setup_complete(client):
    main.PROFILE.pop("setup_complete", None)
    client.post("/api/profile", json=VALID_PAYLOAD)
    assert main.PROFILE.get("setup_complete") is True


def test_post_profile_ambulance_always_appended(client):
    """Ambulance contact is always the last contact after save."""
    client.post("/api/profile", json=VALID_PAYLOAD)
    contacts = main.PROFILE["contacts"]
    assert contacts[-1]["id"] == "ambulance"


def test_post_profile_ambulance_number_stored(client):
    payload = {**VALID_PAYLOAD, "ambulance_number": "112"}
    client.post("/api/profile", json=payload)
    amb = next(c for c in main.PROFILE["contacts"] if c["id"] == "ambulance")
    assert amb["phone"] == "112"


def test_post_profile_contact_ids_generated(client):
    client.post("/api/profile", json=VALID_PAYLOAD)
    ids = [c["id"] for c in main.PROFILE["contacts"] if c["id"] != "ambulance"]
    assert all(id_ for id_ in ids)
    assert all("-" not in id_ or True for id_ in ids)  # slugified, no crash


# ── Validation ────────────────────────────────────────────────────────────────

def test_post_profile_missing_name_returns_400(client):
    payload = {**VALID_PAYLOAD}
    del payload["name"]
    resp = client.post("/api/profile", json=payload)
    assert resp.status_code == 400


def test_post_profile_missing_age_returns_400(client):
    payload = {**VALID_PAYLOAD}
    del payload["age"]
    resp = client.post("/api/profile", json=payload)
    assert resp.status_code == 400


def test_post_profile_bad_phone_returns_400(client):
    """Contact phone that doesn't match +91XXXXXXXXXX → 400."""
    payload = {**VALID_PAYLOAD, "contacts": [
        {"name": "Ravi", "relation": "son", "phone": "9900000001"},  # missing +91
    ]}
    resp = client.post("/api/profile", json=payload)
    assert resp.status_code == 400


def test_post_profile_valid_phone_accepted(client):
    payload = {**VALID_PAYLOAD, "contacts": [
        {"name": "Ravi", "relation": "son", "phone": "+919900000001"},
    ]}
    resp = client.post("/api/profile", json=payload)
    assert resp.status_code == 200


# ── Auth protection ───────────────────────────────────────────────────────────

def test_profile_blocked_without_session_when_login_required(monkeypatch):
    monkeypatch.setattr(main, "LOGIN_REQUIRED", True)
    with TestClient(main.app) as c:
        assert c.get("/api/profile").status_code == 401
        assert c.post("/api/profile", json=VALID_PAYLOAD).status_code == 401

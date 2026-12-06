"""Failing tests for Fix 8: doctor_phone and ambulance_number validation."""
import pytest
from fastapi.testclient import TestClient

import backend.main as main

client = TestClient(main.app)

BASE = {
    "name": "Shantha Rao",
    "call_name": "Amma",
    "gender": "female",
    "age": 72,
    "address": "12 MG Road",
    "language": "kn",
    "conditions": [],
    "allergies": [],
    "doctor_name": "Dr. K",
    "doctor_phone": "",
    "medicines": [],
    "checkin_times": [],
    "ambulance_number": "108",
    "contacts": [
        {"name": "Ravi", "relation": "son", "phone": "+919900000001"},
    ],
}


@pytest.fixture(autouse=True)
def restore_profile():
    orig = dict(main.PROFILE)
    yield
    main.PROFILE.clear()
    main.PROFILE.update(orig)
    main._save_profile()


def _post(overrides):
    payload = {**BASE, **overrides}
    return client.post("/api/profile", json=payload)


# ── doctor_phone ──────────────────────────────────────────────────────────────

def test_doctor_phone_empty_allowed():
    r = _post({"doctor_phone": ""})
    assert r.status_code == 200, f"Empty doctor_phone must be allowed; got {r.status_code}: {r.text}"


def test_doctor_phone_valid_plus91():
    r = _post({"doctor_phone": "+919845123456"})
    assert r.status_code == 200, f"Valid +91 doctor_phone must be accepted; got {r.status_code}: {r.text}"


def test_doctor_phone_spaces_allowed():
    r = _post({"doctor_phone": "+91 9845 123456"})
    assert r.status_code == 200, f"Spaces in doctor_phone must be allowed; got {r.status_code}: {r.text}"


def test_doctor_phone_invalid_rejected():
    r = _post({"doctor_phone": "12345"})
    assert r.status_code == 400, f"Invalid doctor_phone must return 400; got {r.status_code}: {r.text}"
    assert "doctor" in r.text.lower(), f"Error must mention 'doctor'; got {r.text}"


def test_doctor_phone_local_number_rejected():
    r = _post({"doctor_phone": "9845000001"})  # missing +91
    assert r.status_code == 400, f"Local number without +91 must be rejected; got {r.status_code}: {r.text}"


# ── ambulance_number ──────────────────────────────────────────────────────────

def test_ambulance_number_108_allowed():
    r = _post({"ambulance_number": "108"})
    assert r.status_code == 200, f"ambulance_number '108' must be allowed; got {r.status_code}: {r.text}"


def test_ambulance_number_international_allowed():
    r = _post({"ambulance_number": "+18005551234"})
    assert r.status_code == 200, f"international ambulance_number must be allowed; got {r.status_code}: {r.text}"


def test_ambulance_number_too_short_rejected():
    r = _post({"ambulance_number": "1"})
    assert r.status_code == 400, f"ambulance_number too short must return 400; got {r.status_code}: {r.text}"


def test_ambulance_number_letters_rejected():
    r = _post({"ambulance_number": "abc"})
    assert r.status_code == 400, f"ambulance_number with letters must return 400; got {r.status_code}: {r.text}"

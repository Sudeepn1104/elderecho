"""Failing test for Fix 9: /api/debug/config uses first real contact id."""
from fastapi.testclient import TestClient
from unittest.mock import patch

import backend.main as main

client = TestClient(main.app)


def test_debug_config_family_alert_uses_first_contact_not_ravi():
    """family_alert debug config must use the first real contact id from PROFILE,
    not the hard-coded string 'ravi'."""
    # Temporarily set profile with a different first contact id
    fake_contacts = [
        {"id": "arjun", "name": "Arjun", "relation": "son", "phone": "+919900000099"},
        {"id": "ambulance", "name": "Ambulance", "relation": "ambulance", "phone": "108"},
    ]
    with patch.dict(main.PROFILE, {"contacts": fake_contacts}):
        r = client.get("/api/debug/config/family_alert")

    assert r.status_code == 200, f"Expected 200; got {r.status_code}: {r.text}"
    cfg = r.json()
    first_msg = cfg.get("first_message", "")
    # "Arjun" should appear (the name of the first contact), not "ravi"
    assert "Arjun" in first_msg or "arjun" in first_msg.lower(), (
        f"first_message must reference the first real contact; got: {first_msg!r}"
    )


def test_debug_config_family_alert_no_hardcoded_ravi():
    """family_alert debug config must not contain literal 'ravi' when ravi is not in PROFILE."""
    fake_contacts = [
        {"id": "nisha", "name": "Nisha", "relation": "daughter", "phone": "+919900000098"},
        {"id": "ambulance", "name": "Ambulance", "relation": "ambulance", "phone": "108"},
    ]
    with patch.dict(main.PROFILE, {"contacts": fake_contacts}):
        r = client.get("/api/debug/config/family_alert")

    cfg = r.json()
    first_msg = cfg.get("first_message", "")
    # 'ravi' must not appear (it's a hard-coded fallback that leaks wrong data)
    assert "ravi" not in first_msg.lower(), (
        f"first_message must not hard-code 'ravi'; got: {first_msg!r}"
    )

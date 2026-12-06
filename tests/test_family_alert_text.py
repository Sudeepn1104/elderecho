"""Failing tests for Fix 1 (elder-relation phrasing) and Fix 2 (reason phrase)."""
import pytest
from unittest.mock import patch
from fastapi.testclient import TestClient

import backend.main as main

client = TestClient(main.app)


def _config_for(purpose, target, incident_id=None, extra_call=None):
    """Helper: get voice/config for a mock call."""
    call = {
        "call_id": "test-00000001",
        "purpose": purpose,
        "lang": "en",
        "attempt": 1,
        "target": target,
        "incident_id": incident_id,
    }
    if extra_call:
        call.update(extra_call)
    main.calls["test-00000001"] = call
    try:
        return main._config_for_call(call)
    finally:
        main.calls.pop("test-00000001", None)


@pytest.fixture(autouse=True)
def reset_incidents():
    orig = list(main.incidents)
    yield
    main.incidents.clear()
    main.incidents.extend(orig)


# ── Fix 1: elder-relation phrasing ───────────────────────────────────────────

def test_family_alert_son_female_elder_says_your_mother():
    """Son of a female elder → 'your mother', not 'your son'."""
    with patch.dict(main.PROFILE, {"gender": "female", "contacts": [
        {"id": "ravi", "name": "Ravi", "relation": "son", "phone": "+919900000001"},
        {"id": "ambulance", "name": "Ambulance", "relation": "ambulance", "phone": "108"},
    ]}):
        inc = {"id": "inc-01", "reason": "Fall detected", "amma_statement": ""}
        main.incidents.append(inc)
        call = {
            "call_id": "t-01", "purpose": "family_alert", "lang": "en",
            "attempt": 1, "target": "ravi", "incident_id": "inc-01",
        }
        main.calls["t-01"] = call
        cfg = main._config_for_call(call)
        main.calls.pop("t-01", None)

    first = cfg["first_message"]
    assert "your mother" in first, (
        f"Son of female elder → 'your mother'; got: {first!r}"
    )
    assert "your son" not in first, f"Must NOT say 'your son'; got: {first!r}"


def test_family_alert_daughter_male_elder_says_your_father():
    """Daughter of a male elder → 'your father'."""
    with patch.dict(main.PROFILE, {"gender": "male", "contacts": [
        {"id": "priya", "name": "Priya", "relation": "daughter", "phone": "+919900000002"},
        {"id": "ambulance", "name": "Ambulance", "relation": "ambulance", "phone": "108"},
    ]}):
        inc = {"id": "inc-02", "reason": "Fall detected", "amma_statement": ""}
        main.incidents.append(inc)
        call = {
            "call_id": "t-02", "purpose": "family_alert", "lang": "en",
            "attempt": 1, "target": "priya", "incident_id": "inc-02",
        }
        main.calls["t-02"] = call
        cfg = main._config_for_call(call)
        main.calls.pop("t-02", None)

    first = cfg["first_message"]
    assert "your father" in first, (
        f"Daughter of male elder → 'your father'; got: {first!r}"
    )


def test_family_alert_neighbour_says_your_neighbour():
    """Neighbour contact → 'your neighbour'."""
    with patch.dict(main.PROFILE, {"gender": "female", "contacts": [
        {"id": "suresh", "name": "Suresh", "relation": "neighbour", "phone": "+919900000003"},
        {"id": "ambulance", "name": "Ambulance", "relation": "ambulance", "phone": "108"},
    ]}):
        inc = {"id": "inc-03", "reason": "Fall detected", "amma_statement": ""}
        main.incidents.append(inc)
        call = {
            "call_id": "t-03", "purpose": "family_alert", "lang": "en",
            "attempt": 1, "target": "suresh", "incident_id": "inc-03",
        }
        main.calls["t-03"] = call
        cfg = main._config_for_call(call)
        main.calls.pop("t-03", None)

    first = cfg["first_message"]
    assert "your neighbour" in first, (
        f"Neighbour contact → 'your neighbour'; got: {first!r}"
    )


# ── Fix 2: reason phrase ──────────────────────────────────────────────────────

def test_family_alert_first_message_no_has_been_detected():
    """'Fall detected has been detected' must not appear in the first message."""
    with patch.dict(main.PROFILE, {"gender": "female", "contacts": [
        {"id": "ravi", "name": "Ravi", "relation": "son", "phone": "+919900000001"},
        {"id": "ambulance", "name": "Ambulance", "relation": "ambulance", "phone": "108"},
    ]}):
        inc = {"id": "inc-04", "reason": "Fall detected", "amma_statement": ""}
        main.incidents.append(inc)
        call = {
            "call_id": "t-04", "purpose": "family_alert", "lang": "en",
            "attempt": 1, "target": "ravi", "incident_id": "inc-04",
        }
        main.calls["t-04"] = call
        cfg = main._config_for_call(call)
        main.calls.pop("t-04", None)

    first = cfg["first_message"]
    assert "detected has been detected" not in first.lower(), (
        f"Reason phrase doubled: {first!r}"
    )
    assert "Fall detected has been" not in first, (
        f"Raw reason pasted before 'has been detected': {first!r}"
    )


def test_family_alert_system_prompt_no_has_been_detected():
    """'Fall detected has been detected' must not appear in the system prompt."""
    with patch.dict(main.PROFILE, {"gender": "female", "contacts": [
        {"id": "ravi", "name": "Ravi", "relation": "son", "phone": "+919900000001"},
        {"id": "ambulance", "name": "Ambulance", "relation": "ambulance", "phone": "108"},
    ]}):
        inc = {"id": "inc-05", "reason": "Fall detected", "amma_statement": ""}
        main.incidents.append(inc)
        call = {
            "call_id": "t-05", "purpose": "family_alert", "lang": "en",
            "attempt": 1, "target": "ravi", "incident_id": "inc-05",
        }
        main.calls["t-05"] = call
        cfg = main._config_for_call(call)
        main.calls.pop("t-05", None)

    sp = cfg["system_prompt"]
    assert "detected has been detected" not in sp.lower(), (
        f"Reason phrase doubled in system_prompt: {sp!r}"
    )


def test_family_alert_sos_phrase():
    """SOS reason → readable sentence, not 'SOS triggered has been detected'."""
    with patch.dict(main.PROFILE, {"gender": "female", "contacts": [
        {"id": "ravi", "name": "Ravi", "relation": "son", "phone": "+919900000001"},
        {"id": "ambulance", "name": "Ambulance", "relation": "ambulance", "phone": "108"},
    ]}):
        inc = {"id": "inc-06", "reason": "SOS triggered", "amma_statement": ""}
        main.incidents.append(inc)
        call = {
            "call_id": "t-06", "purpose": "family_alert", "lang": "en",
            "attempt": 1, "target": "ravi", "incident_id": "inc-06",
        }
        main.calls["t-06"] = call
        cfg = main._config_for_call(call)
        main.calls.pop("t-06", None)

    first = cfg["first_message"]
    assert "triggered has been detected" not in first.lower(), (
        f"SOS reason doubled: {first!r}"
    )

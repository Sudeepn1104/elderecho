"""Failing test for Fix 5: mix-language prompt uses elder's call_name."""
from pathlib import Path
import backend.main as main


def test_mix_lang_rules_no_hardcoded_amma():
    """The mix-language system prompt must NOT hard-code 'ಅಮ್ಮಾ'."""
    # Trigger a mix config call and inspect the system_prompt
    call = {
        "call_id": "mix-test-01", "purpose": "checkin",
        "lang": "mix", "attempt": 1, "target": "parent", "incident_id": None,
    }
    main.calls["mix-test-01"] = call
    try:
        cfg = main._config_for_call(call)
    finally:
        main.calls.pop("mix-test-01", None)

    sp = cfg.get("system_prompt", "")
    assert "ಅಮ್ಮಾ" not in sp, (
        "system_prompt must not hard-code 'ಅಮ್ಮಾ'; use the elder's call_name instead"
    )


def test_mix_lang_rules_uses_call_name():
    """The mix-language system prompt must contain the elder's actual call_name."""
    cn = main.PROFILE.get("call_name", main.PROFILE.get("name", "Elder"))
    call = {
        "call_id": "mix-test-02", "purpose": "checkin",
        "lang": "mix", "attempt": 1, "target": "parent", "incident_id": None,
    }
    main.calls["mix-test-02"] = call
    try:
        cfg = main._config_for_call(call)
    finally:
        main.calls.pop("mix-test-02", None)

    sp = cfg.get("system_prompt", "")
    assert cn in sp, (
        f"system_prompt must contain the elder's call_name '{cn}'; "
        f"got (snippet): {sp[:300]!r}"
    )

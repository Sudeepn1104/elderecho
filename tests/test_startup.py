"""Tests for Fix 11: startup warnings + datetime.utcnow() removal."""
import logging
import warnings
from datetime import datetime, timedelta, timezone

import backend.main as main


def test_is_live_ringing_no_utcnow_deprecation():
    """_is_live_ringing must not emit DeprecationWarning about utcnow."""
    call = {"status": "ringing", "token": "tok", "created_at": main._now()}
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        result = main._is_live_ringing(call)
    assert result is True


def test_is_live_ringing_fresh_call_is_live():
    call = {"status": "ringing", "token": "tok", "created_at": main._now()}
    assert main._is_live_ringing(call, max_age=60) is True


def test_is_live_ringing_old_call_not_live():
    old = (datetime.now(timezone.utc) - timedelta(seconds=120)).isoformat()
    call = {"status": "ringing", "token": "tok", "created_at": old}
    assert main._is_live_ringing(call, max_age=60) is False


def test_startup_check_has_default_password_constant():
    """_DEFAULT_FAMILY_PASSWORD constant must exist in main."""
    assert hasattr(main, "_DEFAULT_FAMILY_PASSWORD")
    assert main._DEFAULT_FAMILY_PASSWORD == "elderecho123"


def test_startup_warns_default_password(monkeypatch, caplog):
    """_check_insecure_config must log a WARNING when FAMILY_PASSWORD is the default."""
    monkeypatch.setattr(main, "FAMILY_PASSWORD", main._DEFAULT_FAMILY_PASSWORD)
    with caplog.at_level(logging.WARNING, logger="backend.main"):
        main._check_insecure_config()
    assert any("FAMILY_PASSWORD" in r.message for r in caplog.records)


def test_startup_warns_missing_session_secret(monkeypatch, caplog):
    """_check_insecure_config must log a WARNING when SESSION_SECRET env var is unset."""
    monkeypatch.delenv("SESSION_SECRET", raising=False)
    with caplog.at_level(logging.WARNING, logger="backend.main"):
        main._check_insecure_config()
    assert any("SESSION_SECRET" in r.message for r in caplog.records)


def test_startup_no_warning_changed_password(monkeypatch, caplog):
    """No FAMILY_PASSWORD warning when password is not the default."""
    monkeypatch.setattr(main, "FAMILY_PASSWORD", "super-secret-unique-password-xyz")
    with caplog.at_level(logging.WARNING, logger="backend.main"):
        main._check_insecure_config()
    assert not any("FAMILY_PASSWORD" in r.message for r in caplog.records)

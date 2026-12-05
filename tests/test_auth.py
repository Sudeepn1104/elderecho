"""Tests for the email+password login / logout system and dashboard auth middleware."""
import pytest
from fastapi.testclient import TestClient

import backend.main as main


@pytest.fixture(autouse=True)
def reset_state():
    orig_lr = main.LOGIN_REQUIRED
    yield
    main.LOGIN_REQUIRED = orig_lr


# ── /api/login ────────────────────────────────────────────────────────────────

def test_login_correct_credentials_returns_200_and_sets_cookie(client):
    """Correct email+password → 200 ok=True with ee_session cookie set."""
    resp = client.post("/api/login", json={"email": main.FAMILY_EMAIL, "password": main.FAMILY_PASSWORD})
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    assert "ee_session" in resp.cookies


def test_login_wrong_password_returns_401(client):
    """Wrong password → 401."""
    resp = client.post("/api/login", json={"email": main.FAMILY_EMAIL, "password": "wrong"})
    assert resp.status_code == 401


def test_login_wrong_email_returns_401(client):
    """Wrong email → 401."""
    resp = client.post("/api/login", json={"email": "other@example.com", "password": main.FAMILY_PASSWORD})
    assert resp.status_code == 401


def test_login_empty_credentials_returns_401(client):
    """Empty credentials → 401."""
    resp = client.post("/api/login", json={"email": "", "password": ""})
    assert resp.status_code == 401


def test_login_case_insensitive_email(client):
    """Email comparison is case-insensitive."""
    resp = client.post("/api/login", json={
        "email": main.FAMILY_EMAIL.upper(),
        "password": main.FAMILY_PASSWORD,
    })
    assert resp.status_code == 200


# ── /api/logout ───────────────────────────────────────────────────────────────

def test_logout_returns_200(client):
    """/api/logout always returns 200 ok=True."""
    resp = client.post("/api/logout")
    assert resp.status_code == 200
    assert resp.json()["ok"] is True


# ── _verify_session helper ────────────────────────────────────────────────────

def test_verify_session_accepts_valid_token():
    """_verify_session must accept the token produced by _make_session_token."""
    token = main._make_session_token()
    assert main._verify_session(token) is True


def test_verify_session_rejects_wrong_token():
    """_verify_session must reject any other string."""
    assert main._verify_session("wrong") is False
    assert main._verify_session("") is False


# ── auth middleware ───────────────────────────────────────────────────────────

def test_middleware_blocks_api_state_without_session(monkeypatch):
    """With LOGIN_REQUIRED=True, /api/state → 401 without a session cookie."""
    monkeypatch.setattr(main, "LOGIN_REQUIRED", True)
    with TestClient(main.app) as c:
        resp = c.get("/api/state")
    assert resp.status_code == 401
    assert resp.json()["error"] == "not_authenticated"


def test_middleware_allows_api_state_with_valid_session(monkeypatch):
    """With LOGIN_REQUIRED=True, /api/state → 200 when a valid session cookie is set."""
    monkeypatch.setattr(main, "LOGIN_REQUIRED", True)
    token = main._make_session_token()
    with TestClient(main.app) as c:
        resp = c.get("/api/state", cookies={"ee_session": token})
    assert resp.status_code == 200


def test_middleware_blocks_api_profile_without_session(monkeypatch):
    """With LOGIN_REQUIRED=True, /api/profile → 401 without a session cookie."""
    monkeypatch.setattr(main, "LOGIN_REQUIRED", True)
    with TestClient(main.app) as c:
        resp = c.get("/api/profile")
    assert resp.status_code == 401


def test_middleware_allows_api_poll_without_session(monkeypatch):
    """/api/poll is unprotected (used by contact.html which is a shared link)."""
    monkeypatch.setattr(main, "LOGIN_REQUIRED", True)
    with TestClient(main.app) as c:
        resp = c.get("/api/poll/parent")
    assert resp.status_code == 200


def test_middleware_allows_voice_config_without_session(monkeypatch):
    """/voice/config is unprotected (HeyKoala server-to-server callback)."""
    monkeypatch.setattr(main, "LOGIN_REQUIRED", True)
    with TestClient(main.app) as c:
        resp = c.post("/voice/config", json={})
    assert resp.status_code == 200


def test_middleware_allows_api_login_without_session(monkeypatch):
    """/api/login is always unprotected."""
    monkeypatch.setattr(main, "LOGIN_REQUIRED", True)
    with TestClient(main.app) as c:
        resp = c.post("/api/login", json={"email": main.FAMILY_EMAIL, "password": main.FAMILY_PASSWORD})
    assert resp.status_code == 200


def test_middleware_bypass_when_login_required_false(monkeypatch):
    """When LOGIN_REQUIRED=False, /api/state succeeds without any cookie."""
    monkeypatch.setattr(main, "LOGIN_REQUIRED", False)
    with TestClient(main.app) as c:
        resp = c.get("/api/state")
    assert resp.status_code == 200


def test_middleware_allows_api_calls_without_session(monkeypatch):
    """/api/calls/* is unprotected (used by home.html on elder's device)."""
    monkeypatch.setattr(main, "LOGIN_REQUIRED", True)
    fake_cid = "00000000-0000-0000-0000-000000000000"
    with TestClient(main.app) as c:
        resp = c.post(f"/api/calls/{fake_cid}/ended")
    assert resp.status_code != 401


# ── contact.html URL still works ─────────────────────────────────────────────

def test_contact_page_accessible_without_login(monkeypatch):
    """contact.html?who=ravi must remain accessible without a session (shared SMS link)."""
    monkeypatch.setattr(main, "LOGIN_REQUIRED", True)
    with TestClient(main.app, follow_redirects=False) as c:
        resp = c.get("/contact.html")
    assert resp.status_code != 302, "contact.html must not redirect to login"


# ── first-time setup redirect ─────────────────────────────────────────────────

def test_dashboard_redirects_to_setup_when_not_configured(monkeypatch):
    """Logged-in user hitting /dashboard.html before first setup → redirect to /setup.html."""
    monkeypatch.setattr(main, "LOGIN_REQUIRED", True)
    monkeypatch.setitem(main.PROFILE, "setup_complete", False)
    token = main._make_session_token()
    with TestClient(main.app, follow_redirects=False) as c:
        resp = c.get("/dashboard.html", cookies={"ee_session": token})
    assert resp.status_code == 302
    assert "/setup.html" in resp.headers["location"]


def test_dashboard_no_redirect_when_setup_complete(monkeypatch):
    """Logged-in user with completed setup can reach /dashboard.html directly."""
    monkeypatch.setattr(main, "LOGIN_REQUIRED", True)
    monkeypatch.setitem(main.PROFILE, "setup_complete", True)
    token = main._make_session_token()
    with TestClient(main.app, follow_redirects=False) as c:
        resp = c.get("/dashboard.html", cookies={"ee_session": token})
    assert resp.status_code == 200

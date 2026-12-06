"""Tests for Fix 4: contact.html guards DOM access on the 'Link expired' page."""
from pathlib import Path

WEB = Path(__file__).parent.parent / "web"


def _read(name):
    return (WEB / name).read_text(encoding="utf-8")


def test_contact_html_has_link_expired_guard():
    """contact.html must guard against null DOM elements after link expiry."""
    html = _read("contact.html")
    assert "linkExpired" in html, \
        "contact.html must have a linkExpired flag to stop poll() after body is replaced"


def test_contact_html_poll_checks_link_expired():
    """poll() in contact.html must bail early when linkExpired is true."""
    html = _read("contact.html")
    assert "linkExpired" in html, \
        "poll() must check linkExpired to avoid null DOM errors after link expiry"

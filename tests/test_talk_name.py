"""Tests for Fix 3: talk.html loads call_name from API instead of hard-coding."""
from pathlib import Path

WEB = Path(__file__).parent.parent / "web"


def _read(name):
    return (WEB / name).read_text(encoding="utf-8")


def test_talk_html_no_hardcoded_amma_in_resolve_label():
    """resolveLabel in talk.html must not return a hard-coded elder name."""
    html = _read("talk.html")
    assert "return 'Amma'" not in html, \
        "resolveLabel must not hard-code 'Amma'; load call_name from /api/public/state"


def test_talk_html_fetches_public_state():
    """talk.html must load call_name/gender from /api/public/state."""
    html = _read("talk.html")
    assert "/api/public/state" in html, \
        "talk.html must fetch /api/public/state to get the elder's call_name"

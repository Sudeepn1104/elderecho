"""Tests for Fix B: no CDN imports in HTML pages."""
from pathlib import Path

WEB = Path(__file__).parent.parent / "web"
CDN_URL = "cdn.jsdelivr.net"
VENDOR_IMPORT = "/vendor/heykoala-client-0.2.0.js"


def _read(name):
    return (WEB / name).read_text(encoding="utf-8")


def test_home_html_no_cdn():
    """home.html must not load scripts from a CDN."""
    assert CDN_URL not in _read("home.html"), \
        f"home.html still imports from {CDN_URL}"


def test_home_html_uses_vendor():
    """home.html must import HeyKoalaCall from the local vendor file."""
    assert VENDOR_IMPORT in _read("home.html"), \
        f"home.html must import from {VENDOR_IMPORT}"


def test_talk_html_no_cdn():
    """talk.html must not load scripts from a CDN."""
    assert CDN_URL not in _read("talk.html"), \
        f"talk.html still imports from {CDN_URL}"


def test_talk_html_uses_vendor():
    """talk.html must import HeyKoalaCall from the local vendor file."""
    assert VENDOR_IMPORT in _read("talk.html"), \
        f"talk.html must import from {VENDOR_IMPORT}"


def test_vendor_file_exists():
    """The vendor file must exist so the import resolves."""
    assert (WEB / "vendor" / "heykoala-client-0.2.0.js").exists()

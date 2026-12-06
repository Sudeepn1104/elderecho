"""Failing test for Fix 7: dashboard.html chip row must not cause horizontal scroll."""
from pathlib import Path

WEB = Path(__file__).parent.parent / "web"


def _html():
    return (WEB / "dashboard.html").read_text(encoding="utf-8")


def test_ladder_has_overflow_x_auto():
    """The .ladder section must have overflow-x:auto so chips scroll within the row."""
    html = _html()
    # Look for overflow-x on .ladder
    assert "overflow-x" in html, (
        "dashboard.html .ladder must have overflow-x (auto) to prevent full-page horizontal scroll"
    )


def test_stepbox_has_min_width():
    """Each .stepbox must have a min-width so chips don't collapse below readable size."""
    html = _html()
    assert "min-width" in html, (
        "dashboard.html .stepbox must have min-width to stay readable at 360px"
    )

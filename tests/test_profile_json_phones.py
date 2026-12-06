"""Fix 10: profile.json must not contain real (non-placeholder) phone numbers."""
import json, re
from pathlib import Path

PROFILE_PATH = Path(__file__).parent.parent / "backend" / "profile.json"

# Real Indian mobile prefixes (non-exhaustive but covers common ones)
_REAL_PREFIXES = re.compile(r"\+91[6-9]\d{9}")
# Placeholder pattern: +919000000001 .. +919000000099 or +919900000001..
_PLACEHOLDER = re.compile(r"\+9190{7,}\d{1,4}|\+9199{3,}\d{6,}")


def _all_phones(obj):
    """Recursively collect all strings that look like phone numbers."""
    phones = []
    if isinstance(obj, dict):
        for v in obj.values():
            phones.extend(_all_phones(v))
    elif isinstance(obj, list):
        for item in obj:
            phones.extend(_all_phones(item))
    elif isinstance(obj, str) and obj.startswith("+91") and len(obj) >= 13:
        phones.append(obj)
    return phones


def test_profile_json_phones_are_placeholders():
    """All +91 phone numbers in profile.json must look like test placeholders."""
    data = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
    phones = _all_phones(data)
    for phone in phones:
        # Strip spaces for checking
        p = phone.replace(" ", "")
        # Must NOT be a plausibly real number (real prefix + 10 digits but NOT 000000* pattern)
        if _REAL_PREFIXES.match(p):
            digits_after_91 = p[3:]  # strip +91
            # Placeholder: has 7+ consecutive zeros or matches 9000000001 pattern
            is_placeholder = (
                "0000000" in digits_after_91 or
                digits_after_91.startswith("900000") or
                digits_after_91.startswith("990000")
            )
            assert is_placeholder, (
                f"profile.json contains a potentially real phone number: {phone!r}. "
                "Replace with a placeholder like +919000000001."
            )

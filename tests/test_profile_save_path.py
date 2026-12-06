"""Failing tests for Fix 1: profile saves to data/profile.json, not backend/profile.json."""
import json
from pathlib import Path
from unittest.mock import patch, mock_open, MagicMock
import pytest

import backend.main as main

BACKEND_PROFILE = Path(__file__).parent.parent / "backend" / "profile.json"
DATA_PROFILE    = Path(__file__).parent.parent / "data" / "profile.json"


# ── Fix 1a: _save_profile must NOT write backend/profile.json ─────────────────

def test_save_profile_does_not_overwrite_backend_json():
    """_save_profile() must not write to backend/profile.json."""
    orig_mtime = BACKEND_PROFILE.stat().st_mtime if BACKEND_PROFILE.exists() else None
    orig_text  = BACKEND_PROFILE.read_text(encoding="utf-8") if BACKEND_PROFILE.exists() else ""
    written_paths = []

    real_open = open
    def spy_open(path, mode="r", **kwargs):
        if "w" in mode:
            written_paths.append(str(path))
        return real_open(path, mode, **kwargs)

    with patch("builtins.open", side_effect=spy_open), \
         patch.object(main, "_db", MagicMock()):
        try:
            main._save_profile()
        except Exception:
            pass

    backend_path_str = str(BACKEND_PROFILE)
    assert not any(
        backend_path_str in p or p == backend_path_str
        for p in written_paths
    ), (
        f"_save_profile() must not write backend/profile.json; wrote: {written_paths}"
    )


def test_save_profile_writes_data_profile_json(tmp_path):
    """_save_profile() must write to data/profile.json (or equivalent under data/)."""
    written = {}

    real_open = open
    def capture_open(path, mode="r", **kwargs):
        if "w" in mode and "data" in str(path).replace("\\", "/"):
            # Capture what would be written
            buf = MagicMock()
            buf.__enter__ = lambda s: buf
            buf.__exit__ = MagicMock(return_value=False)
            written["path"] = str(path)
            # Actually write so we don't break other things
            return real_open(path, mode, **kwargs)
        return real_open(path, mode, **kwargs)

    # Ensure data dir exists
    DATA_PROFILE.parent.mkdir(parents=True, exist_ok=True)

    with patch.object(main, "_db", MagicMock()):
        main._save_profile()

    # After calling _save_profile, data/profile.json must exist
    assert DATA_PROFILE.exists(), (
        "data/profile.json must exist after _save_profile(); "
        "currently _save_profile() writes to backend/profile.json instead"
    )


# ── Fix 1b: load order ────────────────────────────────────────────────────────

def test_load_prefers_data_profile_over_template(tmp_path):
    """When data/profile.json exists, _load_profile_from_file() must return its content."""
    DATA_PROFILE.parent.mkdir(parents=True, exist_ok=True)
    sentinel = {"name": "DataOverride", "_test_sentinel": True}
    DATA_PROFILE.write_text(json.dumps(sentinel), encoding="utf-8")
    try:
        result = main._load_profile_from_file()
        assert result.get("_test_sentinel") is True, (
            f"_load_profile_from_file() must prefer data/profile.json; got name={result.get('name')!r}"
        )
    finally:
        DATA_PROFILE.unlink(missing_ok=True)


# ── Fix 1c: template contacts ─────────────────────────────────────────────────

def test_template_has_expected_contacts():
    """backend/profile.json template must have Sudeep (son), Rahul (relative), Om (neighbour)."""
    data = json.loads(BACKEND_PROFILE.read_text(encoding="utf-8"))
    contact_names = {c["name"].lower() for c in data.get("contacts", [])}
    for expected in ("sudeep", "rahul", "om"):
        assert expected in contact_names, (
            f"backend/profile.json must have contact '{expected}'; got: {contact_names}"
        )


def test_template_address_is_mangaluru():
    """backend/profile.json template address must reference Mangaluru."""
    data = json.loads(BACKEND_PROFILE.read_text(encoding="utf-8"))
    addr = data.get("address", "").lower()
    assert "mangaluru" in addr or "mangalore" in addr, (
        f"backend/profile.json address must be Mangaluru; got: {addr!r}"
    )

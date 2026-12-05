"""
Set environment variables before backend.main is imported.
Any test file that imports backend.main will see these values.
"""
import os

os.environ.setdefault("HEYKOALA_BASE_URL",  "http://heykoala.test.invalid")
os.environ.setdefault("HEYKOALA_API_KEY",   "test-hk-key")
os.environ.setdefault("PUBLIC_BASE_URL",    "http://localhost:8000")
os.environ.setdefault("OPENROUTER_API_KEY", "test-or-key")
os.environ.setdefault("USE_SARVAM_TTS",     "false")
os.environ.setdefault("REAL_PHONE_CALLS",   "false")
os.environ.setdefault("DEVICE_SECRET",      "test-device-secret")
os.environ.setdefault("LOGIN_REQUIRED",     "false")   # auth disabled in tests
os.environ.setdefault("FAMILY_EMAIL",       "test@example.com")
os.environ.setdefault("FAMILY_PASSWORD",    "testpass123")

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="session")
def client():
    from backend.main import app
    return TestClient(app)

"""Tests for _config_for_call and /voice/config fallback."""
import uuid
import pytest


def _call(purpose, lang=None, **extra):
    return {"call_id": str(uuid.uuid4()), "purpose": purpose, "lang": lang, **extra}


# ── _config_for_call ──────────────────────────────────────────────────────────

class TestConfigForCall:
    @pytest.fixture(autouse=True)
    def _import(self):
        from backend.main import _config_for_call, PROFILE
        self.cfg = _config_for_call
        self.profile = PROFILE

    def test_checkin_kn_stt(self):
        cfg = self.cfg(_call("checkin", lang="kn"))
        assert cfg["stt_config"]["config"]["language"] == "kn-IN"

    def test_checkin_en_stt(self):
        cfg = self.cfg(_call("checkin", lang="en"))
        assert cfg["stt_config"]["config"]["language"] == "en-IN"

    def test_checkin_kn_first_message(self):
        cfg = self.cfg(_call("checkin", lang="kn"))
        # Must be Kannada greeting
        assert "ನಮಸ್ಕಾರ" in cfg["first_message"]

    def test_checkin_en_first_message(self):
        cfg = self.cfg(_call("checkin", lang="en"))
        assert cfg["first_message"].startswith("Hello")

    def test_no_tts_by_default(self):
        cfg = self.cfg(_call("checkin", lang="kn"))
        assert "tts_config" not in cfg, "tts_config must be absent when USE_SARVAM_TTS=false"

    def test_checkin_has_set_language_tool(self):
        cfg = self.cfg(_call("checkin", lang="kn"))
        names = [t["name"] for t in cfg.get("tools", [])]
        assert "set_language" in names

    def test_emergency_check_kn_stt(self):
        cfg = self.cfg(_call("emergency_check", lang="kn", attempt=1))
        assert cfg["stt_config"]["config"]["language"] == "kn-IN"

    def test_emergency_check_en_stt(self):
        cfg = self.cfg(_call("emergency_check", lang="en", attempt=1))
        assert cfg["stt_config"]["config"]["language"] == "en-IN"

    def test_emergency_check_has_report_tool(self):
        cfg = self.cfg(_call("emergency_check", lang="kn", attempt=1))
        names = [t["name"] for t in cfg.get("tools", [])]
        assert "report_status" in names

    def test_emergency_check_attempt2_kn(self):
        cfg = self.cfg(_call("emergency_check", lang="kn", attempt=2))
        # Second attempt uses a different first message
        assert "ನನ್ನ ಮಾತು" in cfg["first_message"]

    def test_emergency_check_attempt2_en(self):
        cfg = self.cfg(_call("emergency_check", lang="en", attempt=2))
        assert "can you hear me" in cfg["first_message"].lower()

    def test_family_alert_english_stt(self):
        cfg = self.cfg(_call("family_alert", lang="en"))
        assert cfg["stt_config"]["config"]["language"] == "en-IN"

    def test_ambulance_first_message(self):
        cfg = self.cfg(_call("ambulance", lang="en"))
        assert "SIMULATED AMBULANCE" in cfg["first_message"]

    def test_ambulance_english_stt(self):
        cfg = self.cfg(_call("ambulance", lang="en"))
        assert cfg["stt_config"]["config"]["language"] == "en-IN"

    def test_unknown_purpose_returns_family_config(self):
        cfg = self.cfg(_call("unknown_purpose", lang="en"))
        # Falls through to else → family config, English only
        assert cfg["stt_config"]["config"]["language"] == "en-IN"


# ── /voice/config endpoint ────────────────────────────────────────────────────

def test_voice_config_unknown_call_id_returns_200(client):
    resp = client.post("/voice/config", json={"metadata": {"call_id": "does-not-exist"}})
    assert resp.status_code == 200
    body = resp.json()
    assert "llm_config" in body
    assert "system_prompt" in body


def test_voice_config_no_call_id_returns_200(client):
    resp = client.post("/voice/config", json={})
    assert resp.status_code == 200
    body = resp.json()
    assert "llm_config" in body


def test_voice_config_fallback_has_safe_first_message(client):
    resp = client.post("/voice/config", json={"metadata": {"call_id": "ghost-id"}})
    body = resp.json()
    assert "first_message" in body
    assert body["first_message"]  # not empty

"""Tests for Fix 9: invalid JSON body → 400 {"error":"invalid JSON"} on voice/tools routes."""
import backend.main as main

BAD_JSON = b"not json at all"
JSON_HDR = {"Content-Type": "application/json"}


def test_voice_config_bad_json_returns_400(client):
    resp = client.post("/voice/config", content=BAD_JSON, headers=JSON_HDR)
    assert resp.status_code == 400
    assert resp.json().get("error") == "invalid JSON"


def test_tool_report_status_bad_json_returns_400(client):
    resp = client.post(
        "/tools/fake-call-id/report_status",
        content=BAD_JSON,
        headers={**JSON_HDR, "Authorization": f"Bearer {main.TOOL_SECRET}"},
    )
    assert resp.status_code == 400
    assert resp.json().get("error") == "invalid JSON"


def test_tool_set_language_bad_json_returns_400(client):
    resp = client.post(
        "/tools/fake-call-id/set_language",
        content=BAD_JSON,
        headers={**JSON_HDR, "Authorization": f"Bearer {main.TOOL_SECRET}"},
    )
    assert resp.status_code == 400
    assert resp.json().get("error") == "invalid JSON"


def test_tool_call_family_bad_json_returns_400(client):
    resp = client.post(
        "/tools/fake-call-id/call_family_member",
        content=BAD_JSON,
        headers={**JSON_HDR, "Authorization": f"Bearer {main.TOOL_SECRET}"},
    )
    assert resp.status_code == 400
    assert resp.json().get("error") == "invalid JSON"


def test_device_event_bad_json_returns_400(client):
    resp = client.post(
        "/api/device/event",
        content=BAD_JSON,
        headers={**JSON_HDR, "X-Device-Key": main.DEVICE_KEY},
    )
    assert resp.status_code == 400
    assert resp.json().get("error") == "invalid JSON"

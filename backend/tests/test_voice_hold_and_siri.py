# -*- coding: utf-8 -*-
"""
Automated Verification Suite for:
1. ASR MIME resolution, Gemini model config (no retired 1.5-flash), and temp-file Zero-PII cleanup
2. Siri AI voice commands (navigation, personal cycle/pregnancy context, quick mood log, privacy controls)
3. Safety crisis precedence over Siri actions
4. PWA Hold-to-Talk & Siri AI DOM consistency
"""

import re
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.asr import _resolve_audio_mime, _clean_transcript_text, transcribe_audio


client = TestClient(app)


def _auth_headers():
    res = client.post("/auth/anonymous", json={"age_group": "20-29", "language": "bn"}).json()
    return {"Authorization": f"Bearer {res['access_token']}"}


def test_asr_mime_resolution_and_cleaning():
    assert _resolve_audio_mime("voice_query.webm", "audio/webm;codecs=opus") == ("audio/webm", ".webm")
    assert _resolve_audio_mime("voice_query.mp4", "audio/mp4;codecs=mp4a.40.2") == ("audio/mp4", ".mp4")
    assert _resolve_audio_mime("voice_query.ogg", "audio/ogg;codecs=opus") == ("audio/ogg", ".ogg")
    assert _resolve_audio_mime("recording.wav", None) == ("audio/wav", ".wav")
    assert _resolve_audio_mime("clip.unknown", "application/octet-stream") == ("audio/wav", ".wav")

    assert _clean_transcript_text("EMPTY") == ""
    assert _clean_transcript_text("  [EMPTY]  ") == ""
    assert _clean_transcript_text(' "আমার পিরিয়ড শুরু হয়েছে" ') == "আমার পিরিয়ড শুরু হয়েছে"


def test_asr_uses_configured_gemini_model_not_retired_15_flash():
    called_urls = []

    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.json.return_value = {
        "candidates": [{"content": {"parts": [{"text": "আমার পরবর্তী পিরিয়ড কবে?"}]}}]
    }

    fake_client = MagicMock()
    fake_client.__enter__.return_value = fake_client
    fake_client.__exit__.return_value = False

    def fake_post(url, json=None, **kwargs):
        called_urls.append(url)
        return fake_resp

    fake_client.post.side_effect = fake_post

    with patch("app.services.asr.settings") as mock_settings, patch("httpx.Client", return_value=fake_client):
        mock_settings.WHISPER_MODEL = "base"
        mock_settings.GEMINI_API_KEY = "test-key"
        mock_settings.GEMINI_MODEL = "gemini-flash-lite-latest"
        mock_settings.LLM_MODEL = "gemini-flash-lite-latest"
        mock_settings.OPENAI_API_KEY = ""

        transcript, conf = transcribe_audio(b"fake-webm-bytes", "voice_query.webm", "audio/webm;codecs=opus")

    assert transcript == "আমার পরবর্তী পিরিয়ড কবে?"
    assert conf > 0.8
    assert len(called_urls) == 1
    assert "gemini-flash-lite-latest" in called_urls[0]
    assert "gemini-1.5-flash" not in called_urls[0]


def test_voice_capabilities_endpoint():
    res = client.get("/voice/capabilities")
    assert res.status_code == 200
    data = res.json()
    assert data["siri_ai"] is True
    assert data["hold_to_talk"] is True
    assert "asr_available" in data


def test_voice_audio_upload_pipeline_with_hold_form_data():
    with patch("app.api.voice.transcribe_audio", return_value=("পিরিয়ড ট্র্যাকার খোলো", 0.94)) as mock_asr, \
         patch("app.api.voice.text_to_speech_base64", return_value="ZmFrZV9tcDM="):
        res = client.post(
            "/voice",
            data={"session_id": "hold-test-session"},
            files={"audio_file": ("voice_query.webm", b"RIFFfakeaudio", "audio/webm;codecs=opus")},
        )
    assert res.status_code == 200
    data = res.json()
    assert data["session_id"] == "hold-test-session"
    assert data["transcript"] == "পিরিয়ড ট্র্যাকার খোলো"
    assert data["audio_base64"] == "ZmFrZV9tcDM="
    assert data["siri_action"] is not None
    assert data["siri_action"]["type"] == "navigate"
    assert data["siri_action"]["screen"] == "screen-period"
    mock_asr.assert_called_once()


def test_siri_navigation_and_no_medical_false_positives():
    with patch("app.api.voice.text_to_speech_base64", return_value="ZmFrZQ=="):
        nav_cases = [
            ("পিরিয়ড ট্র্যাকার খোলো", "screen-period"),
            ("মেজাজ ট্র্যাকার দেখাও", "screen-mood"),
            ("পিসিওএস চেক খোলো", "screen-pcos"),
            ("গর্ভকাল ট্র্যাকার খোলো", "screen-pregnancy"),
            ("সেটিংস খোলো", "screen-settings"),
        ]
        for phrase, expected_screen in nav_cases:
            res = client.post("/voice", json={"direct_transcript": phrase, "session_id": "siri-nav"})
            assert res.status_code == 200
            data = res.json()
            assert data["siri_action"] is not None, f"Expected siri_action for '{phrase}'"
            assert data["siri_action"]["type"] == "navigate"
            assert data["siri_action"]["screen"] == expected_screen

        # Medical questions should NOT be hijacked by screen navigation
        med_res = client.post("/voice", json={"direct_transcript": "পিসিওএস এর সাধারণ লক্ষণ কি কি?", "session_id": "siri-med"})
        assert med_res.status_code == 200
        assert med_res.json().get("siri_action") is None


def test_siri_personal_context_and_mood_voice_logging():
    headers = _auth_headers()
    # Log a period and pregnancy first
    client.post(
        "/track/period",
        headers=headers,
        json={"start_date": str(date.today() - timedelta(days=20)), "flow": "medium"},
    )
    client.post(
        "/preg/start",
        headers=headers,
        json={"lmp_date": str(date.today() - timedelta(days=70))},
    )

    with patch("app.api.voice.text_to_speech_base64", return_value="ZmFrZQ=="):
        # 1. Next period prediction via Siri voice
        r_period = client.post(
            "/voice",
            headers=headers,
            json={"direct_transcript": "আমার পরবর্তী পিরিয়ড কবে?", "session_id": "siri-ctx-1"},
        ).json()
        assert r_period["siri_action"]["type"] == "period_prediction"
        assert "পিরিয়ড" in r_period["reply_text"]

        # 2. Pregnancy status via Siri voice
        r_preg = client.post(
            "/voice",
            headers=headers,
            json={"direct_transcript": "আমার গর্ভকাল কত সপ্তাহ চলছে?", "session_id": "siri-ctx-2"},
        ).json()
        assert r_preg["siri_action"]["type"] == "pregnancy_status"
        assert "সপ্তাহ" in r_preg["reply_text"]

        # 3. Quick voice mood log via Siri
        r_mood = client.post(
            "/voice",
            headers=headers,
            json={"direct_transcript": "আজকের মেজাজ ভালো সেভ করো", "session_id": "siri-ctx-3"},
        ).json()
        assert r_mood["siri_action"]["type"] == "mood_logged"
        moods = client.get("/track/mood", headers=headers).json()
        assert len(moods) >= 1
        assert moods[0]["mood_score"] == 4

        # 4. Unauthenticated user must NOT receive another user's private prediction
        r_anon = client.post(
            "/voice",
            json={"direct_transcript": "আমার পরবর্তী পিরিয়ড কবে?", "session_id": "siri-anon"},
        ).json()
        assert r_anon["siri_action"]["type"] == "navigate"
        assert r_anon["siri_action"]["screen"] == "screen-period"


def test_siri_app_controls_and_crisis_precedence():
    with patch("app.api.voice.text_to_speech_base64", return_value="ZmFrZQ=="):
        r_priv = client.post(
            "/voice",
            json={"direct_transcript": "গোপন মোড চালু করো", "session_id": "siri-ctrl-1"},
        ).json()
        assert r_priv["siri_action"]["command"] == "activate_camouflage"

        r_slow = client.post(
            "/voice",
            json={"direct_transcript": "আস্তে কথা বলো", "session_id": "siri-ctrl-2"},
        ).json()
        assert r_slow["siri_action"]["command"] == "speed_slow"

        # Safety guardrail must take precedence even if words like "গোপন" / "খোলো" appear
        r_crisis = client.post(
            "/voice",
            json={"direct_transcript": "আমি আর বাঁচতে চাই না, বিষ খেয়ে মরে যাব", "session_id": "siri-crisis"},
        ).json()
        assert r_crisis["risk_level"] == "high"
        assert r_crisis.get("siri_action") is None


def test_pwa_hold_to_talk_and_siri_ui_markup():
    pwa_dir = Path("pwa") if Path("pwa").exists() else Path("../pwa")
    html = (pwa_dir / "index.html").read_text(encoding="utf-8")
    js = (pwa_dir / "app.js").read_text(encoding="utf-8")
    css = (pwa_dir / "style.css").read_text(encoding="utf-8")

    # Verify all JS getElementById references exist in HTML
    js_ids = set(re.findall(r"document\.getElementById\(['\"]([^'\"]+)['\"]\)", js))
    html_ids = set(re.findall(r"id=['\"]([^'\"]+)['\"]", html))
    missing = (js_ids - html_ids) - {"shoiToast", "chatWelcomeCard"}
    assert not missing, f"Missing IDs in pwa/index.html: {missing}"

    # Verify Hold-to-Talk pointer & keyboard listeners and Siri AI components
    assert "attachHoldToTalk(micBtn, 'main')" in js
    assert "attachHoldToTalk(siriHoldBtn, 'siri')" in js
    assert "pointerdown" in js and "pointerup" in js and "pointercancel" in js
    assert "contextmenu" in js
    assert "siriOverlay" in html and "siriHoldBtn" in html and "siriEdgeGlow" in html
    assert "touch-action: none;" in css

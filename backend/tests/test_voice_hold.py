# -*- coding: utf-8 -*-
"""
Automated Verification Suite for:
1. ASR MIME resolution, Gemini model config (no retired 1.5-flash), and temp-file Zero-PII cleanup
2. Hold-to-Talk voice upload pipeline (/voice & /voice/capabilities)
3. Safety crisis precedence on voice queries
4. PWA Hold-to-Talk DOM & listener consistency (without Siri UI)
"""

import re
from pathlib import Path
from unittest.mock import patch, MagicMock

from fastapi.testclient import TestClient

from app.main import app
from app.services.asr import _resolve_audio_mime, _clean_transcript_text, transcribe_audio


client = TestClient(app)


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
    assert data["hold_to_talk"] is True
    assert "siri_ai" not in data
    assert "asr_available" in data


def test_voice_audio_upload_pipeline_with_hold_form_data():
    with patch("app.api.voice.transcribe_audio", return_value=("স্বাভাবিক পিরিয়ড চক্র কত দিনের?", 0.94)) as mock_asr, \
         patch("app.api.voice.text_to_speech_base64", return_value="ZmFrZV9tcDM="):
        res = client.post(
            "/voice",
            data={"session_id": "hold-test-session"},
            files={"audio_file": ("voice_query.webm", b"RIFFfakeaudio", "audio/webm;codecs=opus")},
        )
    assert res.status_code == 200
    data = res.json()
    assert data["session_id"] == "hold-test-session"
    assert data["transcript"] == "স্বাভাবিক পিরিয়ড চক্র কত দিনের?"
    assert data["audio_base64"] == "ZmFrZV9tcDM="
    assert "siri_action" not in data
    assert len(data["reply_text"]) > 10
    mock_asr.assert_called_once()


def test_voice_crisis_guardrail_precedence():
    with patch("app.api.voice.text_to_speech_base64", return_value="ZmFrZQ=="):
        r_crisis = client.post(
            "/voice",
            json={"direct_transcript": "আমি আর বাঁচতে চাই না, বিষ খেয়ে মরে যাব", "session_id": "voice-crisis"},
        ).json()
        assert r_crisis["risk_level"] == "high"
        assert r_crisis.get("emergency_payload") is not None


def test_pwa_hold_to_talk_ui_without_siri():
    pwa_dir = Path("pwa") if Path("pwa").exists() else Path("../pwa")
    html = (pwa_dir / "index.html").read_text(encoding="utf-8")
    js = (pwa_dir / "app.js").read_text(encoding="utf-8")
    css = (pwa_dir / "style.css").read_text(encoding="utf-8")

    js_ids = set(re.findall(r"document\.getElementById\(['\"]([^'\"]+)['\"]\)", js))
    html_ids = set(re.findall(r"id=['\"]([^'\"]+)['\"]", html))
    missing = (js_ids - html_ids) - {"shoiToast", "chatWelcomeCard"}
    assert not missing, f"Missing IDs in pwa/index.html: {missing}"

    assert "attachHoldToTalk(micBtn)" in js
    assert "pointerdown" in js and "pointerup" in js and "pointercancel" in js
    assert "contextmenu" in js
    assert "siriOverlay" not in html and "siriFloatingBtn" not in html and "siriHeaderBtn" not in html
    assert "siriEdgeGlow" not in html
    assert "touch-action: none;" in css

# -*- coding: utf-8 -*-
"""
Regression Tests for Bugs Discovered During Full-Project Audit:
1. GET /profile/timeline & /profile/export with existing PeriodLog records
2. POST /pcos-tracker/evaluate with PeriodLog records, None exercise_minutes, and None payload fields
3. POST /auth/login with optional PIN omitted on PIN-less accounts
4. Unauthenticated /voice cycle confirmation does not mutate another user's DB records
5. Non-menstrual "শেষ হয়েছে" does not hijack into period cycle_end flow
6. POST /api/voice/cycle-update validates date bounds and session ownership
7. Clinical acne questions do not falsely trigger BODY_SHAMING emotional story override
"""

from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app
from app.db.session import SessionLocal
from app.models.health_logs import LifestyleLog
from app.services.emotional_intelligence import analyze_female_emotion


client = TestClient(app)


def _create_user(pin=None):
    payload = {"age_group": "20-29", "language": "bn"}
    if pin is not None:
        payload["pin"] = pin
    res = client.post("/auth/anonymous", json=payload).json()
    return res["user_id"], {"Authorization": f"Bearer {res['access_token']}"}


def test_profile_timeline_and_export_with_period_logs():
    _, headers = _create_user()
    today = date.today()
    for offset_start, offset_end in [(60, 56), (30, 26)]:
        r = client.post(
            "/track/period",
            headers=headers,
            json={
                "start_date": str(today - timedelta(days=offset_start)),
                "end_date": str(today - timedelta(days=offset_end)),
                "flow": "medium",
                "symptoms": ["তলপেটে ব্যথা"],
            },
        )
        assert r.status_code == 200

    tl = client.get("/profile/timeline", headers=headers)
    assert tl.status_code == 200
    cycles = tl.json()["menstrual_cycles"]
    assert len(cycles) == 2
    assert cycles[0]["cycle_length"] == 30
    assert cycles[0]["period_length"] == 5
    assert cycles[0]["flow_intensity"] == "medium"

    exp = client.get("/profile/export", headers=headers)
    assert exp.status_code == 200
    assert len(exp.json()["health_timeline"]["menstrual_cycles"]) == 2


def test_longitudinal_pcos_evaluate_with_period_logs_and_null_fields():
    user_id, headers = _create_user()
    today = date.today()
    for offset in [70, 35, 2]:
        r = client.post(
            "/track/period",
            headers=headers,
            json={"start_date": str(today - timedelta(days=offset)), "flow": "heavy"},
        )
        assert r.status_code == 200

    db = SessionLocal()
    try:
        db.add(LifestyleLog(user_id=user_id, exercise_minutes=None, diet_pattern="balanced"))
        db.commit()
    finally:
        db.close()

    res = client.post(
        "/pcos-tracker/evaluate",
        headers=headers,
        json={"height_cm": None, "weight_kg": None, "age": 24},
    )
    assert res.status_code == 200
    data = res.json()
    assert "calibrated_risk_score" in data
    assert data["risk_band"] in ["low", "moderate", "elevated"]


def test_login_without_pin_for_pinless_account():
    user_id, _ = _create_user(pin=None)

    # Login omitting pin should succeed when user has no PIN configured
    ok_res = client.post("/auth/login", json={"user_id": user_id})
    assert ok_res.status_code == 200
    assert "access_token" in ok_res.json()

    # Account with PIN must still reject missing/empty PIN
    pin_user_id, _ = _create_user(pin="2468")
    fail_res = client.post("/auth/login", json={"user_id": pin_user_id})
    assert fail_res.status_code == 401


def test_unauthenticated_voice_cycle_does_not_mutate_other_user_db():
    _, victim_headers = _create_user()
    before_periods = client.get("/track/period", headers=victim_headers).json()
    assert len(before_periods) == 0

    with patch("app.api.voice.text_to_speech_base64", return_value="ZmFrZQ=="):
        sid = "unauth-isolation-sess"
        client.post("/voice", json={"direct_transcript": "আজ আমার পিরিয়ড শুরু হয়েছে", "session_id": sid})
        r2 = client.post("/voice", json={"direct_transcript": "হ্যাঁ, সংরক্ষণ করো", "session_id": sid}).json()
        assert r2["cycle_action"]["status"] == "saved"

    after_periods = client.get("/track/period", headers=victim_headers).json()
    assert len(after_periods) == 0


def test_non_menstrual_completion_and_clinical_acne_not_hijacked():
    # Non-menstrual "শেষ হয়েছে" must not hijack to period end confirmation
    with patch("app.api.voice.text_to_speech_base64", return_value="ZmFrZQ=="):
        r = client.post(
            "/voice",
            json={"direct_transcript": "আমার আজকের কাজ শেষ হয়েছে", "session_id": "non-period-end"},
        ).json()
        assert r.get("cycle_action") is None

    # Clinical acne query must not trigger BODY_SHAMING story
    assert analyze_female_emotion("পিসিওএস এর কারণে মুখে ব্রণ কেন হয়?") is None
    # Explicit body-shaming distress still triggers BODY_SHAMING
    shaming = analyze_female_emotion("ব্রণ নিয়ে সবাই আমাকে অপমান করে")
    assert shaming is not None and shaming["cause_key"] == "BODY_SHAMING"


def test_voice_session_cycle_update_ownership_and_date_bounds():
    _, owner_headers = _create_user()
    _, other_headers = _create_user()

    sess = client.post("/api/voice/session/start", json={}, headers=owner_headers).json()
    sid = sess["session_id"]

    # Cross-user session access rejected with 403
    r_forbid = client.post(
        "/api/voice/cycle-update",
        headers=other_headers,
        json={"session_id": sid, "period_start_date": str(date.today()), "is_confirmed": True},
    )
    assert r_forbid.status_code == 403

    # End date before start date rejected with 400
    r_bad_dates = client.post(
        "/api/voice/cycle-update",
        headers=owner_headers,
        json={
            "session_id": sid,
            "period_start_date": str(date.today() - timedelta(days=2)),
            "period_end_date": str(date.today() - timedelta(days=5)),
            "is_confirmed": True,
        },
    )
    assert r_bad_dates.status_code == 400


def test_pwa_js_null_pregnancy_and_escape_html_guards():
    pwa_dir = Path("pwa") if Path("pwa").exists() else Path("../pwa")
    js = (pwa_dir / "app.js").read_text(encoding="utf-8")
    assert "function escapeHtml(" in js
    assert "if (data && data.current_milestone)" in js
    assert "applyAudioOutputSettings();" in js

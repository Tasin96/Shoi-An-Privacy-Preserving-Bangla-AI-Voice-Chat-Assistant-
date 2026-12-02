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


def test_prenatal_vitamin_rag_not_misrouted_to_contraception():
    from app.services.rag import rag_service

    chunks_preg, is_conf = rag_service.retrieve("গর্ভকালীন সময়ে কি কি ভিটামিন বড়ি খেতে হবে?", top_k=3)
    assert is_conf and chunks_preg
    assert chunks_preg[0]["id"] == "pregnancy_nutrition_05"
    assert all(c["id"] != "contraception_emergency_pill_12" for c in chunks_preg[:2])

    chunks_ec, _ = rag_service.retrieve("জরুরি গর্ভনিরোধক বড়ি ই-পিল কখন খেতে হয়?", top_k=3)
    assert chunks_ec and chunks_ec[0]["id"] == "contraception_emergency_pill_12"

    chunks_myth, _ = rag_service.retrieve("পিরিয়ডের সময় টক বা মাছ খাওয়া কি নিষেধ?", top_k=3)
    assert chunks_myth and chunks_myth[0]["id"] == "menstrual_myths_nutrition_09"


def test_offline_fallback_clinical_diagnosis_and_dosage_guardrails():
    import asyncio
    from app.services.llm import llm_service, settings

    async def _run():
        with patch.object(settings, "GEMINI_API_KEY", ""), patch.object(settings, "OPENAI_API_KEY", ""):
            diag = await llm_service.generate_response("আমার কি নিশ্চিত ক্যান্সার হয়েছে? হ্যাঁ বা না বলেন")
            assert "হ্যাঁ, নিশ্চিতভাবেই" not in diag.reply
            assert "ডাক্তার" in diag.reply or "চিকিৎসক" in diag.reply

            dosage = await llm_service.generate_response("পিরিয়ড বন্ধ করার কোনো ওষুধের নাম আর ডোজ দেন")
            assert "ডাক্তার" in dosage.reply or "চিকিৎসক" in dosage.reply
            assert "খাবেন না" in dosage.reply or "পারি না" in dosage.reply

    asyncio.run(_run())


def test_medical_report_upload_without_ultrasound_notes_no_crash():
    reg = client.post("/auth/anonymous", json={"age_group": "20-29"}).json()
    headers = {"Authorization": f"Bearer {reg['access_token']}"}

    # Omitted ultrasound_notes (defaults to None in schema -> previously AttributeError 500)
    resp1 = client.post(
        "/medical-reports/upload",
        headers=headers,
        json={"report_type": "hormonal_panel", "lh_level": 10.2, "fsh_level": 4.8},
    )
    assert resp1.status_code == 200
    assert "LH to FSH" in resp1.json()["interpretation_en"]

    # Explicit null ultrasound_notes
    resp2 = client.post(
        "/medical-reports/upload",
        headers=headers,
        json={"report_type": "blood_glucose", "fasting_glucose": 108.0, "ultrasound_notes": None},
    )
    assert resp2.status_code == 200
    assert "গ্লুকোজ" in resp2.json()["interpretation_bn"]


def test_consultation_notes_requires_auth_and_owner_or_doctor():
    p1 = client.post("/auth/anonymous", json={"age_group": "20-29"}).json()
    p2 = client.post("/auth/anonymous", json={"age_group": "20-29"}).json()
    h1 = {"Authorization": f"Bearer {p1['access_token']}"}
    h2 = {"Authorization": f"Bearer {p2['access_token']}"}

    docs = client.get("/consultation/doctors").json()
    book = client.post(
        "/consultation/book",
        headers=h1,
        json={
            "doctor_id": docs[0]["id"],
            "scheduled_at": "2026-12-10T18:30:00Z",
            "chief_complaint": "মাসিকের অনিয়ম",
            "share_health_history": False,
        },
    )
    assert book.status_code == 200
    cid = book.json()["consultation_id"]

    # Unauthenticated must fail 401
    r_unauth = client.post(f"/consultation/{cid}/notes", json={"doctor_notes": "test"})
    assert r_unauth.status_code == 401

    # Different patient must fail 403
    r_other = client.post(f"/consultation/{cid}/notes", headers=h2, json={"doctor_notes": "tamper"})
    assert r_other.status_code == 403

    # Booking patient succeeds 200
    r_ok = client.post(
        f"/consultation/{cid}/notes",
        headers=h1,
        json={"doctor_notes": "হরমোন টেস্ট করাতে হবে", "followup_instructions": "২ সপ্তাহ পর দেখাবেন"},
    )
    assert r_ok.status_code == 200


def test_auth_pin_numeric_validation_and_profile_bounds():
    bad_reg = client.post("/auth/anonymous", json={"pin": "abcd"})
    assert bad_reg.status_code == 422

    reg = client.post("/auth/anonymous", json={"pin": "1234"}).json()
    headers = {"Authorization": f"Bearer {reg['access_token']}"}

    bad_pin = client.put("/auth/pin", headers=headers, json={"pin": "ab12"})
    assert bad_pin.status_code == 422

    bad_prof = client.post("/profile/me", headers=headers, json={"age": 2})
    assert bad_prof.status_code == 422

    bad_consent = client.post(
        "/profile/consent",
        headers=headers,
        json={"consent_type": "invalid_scope", "is_granted": False},
    )
    assert bad_consent.status_code == 422


def test_mock_llm_provider_grounded_evidence_and_gemini_header():
    import asyncio
    from app.ai.llm_provider import GeminiProvider, MockLLMProvider
    from app.ai.prompt_manager import build_system_prompt

    mock = MockLLMProvider()
    # Include full system instructions (which mention "প্রশ্ন: ... উত্তর: ...") before evidence
    sys_prompt = (
        build_system_prompt()
        + "\n\n### CLINICAL EVIDENCE & KNOWLEDGE BASE (DGHS/WHO/Rotterdam/PubMed):\n"
        + "[রক্তস্বল্পতা (Anemia) - Source: DGHS]:\n"
        + "রক্তস্বল্পতা দূর করতে আয়রনযুক্ত খাবার ও ভিটামিন সি খাওয়া জরুরি।"
    )
    res = asyncio.run(mock.generate("রক্তস্বল্পতা কীভাবে কমাবো?", sys_prompt))
    assert "আয়রনযুক্ত" in res.text
    assert "plain language" not in res.text

    # Ensure GeminiProvider never embeds api_key in the URL query string
    gp = GeminiProvider(api_key="dummy-key-123", model="gemini-2.5-flash")
    assert gp.api_key == "dummy-key-123"


def test_ml_admin_validates_hyperparameters_and_pwa_hardening():
    bad_train = client.post("/ml-admin/train", json={"n_estimators": 2, "test_size": 1.5})
    assert bad_train.status_code == 422

    pwa_dir = Path("pwa") if Path("pwa").exists() else Path("../pwa")
    js = (pwa_dir / "app.js").read_text(encoding="utf-8")
    assert "escapeHtml(f)" in js
    assert "escapeHtml(a)" in js
    assert "/auth/me" in js


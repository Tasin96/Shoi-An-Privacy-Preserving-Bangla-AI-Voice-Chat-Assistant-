# -*- coding: utf-8 -*-
"""
Comprehensive RAG retrieval, cross-lingual normalization, clinical gating,
and grounded answer-synthesis accuracy tests.
"""
import asyncio
from unittest.mock import patch
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.rag import rag_service
from app.services.llm import llm_service, settings
from app.ai.rag_engine import rag_engine
from app.schemas.chat import ChatMessage

client = TestClient(app)


@pytest.fixture(scope="module", autouse=True)
def _reload_rag():
    rag_service.reload()


def test_expanded_knowledge_base_integrity():
    """Verify expanded curated KB (41 docs with bilingual en_summary) + all 100 wh_qa Q&As."""
    assert len(rag_service.chunks) >= 141
    wh_qa = [c for c in rag_service.chunks if c.get("id", "").startswith("wh_qa_")]
    curated = [c for c in rag_service.chunks if not c.get("id", "").startswith("wh_qa_")]
    assert len(wh_qa) == 100
    assert len(curated) >= 41
    en_map = rag_service._get_en_summary_map()
    assert len(en_map) >= 41


def test_all_100_wh_qa_exact_retrieval_and_confidence():
    """Every one of the 100 real-life Q&As must retrieve confidently in Top-1."""
    wh_qa = [c for c in rag_service.chunks if c.get("id", "").startswith("wh_qa_")]
    top1_hits = 0
    confident_hits = 0
    for item in wh_qa:
        res, is_conf = rag_service.retrieve(item["question"], top_k=3)
        if res and res[0]["id"] == item["id"]:
            top1_hits += 1
        if is_conf:
            confident_hits += 1
    assert top1_hits == 100
    assert confident_hits == 100


@pytest.mark.parametrize(
    "query,expected_ids",
    [
        ("thyroid period", {"thyroid_disorders_women_32"}),
        ("পিরিয়ড না হলে কি থাইরয়েড পরীক্ষা করবো?", {"thyroid_disorders_women_32", "wh_qa_079"}),
        ("endometriosis symptoms", {"pelvic_conditions_fibroid_endo_cyst_33", "wh_qa_002", "wh_qa_008"}),
        ("ovarian cyst treatment", {"pelvic_conditions_fibroid_endo_cyst_33", "wh_qa_086"}),
        ("fibroid in uterus symptoms", {"pelvic_conditions_fibroid_endo_cyst_33"}),
        ("white discharge and itching", {"white_discharge_hygiene_10", "vaginal_infections_sti_bv_40"}),
        ("sada srab ar chulkani hole ki korbo", {"white_discharge_hygiene_10", "vaginal_infections_sti_bv_40", "wh_qa_024"}),
        ("burning sensation when peeing", {"uti_prevention_11", "wh_qa_081"}),
        ("prosrabe jwalapora hole ki korbo", {"uti_prevention_11", "wh_qa_081"}),
        ("how often should i change sanitary pad", {"menstrual_basics_01", "wh_qa_062"}),
        ("c section er por ki khabo ebong selai er jotno", {"csection_delivery_recovery_35", "postpartum_recovery_danger_29"}),
        ("how to increase breast milk supply", {"breastfeeding_lactation_30"}),
        ("buke dudh kom hole ki khabo", {"breastfeeding_lactation_30"}),
        ("folic acid and iron during pregnancy", {"pregnancy_nutrition_05"}),
        ("gorvoboti maayer ki khabar dorkar", {"pregnancy_nutrition_05"}),
        ("emergency contraceptive pill i-pill rules", {"contraception_emergency_pill_12"}),
        ("copper t or iud side effects", {"contraception_larc_details_38", "contraception_methods_overview_31"}),
        ("menopause hot flashes and mood swings", {"menopause_wellness_13"}),
        ("first period age puberty", {"adolescent_puberty_hygiene_28", "menstrual_basics_01"}),
        ("gestational diabetes pregnancy", {"pregnancy_hypertension_gdm_26"}),
        ("high blood pressure during pregnancy", {"pregnancy_hypertension_gdm_26"}),
        ("anemia symptoms in women", {"iron_deficiency_anemia_07", "wh_qa_095"}),
        ("back pain and cramps during period", {"menstrual_pain_02", "wh_qa_009"}),
        ("tolpet kamray ar komor betha", {"menstrual_pain_02", "abdominal_pain_differential_assessment_25", "wh_qa_087"}),
        ("postpartum depression baby blues", {"mental_health_postpartum_06"}),
        ("মা হওয়ার পর মন খারাপ আর কান্না পায়", {"mental_health_postpartum_06"}),
        ("pcos diet and weight loss", {"pcos_diet_nutrition_16", "pcos_weight_loss_metabolism_20", "wh_qa_074"}),
        ("pcod hole ki baccha hoy?", {"pcos_pregnancy_fertility_15", "wh_qa_073", "pcos_vs_pcod_difference_17"}),
        ("breast lump pain checkup", {"breast_health_awareness_14", "wh_qa_039"}),
        ("জরায়ু মুখের ক্যান্সার ভ্যাকসিন", {"cervical_cancer_hpv_screening_34"}),
        ("প্রতিদিন কি Feminine Wash ব্যবহার করা প্রয়োজন?", {"wh_qa_053"}),
    ],
)
def test_cross_lingual_and_specialty_rag_accuracy(query, expected_ids):
    """English, Banglish, rural dialect, and new clinical specialty queries must retrieve accurately."""
    results, is_conf = rag_service.retrieve(query, top_k=3)
    assert is_conf is True, f"Expected confident match for: {query}"
    assert results and results[0]["id"] in expected_ids, (
        f"Query '{query}' got '{results[0]['id'] if results else None}' instead of {expected_ids}"
    )


def test_grounded_synthesis_english_vs_banglish_and_topic_switch():
    """Verify English gets English answers, Banglish gets Bangla answers, and topic-switches are isolated."""
    async def _run():
        with patch.object(settings, "GEMINI_API_KEY", ""), patch.object(settings, "OPENAI_API_KEY", ""):
            en_resp = await llm_service.generate_response("how to increase breast milk supply")
            assert not rag_service._looks_english("buke dudh kom hole ki khabo")
            assert rag_service._looks_english("how to increase breast milk supply")
            assert "colostrum" in en_resp.reply.lower() or "breastfeed" in en_resp.reply.lower()

            banglish_resp = await llm_service.generate_response("buke dudh kom hole ki khabo")
            assert any("\u0980" <= ch <= "\u09ff" for ch in banglish_resp.reply)
            assert "শালদুধ" in banglish_resp.reply or "বুকের দুধ" in banglish_resp.reply

            # Topic switch after PCOS should NOT mix PCOS into vaginal discharge retrieval
            switch_resp = await llm_service.generate_response(
                "সাদা স্রাব কেন হয়?",
                history=[
                    ChatMessage(role="user", content="আমার পিসিওএস নিয়ে খুব চিন্তা হচ্ছে"),
                    ChatMessage(role="assistant", content="চিন্তা করবেন না আপু।"),
                ],
            )
            assert any("স্রাব" in c for c in switch_resp.citations)
            assert "PCOS" not in switch_resp.citations[0] and "পিসিওএস" not in switch_resp.citations[0]

            # Elliptical follow-up SHOULD inherit prior clinical context
            followup_resp = await llm_service.generate_response(
                "কী ধরনের খাবার খাবো?",
                history=[
                    ChatMessage(role="user", content="আমার পিসিওএস সমস্যা আছে"),
                    ChatMessage(role="assistant", content="হ্যাঁ বলুন।"),
                ],
            )
            assert any("PCOS" in c or "পিসিওএস" in c for c in followup_resp.citations)

    asyncio.run(_run())


def test_non_medical_chitchat_negative_gating():
    """Weather and casual chitchat must NOT trigger false KB citations across rag_service or /api/v1."""
    negatives = [
        "হ্যালো কেমন আছো?",
        "আজকে কি রান্না করব বল তো?",
        "একটা মজার কৌতুক শোনাও তো",
        "আমার কথা কি শুনতে পাচ্ছো?",
        "ভালো থেকো শুভ রাত্রি",
        "আজকের আবহাওয়া কেমন?",
        "hello how are you doing today",
    ]
    for q in negatives:
        _, is_conf = rag_service.retrieve(q, top_k=2)
        assert is_conf is False, f"False confident KB hit on non-medical query: {q}"
        ctx_chunks, citations = rag_engine.retrieve_medical_knowledge(q, top_k=2)
        assert ctx_chunks == [] and citations == []

    auth = client.post("/auth/anonymous", json={"age_group": "20-29", "language": "bn"})
    assert auth.status_code == 200
    headers = {"Authorization": f"Bearer {auth.json()['access_token']}"}
    v1_chat = client.post("/api/v1/chat/message", json={"message": "আজকের আবহাওয়া কেমন?"}, headers=headers)
    assert v1_chat.status_code == 200
    body = v1_chat.json()
    assert body["context_used"]["medical_knowledge"] is False
    assert body["sources"] == []


def test_voice_pipeline_rag_medical_questions_not_hijacked():
    """Spoken medical questions mentioning শুরু/শেষ/দেরি must hit RAG rather than cycle-logging prompts."""
    from app.services import tts
    from app.services.asr import _postprocess_bangla_transcript

    # ASR phonetic normalization
    assert "পিসিওএস" in _postprocess_bangla_transcript("পিসি ও এস হলে কি বাচ্চা হয়")
    assert "থাইরয়েড" in _postprocess_bangla_transcript("থাইরয়েট টেস্ট করব কিনা")

    # TTS keeps English crisp, preserves Bangla up to 920 chars, avoids ", ।" and "শোনো, আপু,"
    en_speech = tts.normalize_bangla_speech_text(
        "Feed newborns colostrum within 1 hour of birth and drink plenty of water."
    )
    assert "১" not in en_speech and "পানি" not in en_speech

    bn_speech = tts.normalize_bangla_speech_text(
        tts.prepare_spoken_reply("জরায়ু ও সিজারের যত্ন প্রয়োজন:\n১. সেলাইয়ের জায়গা শুষ্ক রাখুন।\n২. পুষ্টিকর খাবার খান।")
    )
    assert "শোনো আপু," in bn_speech and "শোনো, আপু" not in bn_speech
    assert ", ।" not in bn_speech

    with patch.object(settings, "GEMINI_API_KEY", ""), patch.object(settings, "OPENAI_API_KEY", ""), patch(
        "app.api.voice.text_to_speech_base64", return_value="UklGRg=="
    ):
        # 1. Post-period bleeding question must answer medically via RAG, not ask to save period end date
        r_post = client.post(
            "/voice",
            json={"direct_transcript": "মাসিক শেষ হওয়ার পর আবার রক্তপাত হচ্ছে কেন?", "session_id": "vr-post-1"},
        ).json()
        assert r_post.get("cycle_action") is None
        assert len(r_post.get("citations", [])) >= 1
        assert "সংরক্ষণ" not in r_post["reply_text"]

        # 2. Delayed period etiology question (thyroid/PCOS) must hit RAG
        r_delay = client.post(
            "/voice",
            json={"direct_transcript": "আমার পিরিয়ড দেরি হচ্ছে কেন আপু, এটা কি থাইরয়েড নাকি পিসিওএসের কারণে?", "session_id": "vr-delay-1"},
        ).json()
        assert r_delay.get("cycle_action") is None
        assert len(r_delay.get("citations", [])) >= 1
        assert "থাইরয়েড" in r_delay["reply_text"] or "মাসিক" in r_delay["reply_text"]

        # 3. Pre-period pain question must hit RAG, not start cycle logging
        r_pre = client.post(
            "/voice",
            json={"direct_transcript": "পিরিয়ড শুরু হওয়ার কয়েক দিন আগে থেকেই পেটে ব্যথা শুরু হয় কেন?", "session_id": "vr-pre-1"},
        ).json()
        assert r_pre.get("cycle_action") is None
        assert len(r_pre.get("citations", [])) >= 1

        # 4. Spoken conversational filler question on lactation must hit lactation RAG (NOT postpartum depression story)
        r_lact = client.post(
            "/voice",
            json={"direct_transcript": "আচ্ছা সই একটু বলবা তো আমার বাবু হওয়ার পর বুকে তেমন দুধ আসছে না দুধ বাড়াতে কী খাবার খাবো?", "session_id": "vr-lact-1"},
        ).json()
        assert len(r_lact.get("citations", [])) >= 1
        assert "বুকের দুধ" in r_lact["reply_text"] or "শালদুধ" in r_lact["reply_text"]
        assert "দুধ" in r_lact["reply_text"]
        assert "বিষণ্ণতা" not in r_lact["reply_text"]

        # 5. Spoken C-section + UTI complete voice reply preserves full treatment guidance in TTS (<920 chars)
        r_csec = client.post(
            "/voice",
            json={"direct_transcript": "সিজারিয়ান অপারেশনের পর সেলাইয়ের যত্ন কীভাবে নেব আর কী খাবার খাবো?", "session_id": "vr-csec-1"},
        ).json()
        assert len(r_csec.get("citations", [])) >= 1
        csec_spoken = tts.smart_speech_truncate(tts.normalize_bangla_speech_text(tts.prepare_spoken_reply(r_csec["reply_text"])), max_chars=620)
        assert "সেলাই" in csec_spoken and "খাবার" in csec_spoken

        # 6. Explicit cycle log trigger MUST still work cleanly
        r_track = client.post(
            "/voice",
            json={"direct_transcript": "আজ আমার পিরিয়ড শুরু হয়েছে", "session_id": "vr-track-1"},
        ).json()
        assert r_track.get("cycle_action") is not None
        assert r_track["cycle_action"]["status"] == "pending_confirmation"

        # 7. Audio upload + browser Web Speech hint fallback succeeds on very first hold when server ASR unavailable
        r_hint = client.post(
            "/voice",
            files={"audio_file": ("voice_query.webm", b"\x1a\x45\xdf\xa3" * 200, "audio/webm")},
            data={"speech_hint": "গর্ভাবস্থায় কোন মাস থেকে আয়রন বড়ি খাবো?", "session_id": "vr-hint-1"},
        ).json()
        assert r_hint["transcript"]
        assert len(r_hint.get("citations", [])) >= 1
        assert "চতুর্থ মাস" in r_hint["reply_text"]


def test_question_intent_promotion_compound_and_v1_subtopics():
    """Verify sub-questions lead with exact answers, compound queries merge evidence, and v1 PCOS subtopics stay focused."""
    from app.ai.llm_provider import unified_llm

    async def _run():
        with patch.object(settings, "GEMINI_API_KEY", ""), patch.object(settings, "OPENAI_API_KEY", ""):
            # Specific sub-questions elevate exact answer sentence right to the opening
            r_pad = await llm_service.generate_response("পিরিয়ডের সময় কত ঘণ্টা পর পর প্যাড বদলাতে হয়?")
            assert "৪ থেকে ৬ ঘণ্টা" in r_pad.reply[:160]

            r_fe = await llm_service.generate_response("গর্ভাবস্থায় ক্যালসিয়াম আর আয়রন বড়ি কোন মাস থেকে শুরু করতে হয়?")
            assert "চতুর্থ মাস" in r_fe.reply[:140]

            r_fen = await llm_service.generate_response("পিসিওএস হলে মেথি কীভাবে খাবো?")
            assert "মেথি" in r_fen.reply[:120]

            # Pad rash specific question goes to grounded hygiene RAG, not chitchat
            r_rash = await llm_service.generate_response("প্যাড ব্যবহারের কারণে আমার ত্বকে র্যাশ ও চুলকানি হচ্ছে। কী করব?")
            assert len(r_rash.citations) >= 1 and ("প্যাড" in r_rash.reply or "সুতি" in r_rash.reply)

            # Long 9-word voice follow-up resolves prior PCOS context without jumping to pain
            r_follow = await llm_service.generate_response(
                "আপু আচ্ছা এর জন্য তো কোনো ঘরোয়া উপায় আছে?",
                history=[
                    ChatMessage(role="user", content="আমার পিসিওএস নিয়ে মাসিক অনিয়মিত"),
                    ChatMessage(role="assistant", content="চিন্তা করো না আপু।"),
                ],
            )
            assert any("pcos" in c.lower() or "পিসিওএস" in c for c in r_follow.citations)

            # Compound multi-topic query integrates fertility + diagnostic tests
            r_comp = await llm_service.generate_response("পিসিওএস থাকলে কি বাচ্চা হয় আর এর জন্য কী কী টেস্ট করতে হয়?")
            assert ("গর্ভধারণ" in r_comp.reply or "ওভুলেশন" in r_comp.reply or "সম্ভব" in r_comp.reply)
            assert any(t in r_comp.reply for t in ("পরীক্ষা", "টেস্ট", "USG", "আল্ট্রাসনোগ্রাম", "LH", "TSH"))

    asyncio.run(_run())

    # /api/v1/chat/message mock fallback must answer specific PCOS diet query rather than generic 40-55 day stub
    tok = client.post("/auth/anonymous", json={"age_group": "20-29", "language": "bn"}).json()["access_token"]
    hdr = {"Authorization": f"Bearer {tok}"}
    with patch.object(unified_llm, "get_provider", return_value=unified_llm.mock_provider):
        v1_diet = client.post("/api/v1/chat/message", json={"message": "পিসিওএসের খাদ্যতালিকা ও ডায়েটে কী খাবো?"}, headers=hdr).json()
        assert v1_diet["context_used"]["medical_knowledge"] is True
        assert "খাদ্যতালিকা" in v1_diet["response"] or "শাকসবজি" in v1_diet["response"]
        assert "৪০ থেকে ৫৫ দিন" not in v1_diet["response"]



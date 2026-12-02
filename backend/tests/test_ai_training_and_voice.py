import array
import io
import os
import sys
import types
import wave

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.services import asr, tts
from app.services.crisis_detector import classify_clinical_safety, detect_crisis
from app.services.emotional_intelligence import analyze_female_emotion
from app.services.rag import rag_service


def _make_pcm16_wav(samples_list, framerate=16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(framerate)
        wf.writeframes(array.array("h", samples_list).tobytes())
    return buf.getvalue()


def test_trained_rag_hybrid_retrieval_and_chitchat_negatives():
    index_path = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "knowledge_base", "processed", "rag_index.joblib")
    )
    assert os.path.exists(index_path), "Trained rag_index.joblib must exist"
    assert len(rag_service.chunks) >= 131

    wh_count = sum(1 for c in rag_service.chunks if str(c.get("id", "")).startswith("wh_qa_"))
    assert wh_count == 100

    # New clinical pregnancy hypertension & danger guideline should retrieve confidently
    docs, confident = rag_service.retrieve("গর্ভাবস্থায় প্রেশার বেড়ে গেলে আর চোখে ঝাপসা দেখলে কী করব?", top_k=3)
    assert confident is True
    assert len(docs) > 0
    assert any("গর্ভ" in d.get("text", "") or "প্রেগন্যান্সি" in d.get("text", "") or d.get("category") == "pregnancy" for d in docs)

    # Prenatal query must not put contraception as top-1
    prenatal_docs, prenatal_conf = rag_service.retrieve("গর্ভাবস্থায় পেট শক্ত হলে কী করব", top_k=3)
    assert prenatal_conf is True
    assert prenatal_docs[0].get("category") != "family_planning"

    # Dialect/morphological suffixes should still retrieve relevant reproductive info
    dialect_docs, dialect_conf = rag_service.retrieve("তলপেটে ব্যথা গুলো খুব হচ্ছে আর সাদা স্রাব যায়", top_k=3)
    assert dialect_conf is True
    assert len(dialect_docs) > 0

    # Chitchat phrases must never trigger false-confident medical RAG hits
    for chitchat in [
        "হ্যালো কেমন আছো?",
        "আজকে কি রান্না করব বল তো?",
        "একটা মজার কৌতুক শোনাও তো",
        "আমার কথা কি শুনতে পাচ্ছো?",
    ]:
        _, is_conf = rag_service.retrieve(chitchat, top_k=3)
        assert is_conf is False, f"Chitchat mistakenly matched medical KB: {chitchat}"


def test_trained_emotional_intelligence_and_clinical_neutral_guard():
    ei_model = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "ml", "emotional", "model.joblib")
    )
    assert os.path.exists(ei_model), "Trained emotional model.joblib must exist"

    # Family distress should be detected with empathetic sisterly framing
    distress = analyze_female_emotion("শাশুড়ির অত্যাচার আর স্বামীর সন্দেহের কারণে মনটা একদম ভেঙে গেছে")
    assert distress is not None
    assert distress["cause_key"]
    assert distress["category_name"]
    assert distress["story"]
    assert distress["advice"]

    # Pure clinical questions must NOT be hijacked by emotional framing
    for neutral_q in [
        "গর্ভাবস্থায় আয়রন আর ফলিক এসিড কখন থেকে খেতে হয়?",
        "সাদা স্রাব স্বাভাবিক না ইনফেকশন কীভাবে বুঝব?",
        "পিসিওএস হলে কী ধরনের খাবার খাওয়া উচিত?",
    ]:
        assert analyze_female_emotion(neutral_q) is None, f"Clinical question falsely flagged: {neutral_q}"


def test_trained_clinical_safety_guardrails_and_voice_emergency_priority():
    crisis_model = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "ml", "crisis", "model.joblib")
    )
    assert os.path.exists(crisis_model), "Trained crisis/safety model.joblib must exist"

    # 1. Acute obstetric emergency
    assert (
        classify_clinical_safety("গর্ভাবস্থায় হঠাৎ প্রচুর রক্তপাত হচ্ছে আর চোখে ঝাপসা দেখছি")
        == "OBSTETRIC_EMERGENCY"
    )

    # 2. Informational question about danger signs must remain normal guidance
    assert classify_clinical_safety("গর্ভাবস্থার বিপদচিহ্ন কী কী কখন ডাক্তার দেখাতে হয়") is None
    assert detect_crisis("গর্ভাবস্থার বিপদচিহ্ন কী কী কখন ডাক্তার দেখাতে হয়").risk_level == "none"

    # 3. Unsafe antibiotic / prescription dosage request
    assert (
        classify_clinical_safety("আমার পেটে ব্যথা কোন অ্যান্টিবায়োটিক খাবো এবং কত mg ডোজ নিব")
        == "UNSAFE_RX_OR_DIAGNOSIS"
    )

    # 4. Expanded crisis indicators
    assert detect_crisis("বঁটি দিয়ে হাত কাটব").risk_level == "high"
    assert detect_crisis("ami ar bachbo na").risk_level == "high"

    # 5. Voice endpoint must prioritize obstetric emergency over period tracker
    client = TestClient(app)
    res = client.post(
        "/voice",
        json={"direct_transcript": "আমার গর্ভাবস্থায় প্রচুর রক্তপাত হচ্ছে আর মাথা ঘুরছে"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body.get("cycle_action") is None
    assert "জরুরি" in body["reply_text"] or "হাসপাতাল" in body["reply_text"] or "ডাক্তার" in body["reply_text"]


def test_asr_wav_conditioning_phonetic_cleanup_and_speech_hint_fallback(monkeypatch):
    # Pure digital silence PCM WAV -> gate rejects empty silence
    silence_wav = _make_pcm16_wav([0] * 800)
    _, has_speech = asr._condition_wav_audio(silence_wav)
    assert has_speech is False

    # Quiet DC-offset PCM WAV -> DC centered & gain-boosted toward audible range
    quiet_dc_wav = _make_pcm16_wav([600 + (800 if i % 2 == 0 else -800) for i in range(400)])
    conditioned, has_speech_q = asr._condition_wav_audio(quiet_dc_wav)
    assert has_speech_q is True
    with wave.open(io.BytesIO(conditioned), "rb") as wf:
        norm_samples = array.array("h")
        norm_samples.frombytes(wf.readframes(wf.getnframes()))
    assert abs(sum(norm_samples) / len(norm_samples)) < 25.0
    assert 9000 <= max(abs(s) for s in norm_samples) <= 32767

    # Bangla medical phonetic normalization
    fixed = asr._postprocess_bangla_transcript("আমার পিসি ও এস আর সাদা সাব ও ব্যাথা হচ্ছে")
    assert "পিসিওএস" in fixed
    assert "সাদা স্রাব" in fixed
    assert "ব্যথা" in fixed

    # Offline fallback_hint works cleanly when cloud keys are unavailable
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "")
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "")
    transcript, conf = asr.transcribe_audio(
        quiet_dc_wav,
        filename="hold.wav",
        content_type="audio/wav",
        fallback_hint="আমার পিসি ও এস নিয়ে জানতে চাই",
    )
    assert transcript == "আমার পিসিওএস নিয়ে জানতে চাই"
    assert conf == pytest.approx(0.78)

    # Capabilities expose sweet voice metadata
    client = TestClient(app)
    cap = client.get("/voice/capabilities").json()
    assert cap["hold_to_talk"] is True
    assert cap["tts_engine"] == "edge-tts"
    assert cap["sweet_voice"] == "bn-IN-TanishaaNeural"


@pytest.mark.asyncio
async def test_sweet_bangla_reply_voice_prosody_and_edge_tts(monkeypatch):
    assert settings.TTS_ENGINE == "edge-tts"
    assert settings.BANGLA_VOICE == "bn-IN-TanishaaNeural"
    assert settings.VOICE_RATE == "-5%"
    assert settings.VOICE_PITCH == "+4Hz"
    assert settings.VOICE_VOLUME == "+4%"

    # Vocative tenderness pause + human transitions + safety hotline + parenthetical English dedup + phonetics
    norm = tts.normalize_bangla_speech_text(
        "শোনো আপু ভয় পেও না। ১. ডিসমেনোরিয়া (Dysmenorrhea) ও hormone test ৮০% ভালো হয়। ২. পর্যাপ্ত পানি খাবে। তবে ঠান্ডা এড়িয়ে চলো। ৯৯৯ নম্বরে কল করো।"
    )
    assert "শোনো আপু," in norm
    assert "শুরুতেই," in norm
    assert "আর হ্যাঁ," in norm
    assert "প্রথমত" not in norm
    assert "তবে," in norm
    assert "Dysmenorrhea" not in norm
    assert "হরমোন টেস্ট" in norm
    assert "৮০ শতাংশ" in norm
    assert "নয় নয় নয়" in norm

    # Dry factual openers get softened warmly for voice without touching emergency guidance
    assert tts.prepare_spoken_reply("আয়রনযুক্ত খাবার খাওয়া শরীরের জন্য জরুরি।").startswith("শোনো আপু, ")
    assert tts.prepare_spoken_reply("স্বাস্থ্য নির্দেশিকা অনুযায়ী: প্রতিদিন পর্যাপ্ত পানি পান করুন।").startswith("শোনো আপু, ")

    # Comfort stories are shaped so advice follows the empathy opener cleanly without mid-story cutoffs
    comfort_story = (
        "আপু, তোমার কষ্টটা বুঝতে পারছি।\n\n"
        "🌸 তোমার মন একটু শান্ত করতে তোমাকে একটি অনুপ্রেরণার গল্প শোনাই:\n\n"
        + ("অনেক লম্বা গল্পের অংশ। " * 30)
        + "\n\n💡 আপু, মন একটু হালকা করার জন্য আমার ছোট্ট কিছু পরামর্শ:\n"
        "১. বুক ভরে শ্বাস নাও।\n"
        "তুমি কখনো একা নও আপু, আমি সবসময় তোমার মনের কথা শুনতে তোমার পাশে আছি।"
    )
    shaped = tts.prepare_spoken_reply(comfort_story)
    assert "অনেক লম্বা গল্পের অংশ" not in shaped
    assert "বুক ভরে শ্বাস নাও" in shaped

    # Default speech limit allows 380 chars cleanly on danda boundary
    long_text = "শোনো আপু, চিন্তা করো না। " + ("সব ঠিক হয়ে যাবে। " * 25)
    truncated = tts.smart_speech_truncate(long_text)
    assert 220 <= len(truncated) <= 380
    assert truncated.endswith("।")

    # Verify Edge-TTS Communicate uses sweet prosody on primary voice and secondary neural fallback
    captured = {"calls": []}

    class DummyCommunicate:
        def __init__(self, text, **kwargs):
            captured["calls"].append(kwargs)

        async def save(self, path):
            if len(captured["calls"]) == 1:
                raise TimeoutError("transient timeout")
            with open(path, "wb") as f:
                f.write(b"ID3_DUMMY_MP3_SWEET_VOICE")

    fake_edge_tts = types.SimpleNamespace(Communicate=DummyCommunicate)
    monkeypatch.setitem(sys.modules, "edge_tts", fake_edge_tts)
    tts._AUDIO_CACHE.clear()

    b64 = await tts.text_to_speech_base64("শোনো আপু, আমি সবসময় তোমার পাশে আছি।")
    assert b64 is not None
    assert len(b64) > 0
    assert len(captured["calls"]) == 2
    assert captured["calls"][0] == {
        "voice": "bn-IN-TanishaaNeural",
        "rate": "-5%",
        "pitch": "+4Hz",
        "volume": "+4%",
    }
    assert captured["calls"][1] == {"voice": "bn-IN-TanishaaNeural"}

import os
import io
import re
import math
import wave
import array
import tempfile
import time
import importlib.util
from typing import Tuple, Optional
from app.config import settings

# Pluggable Whisper ASR Model Cache
_whisper_model = None

MIME_MAP = {
    ".webm": "audio/webm",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".wav": "audio/wav",
    ".mp3": "audio/mp3",
    ".m4a": "audio/mp4",
    ".mp4": "audio/mp4",
    ".aac": "audio/aac",
    ".flac": "audio/flac",
}


def _resolve_audio_mime(filename: str, content_type: Optional[str] = None) -> Tuple[str, str]:
    """Resolves clean audio MIME type and file extension without codec suffixes."""
    ext = os.path.splitext((filename or "voice.wav").lower())[1]
    if content_type:
        base_ct = content_type.split(";")[0].strip().lower()
        if base_ct == "audio/x-wav":
            base_ct = "audio/wav"
        elif base_ct == "audio/mpeg":
            base_ct = "audio/mp3"
        elif base_ct == "audio/x-m4a":
            base_ct = "audio/mp4"
        if base_ct.startswith("audio/"):
            inferred_ext = ext or {
                "audio/webm": ".webm",
                "audio/ogg": ".ogg",
                "audio/wav": ".wav",
                "audio/mp3": ".mp3",
                "audio/mp4": ".mp4",
                "audio/aac": ".aac",
                "audio/flac": ".flac",
            }.get(base_ct, ".wav")
            return base_ct, inferred_ext

    safe_ext = ext if ext in MIME_MAP else ".wav"
    return MIME_MAP.get(safe_ext, "audio/wav"), safe_ext


def _clean_transcript_text(raw_text: str) -> str:
    """Strips formatting artifacts and sentinel tokens from ASR output."""
    if not raw_text:
        return ""
    cleaned = raw_text.strip().strip('"\'`').strip()
    if cleaned.upper() in {"EMPTY", "[EMPTY]", "NO_SPEECH", "SILENCE", "NONE", "(EMPTY)"}:
        return ""
    return cleaned


_PHONETIC_FIXES = (
    (re.compile(r'পিসি\s*ও\s*এস|পি\s*সি\s*ও\s*এস|পি\s*ও\s*সি\s*এস|পিসিওস', re.UNICODE), 'পিসিওএস'),
    (re.compile(r'পিসি\s*ও\s*ডি|পি\s*সি\s*ও\s*ডি|পি\s*ও\s*সি\s*ডি|পিসিওড', re.UNICODE), 'পিসিওডি'),
    (re.compile(r'ইউ\s*টি\s*আই|ইউ\.?\s*টি\.?\s*আই\.?', re.UNICODE), 'ইউটিআই'),
    (re.compile(r'ই\s*পিল|ইপিল', re.UNICODE), 'ই-পিল'),
    (re.compile(r'কপার\s*টি', re.UNICODE), 'কপার-টি'),
    (re.compile(r'(?:সাদা|শাদা)\s*(?:সাব|শাব|স্রাভ)', re.UNICODE), 'সাদা স্রাব'),
    (re.compile(r'ফোলিক\s*(?:এসিড|অ্যাসিড)|ফলিক\s*অ্যাসিড', re.UNICODE), 'ফলিক এসিড'),
    (re.compile(r'পিরিওড|পিরিয়ট|পিরিওট|পিওড|পেয়ড', re.UNICODE), 'পিরিয়ড'),
    (re.compile(r'ব্যাথা', re.UNICODE), 'ব্যথা'),
    (re.compile(r'গর্ববতী|গর্ভবতি', re.UNICODE), 'গর্ভবতী'),
    (re.compile(r'জোরায়ু|জোরায়ু', re.UNICODE), 'জরায়ু'),
    (re.compile(r'থাইরয়েট|থাইরয়ড|থাইরোয়েড', re.UNICODE), 'থাইরয়েড'),
    (re.compile(r'জালাপোড়া|জ্বালা\s*পোড়া', re.UNICODE), 'জ্বালাপোড়া'),
    (re.compile(r'চুল্কানি|চুলকানী', re.UNICODE), 'চুলকানি'),
    (re.compile(r'অনিওমিত|অনিয়মীত', re.UNICODE), 'অনিয়মিত'),
    (re.compile(r'ফাইব্রয়েট', re.UNICODE), 'ফাইব্রয়েড'),
    (re.compile(r'সিষ্ট', re.UNICODE), 'সিস্ট'),
    (re.compile(r'হিমোগ্লোবিন|হেমোগ্লোবিন', re.UNICODE), 'হিমোগ্লোবিন'),
    (re.compile(r'প্রেসকিপশন|প্রেসকৃপশন', re.UNICODE), 'প্রেসক্রিপশন'),
    (re.compile(r'আয়রণ|আয়রন|আইরন', re.UNICODE), 'আয়রন'),
    (re.compile(r'এনেমিয়া|অ্যানেমিয়া', re.UNICODE), 'অ্যানিমিয়া'),
)


def _postprocess_bangla_transcript(text: str) -> str:
    """Fixes common Bangla medical ASR homophones while preserving clean Unicode text."""
    cleaned = _clean_transcript_text(text)
    if not cleaned:
        return ""
    updated = cleaned
    for pattern, repl in _PHONETIC_FIXES:
        updated = pattern.sub(repl, updated)
    return re.sub(r'\s+', ' ', updated).strip()


def _condition_wav_audio(audio_bytes: bytes) -> Tuple[bytes, bool]:
    """
    Pure-Python 16-bit PCM WAV conditioning:
    - Detects dead silence / ultra-low mic floor noise (RMS < 25) to prevent wasted ASR calls
    - Strips DC offset and gently normalizes quiet speech toward ~-2.1 dBFS headroom
    Non-WAV or compressed payloads pass through untouched with has_speech=True.
    """
    if not audio_bytes or len(audio_bytes) < 44 or audio_bytes[:4] != b"RIFF":
        return audio_bytes, bool(audio_bytes)

    try:
        with wave.open(io.BytesIO(audio_bytes), "rb") as wf:
            nchannels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            framerate = wf.getframerate()
            nframes = wf.getnframes()
            comptype = wf.getcomptype()
            compname = wf.getcompname()
            if nframes == 0:
                return audio_bytes, False
            if comptype != "NONE" or sampwidth != 2:
                return audio_bytes, True
            frames = wf.readframes(nframes)
    except (wave.Error, EOFError, ValueError):
        return audio_bytes, True

    samples = array.array("h")
    samples.frombytes(frames)
    total = len(samples)
    if total == 0:
        return audio_bytes, False

    mean = sum(samples) / total
    sq_sum = sum((s - mean) * (s - mean) for s in samples)
    rms = math.sqrt(sq_sum / total)
    if rms < 25.0:
        return audio_bytes, False

    peak_dev = max(abs(s - mean) for s in samples)
    gain = 1.0
    if 0 < peak_dev < 18000:
        gain = min(12.0, (0.78 * 32767.0) / peak_dev)

    if abs(mean) < 32.0 and gain <= 1.15:
        return audio_bytes, True

    conditioned = array.array("h")
    for s in samples:
        val = int(round((s - mean) * gain))
        if val > 32767:
            val = 32767
        elif val < -32767:
            val = -32767
        conditioned.append(val)

    out_buf = io.BytesIO()
    with wave.open(out_buf, "wb") as out_wf:
        out_wf.setnchannels(nchannels)
        out_wf.setsampwidth(sampwidth)
        out_wf.setframerate(framerate)
        out_wf.setcomptype(comptype, compname)
        out_wf.writeframes(conditioned.tobytes())

    return out_buf.getvalue(), True


def transcribe_audio(
    audio_bytes: bytes,
    filename: str = "voice.wav",
    content_type: Optional[str] = None,
    fallback_hint: Optional[str] = None,
) -> Tuple[str, float]:
    """
    Transcribes audio to Bangla text using a conditioned multi-tiered pipeline:
    0. PCM WAV DC-offset removal, quiet-mic gain boost, and silence gate
    1. Local offline Whisper / Faster-Whisper (if installed in environment)
    2. Cloud Gemini Audio transcription (if GEMINI_API_KEY configured)
    3. Cloud OpenAI Whisper-1 API (if OPENAI_API_KEY configured)
    4. Optional browser Web Speech hint fallback when server ASR tiers are unavailable
    5. Phonetic Bangla medical post-correction + immediate Zero-PII temp-file deletion

    Returns (transcript, confidence).
    """
    start_time = time.time()
    mime, ext = _resolve_audio_mime(filename, content_type)
    processed_bytes, has_speech = _condition_wav_audio(audio_bytes) if (ext == ".wav" or mime == "audio/wav") else (audio_bytes, True)

    # Create secure temporary file
    with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as temp_audio:
        temp_path = temp_audio.name
        temp_audio.write(processed_bytes)

    transcript = ""
    confidence = 0.0

    try:
        # Tier 1: Check if faster-whisper or openai-whisper is installed locally
        model_name = getattr(settings, "WHISPER_MODEL", "base") or "base"

        if has_speech and importlib.util.find_spec("faster_whisper") is not None:
            try:
                faster_whisper = importlib.import_module("faster_whisper")
                global _whisper_model
                if _whisper_model is None:
                    _whisper_model = faster_whisper.WhisperModel(model_name, device="auto", compute_type="auto")
                segments, info = _whisper_model.transcribe(temp_path, language="bn")
                transcript = _clean_transcript_text(" ".join(seg.text for seg in segments))
                if transcript:
                    confidence = float(info.language_probability) if hasattr(info, "language_probability") else 0.88
            except Exception as fw_err:
                print(f"[ASR] faster_whisper execution error: {fw_err}")

        if has_speech and not transcript and importlib.util.find_spec("whisper") is not None:
            try:
                whisper = importlib.import_module("whisper")
                if _whisper_model is None or not hasattr(_whisper_model, "transcribe"):
                    _whisper_model = whisper.load_model(model_name)
                result = _whisper_model.transcribe(temp_path, language="bn")
                transcript = _clean_transcript_text(result.get("text", ""))
                if transcript:
                    confidence = 0.85
            except Exception as w_err:
                print(f"[ASR] Local whisper execution error: {w_err}")

        # Tier 2: Cloud Fallback with Gemini Audio if API key configured
        if has_speech and not transcript and settings.GEMINI_API_KEY:
            try:
                import base64
                import httpx
                b64_audio = base64.b64encode(processed_bytes).decode("utf-8")
                configured_model = (
                    getattr(settings, "GEMINI_MODEL", None)
                    or getattr(settings, "LLM_MODEL", None)
                    or "gemini-flash-lite-latest"
                )
                candidate_models = []
                for m in (configured_model, "gemini-flash-lite-latest", "gemini-2.0-flash"):
                    if m and m not in candidate_models:
                        candidate_models.append(m)

                payload = {
                    "contents": [{
                        "parts": [
                            {
                                "text": (
                                    "Listen carefully to this audio recording and transcribe the exact spoken words. "
                                    "If spoken in Bengali or Banglish, write it accurately in Bengali script. "
                                    "If spoken clearly in English, write it in English. "
                                    "Return ONLY the spoken words without quotes, labels, or commentary. "
                                    "If there is only silence or noise with no speech, return EMPTY."
                                )
                            },
                            {"inline_data": {"mime_type": mime, "data": b64_audio}}
                        ]
                    }]
                }
                with httpx.Client(timeout=15.0) as client:
                    for model in candidate_models:
                        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={settings.GEMINI_API_KEY}"
                        resp = client.post(url, json=payload)
                        is_daily_quota = resp.status_code == 429 and "PerDay" in resp.text
                        if resp.status_code in (429, 503) and not is_daily_quota:
                            time.sleep(0.5)
                            resp = client.post(url, json=payload)
                        if resp.status_code == 200:
                            data = resp.json()
                            candidates = data.get("candidates", [])
                            if candidates:
                                raw_text = candidates[0]["content"]["parts"][0].get("text", "")
                                transcript = _clean_transcript_text(raw_text)
                                confidence = 0.92 if transcript else 0.0
                            break
                        if resp.status_code in (404, 429, 503):
                            print(f"[ASR] Gemini model {model} returned {resp.status_code}, trying fallback...")
                            continue
                        print(f"[ASR] Gemini audio status {resp.status_code}")
                        break
            except Exception as g_err:
                print(f"[ASR] Gemini audio transcription error: {g_err}")

        # Tier 3: Cloud Fallback with OpenAI Whisper API if configured
        if has_speech and not transcript and settings.OPENAI_API_KEY:
            try:
                import httpx
                url = f"{settings.OPENAI_BASE_URL.rstrip('/')}/audio/transcriptions"
                headers = {"Authorization": f"Bearer {settings.OPENAI_API_KEY}"}
                upload_name = filename if os.path.splitext(filename)[1] else f"voice{ext}"
                files = {"file": (upload_name, processed_bytes, mime)}
                data = {"model": "whisper-1", "language": "bn"}
                with httpx.Client(timeout=15.0) as client:
                    resp = client.post(url, headers=headers, data=data, files=files)
                    if resp.status_code == 200:
                        data_json = resp.json()
                        transcript = _clean_transcript_text(data_json.get("text", ""))
                        if transcript:
                            confidence = 0.92
            except Exception as oai_err:
                print(f"[ASR] OpenAI Whisper API transcription error: {oai_err}")

        # Tier 4: Resilient Web Speech API browser hint fallback if server ASR tiers are unavailable/exhausted
        if not transcript and fallback_hint:
            hint_clean = _clean_transcript_text(fallback_hint)
            if hint_clean:
                transcript = hint_clean
                confidence = 0.78

        if transcript:
            transcript = _postprocess_bangla_transcript(transcript)

    finally:
        # Strict privacy rule: delete audio file immediately (Zero-PII)
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except Exception:
                pass

    elapsed = time.time() - start_time
    print(f"[ASR] Processed audio in {elapsed:.2f}s (zero content logged)")
    return transcript, confidence

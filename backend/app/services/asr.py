import os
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


def transcribe_audio(
    audio_bytes: bytes,
    filename: str = "voice.wav",
    content_type: Optional[str] = None,
) -> Tuple[str, float]:
    """
    Transcribes audio to Bangla text using a multi-tiered pipeline:
    1. Local offline Whisper / Faster-Whisper (if installed in environment)
    2. Cloud Gemini Audio transcription (if GEMINI_API_KEY configured)
    3. Cloud OpenAI Whisper-1 API (if OPENAI_API_KEY configured)
    4. Safe fallback (asks user to repeat without inventing hallucinatory medical text)

    Immediately deletes the temporary audio file after processing to guarantee user privacy.
    Returns (transcript, confidence).
    """
    start_time = time.time()
    mime, ext = _resolve_audio_mime(filename, content_type)

    # Create secure temporary file
    with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as temp_audio:
        temp_path = temp_audio.name
        temp_audio.write(audio_bytes)

    transcript = ""
    confidence = 0.0

    try:
        # Tier 1: Check if faster-whisper or openai-whisper is installed locally
        model_name = getattr(settings, "WHISPER_MODEL", "base") or "base"

        if importlib.util.find_spec("faster_whisper") is not None:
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

        if not transcript and importlib.util.find_spec("whisper") is not None:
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
        if not transcript and settings.GEMINI_API_KEY:
            try:
                import base64
                import httpx
                b64_audio = base64.b64encode(audio_bytes).decode("utf-8")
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
                        if resp.status_code in (429, 503):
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
                        if resp.status_code == 404:
                            print(f"[ASR] Gemini model {model} returned 404, trying fallback...")
                            continue
                        print(f"[ASR] Gemini audio status {resp.status_code}")
                        break
            except Exception as g_err:
                print(f"[ASR] Gemini audio transcription error: {g_err}")

        # Tier 3: Cloud Fallback with OpenAI Whisper API if configured
        if not transcript and settings.OPENAI_API_KEY:
            try:
                import httpx
                url = f"{settings.OPENAI_BASE_URL.rstrip('/')}/audio/transcriptions"
                headers = {"Authorization": f"Bearer {settings.OPENAI_API_KEY}"}
                upload_name = filename if os.path.splitext(filename)[1] else f"voice{ext}"
                files = {"file": (upload_name, audio_bytes, mime)}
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

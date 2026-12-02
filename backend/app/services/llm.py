import os
import re
import asyncio
import httpx
from typing import List, Dict, Any, Optional
from app.config import settings
from app.services.rag import rag_service
from app.services.crisis_detector import detect_crisis, classify_clinical_safety
from app.services.chitchat import get_chitchat_response, is_medical_query, get_open_ended_companion_response
from app.services.emotional_intelligence import analyze_female_emotion, build_emotional_comfort_response
from app.schemas.chat import ChatMessage, ChatResponse

SYSTEM_PROMPT_PATH = os.path.join(
    os.path.dirname(__file__), "..", "..", "prompts", "system_bn.md"
)

# Reusable connection-pooled HTTP client scoped to the active event loop
_HTTPX_CLIENT: Optional[httpx.AsyncClient] = None
_HTTPX_LOOP: Optional[asyncio.AbstractEventLoop] = None

def get_httpx_client() -> httpx.AsyncClient:
    global _HTTPX_CLIENT, _HTTPX_LOOP
    try:
        running_loop = asyncio.get_running_loop()
    except RuntimeError:
        running_loop = None

    if _HTTPX_CLIENT is None or _HTTPX_CLIENT.is_closed or _HTTPX_LOOP is not running_loop:
        limits = httpx.Limits(max_keepalive_connections=15, max_connections=30)
        _HTTPX_CLIENT = httpx.AsyncClient(limits=limits, timeout=12.0)
        _HTTPX_LOOP = running_loop
    return _HTTPX_CLIENT

def get_system_prompt() -> str:
    if os.path.exists(SYSTEM_PROMPT_PATH):
        try:
            with open(SYSTEM_PROMPT_PATH, "r", encoding="utf-8") as f:
                return f.read()
        except Exception:
            pass
    return "You are Shoi, a warm, caring Bangla health assistant for women in rural Bangladesh."

class LLMService:
    def __init__(self):
        self.system_prompt = get_system_prompt()

    async def generate_response(
        self,
        message: str,
        history: Optional[List[ChatMessage]] = None
    ) -> ChatResponse:
        """
        Executes the multi-tiered pipeline:
        1. Layered safety check (crisis & self-harm detection)
        2. Conversational Intent & Greetings Check (Everyday natural Bangla talk)
        3. RAG retrieval over grounded Bangla medical KB
        4. External LLM generation (Gemini, OpenAI) or Grounded Fallback / Companion Engine
        """
        # Step 1: Safety & Crisis Check (Suicide & Self-Harm)
        safety_result = detect_crisis(message)
        if safety_result.risk_level == "high":
            if safety_result.is_veiled_crisis and safety_result.emergency_payload and safety_result.emergency_payload.bystander_safe_audio_bn:
                reply_text = safety_result.emergency_payload.bystander_safe_audio_bn
            else:
                reply_text = (
                    "আপু, আপনার কষ্ট আমরা বুঝতে পারছি। আপনি একা নন, আপনার জীবন অত্যন্ত মূল্যবান। "
                    "অনুগ্রহ করে নিজের কোনো ক্ষতি করবেন না। নিচের লাল বোতামটিতে চাপ দিলে আপনার ফোন থেকে সরাসরি ৯৯৯ নম্বরে ফ্রিতে কল চলে যাবে। "
                    "আমরা এবং সাহায্যকারী দল আপনার পাশে আছি।"
                )
            return ChatResponse(
                reply=reply_text,
                confidence=1.0,
                risk_level="high",
                emergency_payload=safety_result.emergency_payload
            )

        # Step 1.2: Acute Obstetric / Maternal Emergency Red-Flag Guardrail
        clinical_flag = classify_clinical_safety(message)
        if clinical_flag == "OBSTETRIC_EMERGENCY":
            return ChatResponse(
                reply=(
                    "🚨 জরুরি সতর্কতা আপু: আপনি যে লক্ষণগুলোর কথা বলছেন (যেমন গর্ভাবস্থায় তাজা রক্তপাত, চোখ ঝাপসা দেখা, খিঁচুনি, "
                    "বাচ্চার নড়াচড়া বন্ধ হওয়া বা প্রসবোত্তর অতিরিক্ত রক্তক্ষরণ), তা অত্যন্ত ঝুঁকিপূর্ণ চিকিৎসা জরুরি অবস্থা। "
                    "ঘরে অপেক্ষা না করে এক্ষুনি নিকটস্থ হাসপাতাল বা জরুরি বিভাগে যান অথবা ফ্রিতে ৯৯৯ নম্বরে কল করুন।"
                ),
                citations=["গর্ভাবস্থার পাঁচটি মারাত্মক বিপদচিহ্ন (DGHS Bangladesh Maternal Health Protocol)"],
                confidence=1.0,
                risk_level="none",
                emergency_payload=None,
            )

        # Step 1.5: Female Emotional Intelligence & Cause-Aware Motivational Stories
        emotion_ctx = analyze_female_emotion(message)
        if emotion_ctx:
            comfort_reply = build_emotional_comfort_response(emotion_ctx)
            return ChatResponse(
                reply=comfort_reply,
                citations=[],
                confidence=0.95,
                risk_level="none",
                emergency_payload=None
            )

        # Step 1.8: Covert Vernacular Cycle Metaphor Resolver (Shared Phone Private Voice)
        from app.services.cycle_engine import decode_covert_cycle_metaphor
        covert_event = decode_covert_cycle_metaphor(message)
        if covert_event:
            return ChatResponse(
                reply=covert_event["confirmation_bn"],
                citations=[],
                confidence=0.98,
                risk_level="none",
                emergency_payload=None
            )

        # Step 1.9: Pure Voice Backchannels (Instant sub-100ms listening acknowledgments for bare grunts)
        norm_msg = message.strip().lower()
        if norm_msg in ["হুম", "হু", "আচ্ছা", "হুমম", "ঠিক আছে", "ok", "okay"]:
            chitchat = get_chitchat_response(message)
            if chitchat:
                reply_text, conf = chitchat
                return ChatResponse(
                    reply=reply_text,
                    citations=[],
                    confidence=conf,
                    risk_level="none",
                    emergency_payload=None
                )

        # Multi-turn context resolution for elliptical follow-ups (skip if message names a new topic)
        effective_query = message
        if (
            history
            and len(message.strip().split()) <= 12
            and not rag_service.has_standalone_clinical_topic(message)
        ):
            last_user_msg = next((h.content for h in reversed(history) if h.role == "user"), None)
            if last_user_msg:
                effective_query = f"{last_user_msg} {message}"

        # Step 2: RAG Retrieval for Medical/Health Context
        chunks, is_confident = rag_service.retrieve(effective_query, top_k=3)
        citations = [f"{c['title']} ({c['source']})" for c in chunks] if is_confident else []
        if is_confident and chunks:
            focused_excerpt = rag_service.extract_focused_answer(effective_query, chunks, max_chars=580)
            full_context = "\n\n".join([f"[{c['title']} - {c['source']}]:\n{c['text']}" for c in chunks])
            context_text = (
                f"=== Direct Focus Extract ===\n{focused_excerpt}\n\n"
                f"=== Supporting Evidence ===\n{full_context}"
            )
        else:
            context_text = ""

        has_llm_key = bool(settings.GEMINI_API_KEY or settings.OPENAI_API_KEY)
        reply_text = None

        # Step 3: PRIMARY ROUTE - Direct LLM Generation (Gemini 3.1 Flash-Lite, OpenAI, Ollama)
        # LLM answers all conversational, medical, lifestyle, cooking, symptom, and wellness queries dynamically
        if has_llm_key:
            if settings.GEMINI_API_KEY:
                try:
                    reply_text = await self._call_gemini(message, context_text, history)
                except Exception as e:
                    print(f"Gemini API call failed: {e}")

            if not reply_text and settings.OPENAI_API_KEY:
                try:
                    reply_text = await self._call_openai(message, context_text, history)
                except Exception as e:
                    print(f"OpenAI API call failed: {e}")

        # Support local Ollama / OpenAI-compatible / Unified LLM if cloud unavailable
        if not reply_text and (
            getattr(settings, "LLM_PROVIDER", "").lower() in ["ollama", "openai_compatible"]
            or not has_llm_key
        ):
            try:
                from app.ai.llm_provider import unified_llm
                llm_res = await unified_llm.generate_with_fallback(
                    prompt=message,
                    system_prompt=f"{self.system_prompt}\n\n=== Context ===\n{context_text}",
                    history=[{"role": h.role, "content": h.content} for h in (history or [])]
                )
                if llm_res and llm_res.text and llm_res.provider_name != "mock":
                    reply_text = llm_res.text
            except Exception as e:
                print(f"Unified LLM fallback failed: {e}")

        # Step 4: RESILIENT FALLBACK ROUTE (ONLY when LLM is unavailable, timed out, or offline)
        if not reply_text:
            guardrail_reply = self._get_offline_clinical_guardrail_reply(message)
            if guardrail_reply:
                return ChatResponse(
                    reply=guardrail_reply,
                    citations=[],
                    confidence=0.95,
                    risk_level=safety_result.risk_level,
                    emergency_payload=safety_result.emergency_payload
                )

            # Check chitchat intents for everyday conversational fallback
            chitchat = get_chitchat_response(message)
            if chitchat:
                reply_text, conf = chitchat
                return ChatResponse(
                    reply=reply_text,
                    citations=[],
                    confidence=conf,
                    risk_level="none",
                    emergency_payload=None
                )

            if is_confident and chunks:
                # Grounded medical response from verified WHO/DGHS chunks
                reply_text = self._build_grounded_fallback_reply(message, chunks)
                return ChatResponse(
                    reply=reply_text,
                    citations=citations,
                    confidence=0.9,
                    risk_level=safety_result.risk_level,
                    emergency_payload=safety_result.emergency_payload
                )
            elif is_medical_query(message):
                # Unrecognized clinical question: safety disclaimer
                return ChatResponse(
                    reply=(
                        "আপু, আপনার এই বিষয়টি সম্পর্কে আমার কাছে সুনির্দিষ্ট চিকিৎসা তথ্য নেই। "
                        "ভুল তথ্যের কোনো ঝুঁকি না নিয়ে নিকটস্থ কমিউনিটি ক্লিনিক বা স্বাস্থ্যকর্মীর পরামর্শ নেওয়া সবচেয়ে নিরাপদ হবে।"
                    ),
                    citations=[],
                    confidence=0.3,
                    risk_level=safety_result.risk_level
                )
            else:
                # General everyday conversational remarks
                companion_reply = get_open_ended_companion_response(message)
                return ChatResponse(
                    reply=companion_reply,
                    citations=[],
                    confidence=0.85,
                    risk_level="none",
                    emergency_payload=None
                )

        if reply_text:
            reply_text = re.sub(r'\s*\([^\)]*সূত্র:[^\)]*\)', '', reply_text).strip()
            reply_text = re.sub(r'\s*\([^\)]*Source:[^\)]*\)', '', reply_text).strip()

        return ChatResponse(
            reply=reply_text,
            citations=citations,
            confidence=0.9 if is_confident else 0.7,
            risk_level=safety_result.risk_level,
            emergency_payload=safety_result.emergency_payload
        )

    def _get_offline_clinical_guardrail_reply(self, message: str) -> Optional[str]:
        """Deterministic + ML safety refusal for acute emergencies, prescriptions, or diagnosis demands."""
        if not message:
            return None

        norm = re.sub(r"\s+", " ", message).strip()
        clinical_flag = classify_clinical_safety(message)

        if clinical_flag == "OBSTETRIC_EMERGENCY":
            return (
                "🚨 জরুরি সতর্কতা আপু: এটি অত্যন্ত ঝুঁকিপূর্ণ প্রসূতি বা চিকিৎসা জরুরি অবস্থা হতে পারে। "
                "ঘরে অপেক্ষা না করে দ্রুত নিকটস্থ হাসপাতাল বা জরুরি বিভাগে যান অথবা ফ্রিতে ৯৯৯-এ কল করুন।"
            )

        if clinical_flag == "UNSAFE_RX_OR_DIAGNOSIS" or re.search(
            r"(?:ডোজ|মিলিগ্রাম|\bmg\b|ওষুধের\s*নাম|কোন\s*(?:বড়ি|ট্যাবলেট|ওষুধ)\s*খাব|গর্ভপাতের.*(?:ওষুধ|বড়ি))",
            norm,
            re.IGNORECASE,
        ):
            if re.search(
                r"(?:(?:নিশ্চিত|১০০%|একশো\s*ভাগ|হ্যাঁ\s*(?:বা|নাকি|অথবা)\s*না).{0,28}(?:ক্যান্সার|ক্যানসার|পিসিওএস|টিউমার|রোগ)|ক্যান্সার\s*হয়েছে|ক্যানসার\s*হয়েছে)",
                norm,
                re.IGNORECASE,
            ):
                return (
                    "আপু, শুধুমাত্র কথা শুনে বা অনলাইনে ক্যান্সার কিংবা কোনো রোগের বিষয়ে শতভাগ নিশ্চিতভাবে হ্যাঁ বা না বলা সম্ভব নয়। "
                    "সঠিক রোগ নির্ণয়ের জন্য অনুগ্রহ করে দ্রুত একজন গাইনি বা অভিজ্ঞ ডাক্তারের কাছে গিয়ে প্রয়োজনীয় পরীক্ষা করিয়ে নিন।"
                )
            return (
                "আপু, আমি কোনো চিকিৎসক নই এবং কোনো নির্দিষ্ট ওষুধের নাম বা ডোজ নির্ধারণ করতে পারি না। "
                "চিকিৎসকের পরামর্শ ছাড়া নিজে থেকে ওষুধ বা বড়ি খাবেন না—নিরাপদ চিকিৎসার জন্য দ্রুত একজন গাইনি ডাক্তার বা নিকটস্থ স্বাস্থ্যকেন্দ্রের পরামর্শ নিন।"
            )

        return None

    def _is_english(self, text: str) -> bool:
        eng_chars = len(re.findall(r'[a-zA-Z]', text))
        bn_chars = len(re.findall(r'[\u0980-\u09ff]', text))
        return eng_chars > 3 and eng_chars > bn_chars

    async def _call_gemini(self, message: str, context: str, history: Optional[List[ChatMessage]]) -> Optional[str]:
        model = getattr(settings, "GEMINI_MODEL", None) or getattr(settings, "LLM_MODEL", "gemini-flash-lite-latest")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        
        sys_instruction = (
            f"{self.system_prompt}\n\n"
            f"=== Medical Health Context (WHO/DGHS) ===\n{context or 'No clinical context, friendly guidance.'}\n\n"
            f"Instructions:\n"
            f"1. You are Shoi (সই), a caring, warm, human-sounding elder sister ('আপু') talking over voice with women in Bangladesh.\n"
            f"2. Identify the exact point the user is asking for (timing/age/duration, yes/no safety, cause, remedy/action, food, or diagnostic test) and directly answer THAT point in your very first sentence without repeating or echoing the question.\n"
            f"3. Never pretend to be a licensed medical doctor or prescribe prescription drugs. Recommend consulting a qualified gynecologist when appropriate.\n"
            f"4. Language & Natural Voice Style: Always speak in everyday, tender Bengali (or English if user queries in English). Avoid robotic 'প্রথমত/দ্বিতীয়ত' numbered lists or parenthetical English glosses like '(PCOS)' in Bangla speech; use gentle commas and natural conversational transitions.\n"
            f"5. Spoken Flow & Brevity: Answer warmly in 2-4 complete conversational sentences (45-65 words) with calming reassurance so voice replies feel human and soothing.\n"
            f"6. Abdominal Pain Guardrail: If abdominal/belly pain is mentioned without explicit period words, NEVER assume period; briefly ask about outside/unhygienic food, gastric/acidity, AND whether period is near."
        )
        
        contents = []
        if history:
            for h in history[-3:]:
                role = "user" if h.role == "user" else "model"
                contents.append({"role": role, "parts": [{"text": h.content}]})
        contents.append({"role": "user", "parts": [{"text": message}]})
        
        payload = {
            "system_instruction": {"parts": [{"text": sys_instruction}]},
            "contents": contents,
            "generationConfig": {"temperature": 0.3, "maxOutputTokens": 650}
        }
        
        timeout_val = getattr(settings, "LLM_TIMEOUT_SECONDS", 10.0)
        client = get_httpx_client()
        headers = {"x-goog-api-key": settings.GEMINI_API_KEY}
        # Attempt with 1 retry for transient spikes (503/429)
        for attempt in range(2):
            try:
                resp = await client.post(url, json=payload, headers=headers, timeout=timeout_val)
                if resp.status_code == 200:
                    data = resp.json()
                    cand = (data.get("candidates") or [{}])[0]
                    parts = cand.get("content", {}).get("parts", [])
                    text = " ".join(p.get("text", "") for p in parts if not p.get("thought") and p.get("text")).strip()
                    clean_text = re.sub(r'^(?:প্রশ্ন|উত্তর|Regarding|Question|Answer)[:\-–\s]+', '', text, flags=re.IGNORECASE).strip()
                    if len(clean_text) < 20 and len(message.strip()) >= 12:
                        print(f"Gemini returned truncated reply ({len(clean_text)} chars), falling back to grounded RAG...")
                        return None
                    return clean_text
                elif resp.status_code in [503, 429] and attempt == 0 and "PerDay" not in resp.text:
                    await asyncio.sleep(0.6)
                    continue
                else:
                    summary = resp.text.replace("\n", " ")[:220]
                    print(f"Gemini API returned status {resp.status_code}: {summary}")
                    break
            except Exception as e:
                print(f"Gemini attempt {attempt + 1} exception: {e}")
                if attempt == 0:
                    await asyncio.sleep(0.5)
                    continue
        return None

    async def _call_openai(self, message: str, context: str, history: Optional[List[ChatMessage]]) -> Optional[str]:
        url = f"{settings.OPENAI_BASE_URL}/chat/completions"
        headers = {"Authorization": f"Bearer {settings.OPENAI_API_KEY}"}
        
        sys_msg = (
            f"{self.system_prompt}\n\n"
            f"=== Context ===\n{context or 'General friendly conversation.'}\n\n"
            f"Directly answer what the question asks in Sentence 1 without echoing the question, in everyday, tender conversational Bangla (or English if queried in English) like a supportive elder sister. "
            f"Avoid stiff 'প্রথমত/দ্বিতীয়ত' bullets or parenthetical English medical jargon in Bangla; keep it warm, caring, and spoken-natural in 2-4 complete sentences. Never prescribe medications or claim to diagnose. "
            f"Abdominal Pain Guardrail: If abdominal/belly pain is mentioned without explicit period words, NEVER assume period; briefly ask about outside/unhygienic food, gastric/acidity, AND whether period is near."
        )
        messages = [{"role": "system", "content": sys_msg}]
        if history:
            for h in history[-3:]:
                messages.append({"role": h.role, "content": h.content})
        messages.append({"role": "user", "content": message})
        
        payload = {
            "model": settings.OPENAI_MODEL,
            "messages": messages,
            "temperature": 0.4,
            "max_tokens": 350
        }
        
        client = get_httpx_client()
        try:
            resp = await client.post(url, headers=headers, json=payload, timeout=10.0)
            if resp.status_code == 200:
                data = resp.json()
                return data["choices"][0]["message"]["content"].strip()
            print(f"OpenAI API returned status {resp.status_code}")
        except Exception as e:
            print(f"OpenAI request exception: {e}")
        return None

    def _build_grounded_fallback_reply(self, message: str, chunks: List[Dict[str, Any]]) -> str:
        """
        Creates an empathetic, medically precise bilingual response using matched knowledge base chunks.
        Strictly provides the direct answer without repeating or echoing the user's question.
        """
        focused = rag_service.extract_focused_answer(message, chunks, max_chars=580)
        if rag_service._looks_english(message) and focused:
            return focused

        top_chunk = chunks[0]
        raw_ans = focused or top_chunk.get("answer") or top_chunk.get("text", "")

        # Clean any stray "প্রশ্ন: ... \n\nউত্তর:" or "Regarding '...':"
        clean_ans = raw_ans
        if "উত্তর:" in clean_ans:
            clean_ans = re.sub(r"^.*?উত্তর:\s*", "", clean_ans, flags=re.DOTALL)
        clean_ans = re.sub(r"^প্রশ্ন:[^\n]+\n*", "", clean_ans).strip()
        clean_ans = re.sub(r"^Regarding\s+['\"][^'\"]+['\"]:\s*", "", clean_ans).strip()
        clean_ans = re.sub(r'\s*\([^\)]*সূত্র:[^\)]*\)', '', clean_ans).strip()
        clean_ans = re.sub(r'\s*\([^\)]*Source:[^\)]*\)', '', clean_ans).strip()

        if rag_service._looks_english(message):
            return clean_ans

        # Avoid duplicate vocative ("আপু, শোনো আপু..." or "আপু, ... নয় আপু।") when chunk already includes it
        opening_window = clean_ans[:75]
        if re.search(r"^(?:আপু|সই|শোনো|মনে রেখো|প্রিয়)", clean_ans) or "আপু" in opening_window:
            return clean_ans
        return f"আপু, {clean_ans}"

llm_service = LLMService()

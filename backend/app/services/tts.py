import base64
import tempfile
import os
import re
import time
import hashlib
import asyncio
from collections import OrderedDict
from typing import Optional
from app.config import settings

# In-memory LRU audio cache for zero-latency instant playback of frequent phrases
_AUDIO_CACHE: OrderedDict[str, str] = OrderedDict()
_MAX_CACHE_SIZE = 256

def _get_cache_key(text: str) -> str:
    engine = getattr(settings, "TTS_ENGINE", "edge-tts").lower()
    voice = getattr(settings, "BANGLA_VOICE", "bn-IN-TanishaaNeural")
    rate = getattr(settings, "VOICE_RATE", "-5%")
    pitch = getattr(settings, "VOICE_PITCH", "+4Hz")
    volume = getattr(settings, "VOICE_VOLUME", "+4%")
    raw = f"{engine}|{voice}|{rate}|{pitch}|{volume}|{text}"
    return hashlib.md5(raw.encode("utf-8")).hexdigest()

def normalize_bangla_speech_text(text: str) -> str:
    """
    Normalizes Bangla text for natural, fluent, and tender acoustic pronunciation:
    1. Strips internal markdown, bullets, emojis, and parenthetical citations
    2. Transliterates common English acronyms & loanwords to Bangla phonetics (e.g. PCOS -> পিসিওএস)
    3. Naturalizes bulleted lists (১. -> প্রথমত, ২. -> দ্বিতীয়ত) for human conversational cadence
    4. Converts English numerals (0-9) to Bengali numerals (০-৯)
    5. Phonetically expands numbers with units (e.g. ২ গ্লাস -> দুই গ্লাস, ৩ বার -> তিন বার)
    6. Expands emergency hotlines (999, 109, 16263, 333, 1098) into full phonetic Bangla words
    7. Converts range hyphens (e.g. ১-২ দিন) into natural Bangla phrase (১ থেকে ২ দিন)
    8. Inserts tender vocative micro-pauses (আপু, সই, শোনো, চিন্তা করো না)
    """
    if not text:
        return ""

    # Strip question repeating prefixes and labels if present
    text = re.sub(r'^প্রশ্ন:[^\n]+\n*', '', text)
    text = re.sub(r'^উত্তর:\s*', '', text)
    text = re.sub(r'\bউত্তর:\s*', '', text)
    text = re.sub(r'^Regarding\s+[\'"][^\'"]+[\'"]:\s*', '', text)

    # Strip citations & reference markers
    text = re.sub(r'\([^\)]*সূত্র[^\)]*\)', '', text)
    text = re.sub(r'\[[^\]]*সূত্র[^\]]*\]', '', text)
    text = re.sub(r'\(সূত্র:[^\)]*\)', '', text)
    text = re.sub(r'\(Source:[^\)]*\)', '', text)
    text = re.sub(r'\[[0-9]+\]', '', text)

    # Strip redundant parenthetical English clinical terms after Bangla text
    # e.g., "ডিসমেনোরিয়া (Dysmenorrhea)" -> "ডিসমেনোরিয়া", "পিসিওএস (PCOS)" -> "পিসিওএস"
    text = re.sub(r'([\u0980-\u09ff])\s*\([A-Za-z0-9\s,\-/\.:;&+%\'"]+\)', r'\1', text)

    # Strip emojis and pictographs so TTS voice doesn't stumble or pause oddly
    emoji_pattern = re.compile(
        r'[\U00010000-\U0010ffff]|'
        r'[\u2600-\u27bf]|'
        r'[\u2300-\u23ff]|'
        r'[\ufe0e\ufe0f]|'
        r'[🌸🩸🤰🩺❤️🚨💡😊🤲👶🍵☕🍎✨🙏💪🌿💧☀️🌙🩹👩‍⚕️🕊️]'
    )
    text = emoji_pattern.sub('', text)

    # Keep pure English replies clean instead of translating units/words into mixed Bangla-English
    has_bangla = bool(re.search(r'[\u0980-\u09ff]', text))
    if not has_bangla:
        text = text.replace('*', '').replace('#', '').replace('`', '').replace('~', '').replace('>', '')
        text = text.replace('[', '').replace(']', '')
        text = re.sub(r'[•\-–—]+', ', ', text)
        text = re.sub(r'\s+', ' ', text).strip()
        return text

    # Naturalize bullet lists into warm, everyday spoken transitions (avoid ", ।" pauses)
    text = re.sub(r'[:,;]?\s*(?:^|\n|\s)১[\.\)]\s*', '। শুরুতেই, ', text)
    text = re.sub(r'[:,;]?\s*(?:^|\n|\s)২[\.\)]\s*', '। আর হ্যাঁ, ', text)
    text = re.sub(r'[:,;]?\s*(?:^|\n|\s)৩[\.\)]\s*', '। এর সাথে, ', text)
    text = re.sub(r'[:,;]?\s*(?:^|\n|\s)৪[\.\)]\s*', '। আরেকটা কথা, ', text)
    text = re.sub(r'[:,;]?\s*(?:^|\n|\s)৫[\.\)]\s*', '। সবশেষে, ', text)
    text = re.sub(r'(?:^|\n|\s)[•\-\*]\s*', ', ', text)

    # Phonetic normalization for medical acronyms, clinical terms & common English loanwords
    phonetic_map = [
        (r'\bPCOS\b|\bpcos\b', 'পিসিওএস'),
        (r'\bPCOD\b|\bpcod\b', 'পিসিওডি'),
        (r'\bBMI\b|\bbmi\b', 'বিএমআই'),
        (r'\bEDD\b|\bedd\b', 'ইডিডি'),
        (r'\bLMP\b|\blmp\b', 'এলএমপি'),
        (r'\bAI\b|\bai\b', 'এআই'),
        (r'\bSMS\b|\bsms\b', 'এসএমএস'),
        (r'\bWHO\b|\bwho\b', 'হু'),
        (r'\bDGHS\b|\bdghs\b', 'ডিজিএইচএস'),
        (r'\bDGFP\b|\bdgfp\b', 'ডিজিএফপি'),
        (r'\bANC\b|\banc\b', 'গর্ভকালীন চেকআপ'),
        (r'\bPNC\b|\bpnc\b', 'প্রসবোত্তর চেকআপ'),
        (r'\bIUD\b|\biud\b', 'আইইউডি'),
        (r'\bDMPA\b|\bdmpa\b', 'ডিএমপিএ'),
        (r'\bHPV\b|\bhpv\b', 'এইচপিভি'),
        (r'\bGDM\b|\bgdm\b', 'জিডিএম'),
        (r'\bOGTT\b|\bogtt\b', 'ওজিটিটি'),
        (r'\bPMDD\b|\bpmdd\b', 'পিএমডিডি'),
        (r'\bPMS\b|\bpms\b', 'পিএমএস'),
        (r'\bTSH\b|\btsh\b', 'টিএসএইচ'),
        (r'\bLH\b|\blh\b', 'এলএইচ'),
        (r'\bFSH\b|\bfsh\b', 'এফএসএইচ'),
        (r'\bAMH\b|\bamh\b', 'এএমএইচ'),
        (r'\bBSE\b|\bbse\b', 'বিএসই'),
        (r'\bLow[-\s]?GI\b', 'লো জিআই'),
        (r'\bInsulin\s+Resistance\b', 'ইনসুলিন রেজিস্ট্যান্স'),
        (r'\bEndometriosis\b', 'এন্ডোমেট্রিওসিস'),
        (r'\bFibroids?\b', 'ফাইব্রয়েড'),
        (r'\bCysts?\b', 'সিস্ট'),
        (r'\bProstaglandin\b', 'প্রোস্টাগ্ল্যান্ডিন'),
        (r'\bEstrogen\b', 'ইস্ট্রোজেন'),
        (r'\bProgesterone\b', 'প্রোজেস্টেরন'),
        (r'\bAndrogen\b', 'অ্যান্ড্রোজেন'),
        (r'\bColostrum\b', 'কোলোস্ট্রাম'),
        (r'\bMastitis\b', 'ম্যাস্টাইটিস'),
        (r'\bCandidiasis\b', 'ক্যান্ডিডিয়াসিস'),
        (r'\bPre[-\s]?eclampsia\b', 'প্রি-এক্লাম্পসিয়া'),
        (r'\bEclampsia\b', 'এক্লাম্পসিয়া'),
        (r'\bOPD\b|\bopd\b', 'বহিঃবিভাগ'),
        (r'\bBP\b|\bbp\b', 'ব্লাড প্রেসার'),
        (r'\bpressure\b|\bPressure\b', 'প্রেসার'),
        (r'\bsugar\b|\bSugar\b', 'সুগার'),
        (r'\bDr\b\.?|\bdr\b\.?', 'ডাক্তার'),
        (r'\bdoctor\b|\bDoctor\b', 'ডাক্তার'),
        (r'\bclinic\b|\bClinic\b', 'ক্লিনিক'),
        (r'\bhospital\b|\bHospital\b', 'হাসপাতাল'),
        (r'\bmedicine\b|\bMedicine\b', 'ওষুধ'),
        (r'\btablet\b|\bTablet\b', 'ট্যাবলেট'),
        (r'\bsyrup\b|\bSyrup\b', 'সিরাপ'),
        (r'\bcapsule\b|\bCapsule\b', 'ক্যাপসুল'),
        (r'\bantibiotic\b|\bAntibiotic\b', 'অ্যান্টিবায়োটিক'),
        (r'\binjection\b|\bInjection\b', 'ইনজেকশন'),
        (r'\bambulance\b|\bAmbulance\b', 'অ্যাম্বুলেন্স'),
        (r'\bemergency\b|\bEmergency\b', 'জরুরি সেবা'),
        (r'\bcesarean\b|\bcaesarean\b|\bc-section\b', 'সিজার'),
        (r'\bdelivery\b|\bDelivery\b', 'ডেলিভারি'),
        (r'\bultrasound\b|\bUltrasound\b|\bUSG\b|\busg\b', 'আল্ট্রাসনোগ্রাম'),
        (r'\bmg\b|\bMG\b', 'মিলিগ্রাম'),
        (r'\bkg\b|\bKG\b', 'কেজি'),
        (r'\bml\b|\bML\b', 'মিলি'),
        (r'\bcm\b|\bCM\b', 'সেন্টিমিটার'),
        (r'\bapp\b|\bApp\b', 'অ্যাপ'),
        (r'\bUTI\b|\buti\b', 'ইউটিআই'),
        (r'\bcalcium\b|\bCalcium\b', 'ক্যালসিয়াম'),
        (r'\biron\b|\bIron\b', 'আয়রন'),
        (r'\bfolic acid\b|\bFolic Acid\b', 'ফলিক অ্যাসিড'),
        (r'\bdiaper\b|\bDiaper\b', 'ডায়াপার'),
        (r'\bsaline\b|\bSaline\b', 'স্যালাইন'),
        (r'\btest\b|\bTest\b', 'টেস্ট'),
        (r'\bcheckup\b|\bCheckup\b', 'চেকআপ'),
        (r'\bnormal\b|\bNormal\b', 'নরমাল'),
        (r'\broutine\b|\bRoutine\b', 'রুটিন'),
        (r'\bdiet\b|\bDiet\b', 'ডায়েট'),
        (r'\bexercise\b|\bExercise\b', 'ব্যায়াম'),
        (r'\bhormone\b|\bHormone\b', 'হরমোন'),
        (r'\bthyroid\b|\bThyroid\b', 'থাইরয়েড'),
        (r'\bvitamin\b|\bVitamin\b', 'ভিটামিন'),
        (r'\bprotein\b|\bProtein\b', 'প্রোটিন'),
        (r'\bhemoglobin\b|\bHemoglobin\b', 'হিমোগ্লোবিন'),
        (r'\bovulation\b|\bOvulation\b', 'ওভুলেশন'),
        (r'\bperiod\b|\bPeriod\b', 'পিরিয়ড'),
        (r'\bpregnancy\b|\bPregnancy\b', 'গর্ভাবস্থা'),
        (r'\bpregnant\b|\bPregnant\b', 'গর্ভবতী'),
        (r'\binfection\b|\bInfection\b', 'ইনফেকশন'),
        (r'\bdiabetes\b|\bDiabetes\b', 'ডায়াবেটিস'),
        (r'\bglucose\b|\bGlucose\b', 'গ্লুকোজ'),
        (r'\banemia\b|\bAnemia\b', 'রক্তস্বল্পতা'),
        (r'\breport\b|\bReport\b', 'রিপোর্ট'),
        (r'\bwater\b|\bWater\b', 'পানি'),
    ]
    for pattern, replacement in phonetic_map:
        text = re.sub(pattern, replacement, text, flags=re.IGNORECASE if len(pattern) > 8 else 0)

    # Smooth symbols into spoken Bangla words
    text = text.replace('%', ' শতাংশ').replace('&', ' এবং ')
    text = re.sub(r'([০-৯0-9]):([০-৯0-9])', r'\1 অনুপাত \2', text)

    # Emergency phone numbers expanded phonetically for zero confusion
    text = re.sub(r'\b999\b|\b৯৯৯\b', 'নয় নয় নয়', text)
    text = re.sub(r'\b109\b|\b১০৯\b', 'এক শূন্য নয়', text)
    text = re.sub(r'\b16263\b|\b১৬২৬৩\b', 'এক ছয় দুই ছয় তিন', text)
    text = re.sub(r'\b333\b|\b৩৩৩\b', 'তিন তিন তিন', text)
    text = re.sub(r'\b1098\b|\b১০৯৮\b', 'এক শূন্য নয় আট', text)

    # English digits to Bengali digits
    en_to_bn = {
        '0': '০', '1': '১', '2': '২', '3': '৩', '4': '৪',
        '5': '৫', '6': '৬', '7': '৭', '8': '৮', '9': '৯'
    }
    for en, bn in en_to_bn.items():
        text = text.replace(en, bn)

    # Expand ranges like '১-২ দিন' or '২১-৩৫ দিন' to '১ থেকে ২ দিন'
    text = re.sub(r'([০-৯]+)\s*[-–—]\s*([০-৯]+)', r'\1 থেকে \2', text)

    # Phonetic expansion of numbers with common units for authentic conversational Bangla
    unit_pattern = r'(টা|টি|বার|দিন|মাস|বছর|সপ্তাহ|ঘণ্টা|গ্লাস|চামচ|কেজি|লিটার|ফোটা|প্যাকেট)'
    text = re.sub(rf'(?<![০-৯])১\s*{unit_pattern}', r'এক \1', text)
    text = re.sub(rf'(?<![০-৯])২\s*{unit_pattern}', r'দুই \1', text)
    text = re.sub(rf'(?<![০-৯])৩\s*{unit_pattern}', r'তিন \1', text)
    text = re.sub(rf'(?<![০-৯])৪\s*{unit_pattern}', r'চার \1', text)
    text = re.sub(rf'(?<![০-৯])৫\s*{unit_pattern}', r'পাঁচ \1', text)
    text = re.sub(rf'(?<![০-৯])৬\s*{unit_pattern}', r'ছয় \1', text)
    text = re.sub(rf'(?<![০-৯])৭\s*{unit_pattern}', r'সাত \1', text)
    text = re.sub(rf'(?<![০-৯])৮\s*{unit_pattern}', r'আট \1', text)
    text = re.sub(rf'(?<![০-৯])৯\s*{unit_pattern}', r'নয় \1', text)
    text = re.sub(rf'(?<![০-৯])১০\s*{unit_pattern}', r'দশ \1', text)

    # Conversational vocative & breathing micro-pauses for tender, natural human inflection
    # Keep paired compounds ("শোনো আপু", "দেখো আপু", "জানো আপু") together without splitting
    text = re.sub(
        r'(?<![\u0980-\u09ffA-Za-z])((?:শোনো|দেখো|জানো)\s+আপু|একদম চিন্তা করো না|চিন্তা করো না|ভয় পেও না|ভয় পেও না|মন খারাপ করো না|আমি পাশে আছি|মনে রেখো|আপু|শোনো(?!\s+আপু)|দেখো(?!\s+আপু)|আচ্ছা|হ্যাঁ|সই)\s+(?![!,?.।])',
        r'\1, ',
        text
    )
    text = re.sub(
        r'(^|[।?!]\s+)(তবে|কিন্তু|তাই|অবশ্যই|সাধারণত|মনে রাখবে|পাশাপাশি|বিশেষ করে|সবচেয়ে বড় কথা|সবচেয়ে বড় কথা|যদিও)\s+(?![!,?.।])',
        r'\1\2, ',
        text
    )

    # Strip markdown symbols and formatting
    text = text.replace('*', '').replace('#', '').replace('`', '').replace('~', '').replace('>', '')
    text = text.replace('[', '').replace(']', '')
    
    # Keep joined compound numbers like "ওমেগা-৩" smooth before dash->comma cleanup
    text = re.sub(r'([\u0980-\u09ff])-([০-৯]+)', r'\1 \2', text)

    # Replace long dashes or colons with natural pause commas
    text = re.sub(r'[-–—:]', ', ', text)

    # Normalize multiple punctuation marks and strip awkward leading/redundant vocatives
    text = re.sub(r'\.{2,}', '।', text)
    text = re.sub(r'[!]{2,}', '!', text)
    text = re.sub(r'[\?]{2,}', '?', text)
    text = re.sub(r'(?:,\s*){2,}', ', ', text)
    text = re.sub(r',\s*([।?!])', r'\1', text)
    text = re.sub(r'([।?!])\s*,+', r'\1', text)
    text = re.sub(r'[।]\s*[।]+', '।', text)
    text = re.sub(r'^[,;:\s।]+', '', text)
    text = re.sub(r'^(?:আপু[,\s]+){2,}', 'আপু, ', text)
    text = re.sub(r'\s+', ' ', text).strip()

    return text


def prepare_spoken_reply(text: str) -> str:
    """
    Shapes rich multi-section UI replies into warmer, natural human spoken Bangla:
    - Keeps critical emergency hotlines (999/109) verbatim
    - Removes stiff handbook prefixes ("স্বাস্থ্য নির্দেশিকা অনুযায়ী:")
    - Pairs comfort-story empathy directly with calm actionable steps
    - Softly opens cold clinical sentences with a caring sisterly greeting
    """
    if not text:
        return ""
    stripped = text.strip()
    # Keep critical emergency hotline guidance untouched so vital numbers always speak verbatim
    if "৯৯৯" in stripped or "১০৯" in stripped or re.match(r'^[\s🚨⚠️]*জরুরি', stripped):
        return stripped

    # Replace formal handbook phrasing with warm spoken tone
    stripped = re.sub(r'^(?:আপু,?\s*)?স্বাস্থ্য নির্দেশিকা অনুযায়ী[:,\s]*', 'শোনো আপু, ', stripped).strip()

    # For long comfort-story responses, pair the empathetic opener with key practical advice
    if "তোমার মন একটু শান্ত করতে" in stripped and "ছোট্ট কিছু পরামর্শ:" in stripped:
        parts = stripped.split("তোমাকে একটি অনুপ্রেরণার গল্প শোনাই:")
        opener = parts[0].strip() if parts else ""
        advice_parts = stripped.split("আমার ছোট্ট কিছু পরামর্শ:")
        advice = advice_parts[1].split("তুমি কখনো একা নও")[0].strip() if len(advice_parts) > 1 else ""
        closing = "তুমি কখনো একা নও আপু, আমি সবসময় তোমার পাশে আছি।"
        if opener and advice:
            return f"{opener} {advice} {closing}"

    # Gently humanize cold factual openings for voice (only if text starts dryly in Bangla)
    if re.search(r'[\u0980-\u09ff]', stripped) and not re.match(
        r'^(?:আপু|শোনো|সই|দেখো|জানো|হ্যাঁ|হাঁ|না|ঠিক আছে|অবশ্যই|চিন্তা|ভয়|ভয়|দুঃখিত|একদম|হুম|আচ্ছা|স্বাগতম|প্রিয়|মন)',
        stripped,
    ):
        stripped = f"শোনো আপু, {stripped}"

    return stripped


def smart_speech_truncate(text: str, max_chars: int = 380) -> str:
    """
    Truncates speech text to 3-4 complete, warm Bangla sentences (max ~380 characters)
    so voice replies feel natural and informative without mid-sentence cutoffs.
    """
    if len(text) <= max_chars:
        return text

    cut_zone = text[:max_chars]
    last_danda = max(cut_zone.rfind("।"), cut_zone.rfind("?"), cut_zone.rfind("!"))
    if last_danda >= 80:
        return text[:last_danda + 1].strip()

    last_comma = cut_zone.rfind(",")
    if last_comma >= 140:
        return text[:last_comma].strip() + "।"

    last_space = cut_zone.rfind(" ")
    if last_space >= 80:
        return text[:last_space].strip() + "।"

    return cut_zone.strip() + "।"

async def text_to_speech_base64(text: str) -> Optional[str]:
    """
    Converts Bangla text to MP3 audio encoded in base64 with sweet neural voice & resilient retries:
    1. Instant LRU cache lookup (0ms)
    2. Sweet neural Edge-TTS (`bn-BD-NabanitaNeural`, warm prosody) with 6.5s timeout + 1 fast retry
    3. Fast gTTS fallback ensuring the user never waits without audio
    """
    if not text:
        return None

    start_time = time.time()

    # Normalize for acoustic natural speech and preserve full multi-sentence meaning (up to ~620 chars)
    is_bangla = bool(re.search(r'[\u0980-\u09ff]', text))
    clean_text = normalize_bangla_speech_text(prepare_spoken_reply(text))
    clean_text = smart_speech_truncate(clean_text, max_chars=620)

    if not clean_text:
        return None

    # Check in-memory audio cache for zero-latency response
    cache_key = _get_cache_key(f"{'bn' if is_bangla else 'en'}|{clean_text}")
    if cache_key in _AUDIO_CACHE:
        _AUDIO_CACHE.move_to_end(cache_key)
        print(f"[TTS] Cache HIT in 0.001s (zero content logged)")
        return _AUDIO_CACHE[cache_key]

    with tempfile.NamedTemporaryFile(delete=False, suffix=".mp3") as temp_file:
        temp_path = temp_file.name

    try:
        # Prefer sweet neural Edge-TTS with warm sisterly prosody (language-matched for pure English replies)
        engine = getattr(settings, "TTS_ENGINE", "edge-tts").lower()
        success = False

        if engine == "edge-tts":
            try:
                import edge_tts
                if is_bangla:
                    primary_voice = getattr(settings, "BANGLA_VOICE", "bn-IN-TanishaaNeural")
                    fallback_voice = getattr(settings, "BANGLA_FALLBACK_VOICE", "bn-BD-NabanitaNeural")
                else:
                    primary_voice = "en-IN-NeerjaNeural"
                    fallback_voice = "en-US-JennyNeural"
                rate = getattr(settings, "VOICE_RATE", "-5%")
                pitch = getattr(settings, "VOICE_PITCH", "+4Hz") if is_bangla else "+0Hz"
                volume = getattr(settings, "VOICE_VOLUME", "+4%")

                primary_kwargs = {"voice": primary_voice}
                if rate not in ("", "+0%", "0%"):
                    primary_kwargs["rate"] = rate
                if pitch not in ("", "+0Hz", "0Hz"):
                    primary_kwargs["pitch"] = pitch
                if volume not in ("", "+0%", "0%"):
                    primary_kwargs["volume"] = volume

                attempts = [(primary_kwargs, 15.0), ({"voice": primary_voice}, 12.0)]
                if fallback_voice and fallback_voice != primary_voice:
                    fb_kwargs = {"voice": fallback_voice}
                    if volume not in ("", "+0%", "0%"):
                        fb_kwargs["volume"] = volume
                    attempts.append((fb_kwargs, 10.0))

                for attempt, (comm_kwargs, t_out) in enumerate(attempts):
                    try:
                        communicate = edge_tts.Communicate(clean_text, **comm_kwargs)
                        await asyncio.wait_for(communicate.save(temp_path), timeout=t_out)
                        if os.path.exists(temp_path) and os.path.getsize(temp_path) > 0:
                            success = True
                            break
                    except Exception as e:
                        err_label = f"{type(e).__name__}: {e}".strip(": ")
                        print(f"[TTS] edge-tts attempt {attempt + 1} failed ({err_label})")
                        if attempt < len(attempts) - 1:
                            await asyncio.sleep(0.15)
            except Exception as imp_err:
                print(f"[TTS] edge-tts unavailable ({imp_err})")
            if not success:
                print("[TTS] edge-tts unavailable after retry, switching to gTTS fallback...")

        if not success:
            # Run gTTS in background thread with resilient timeout so network jitter doesn't yield silent replies
            try:
                tts_lang = "bn" if is_bangla else "en"
                await asyncio.wait_for(asyncio.to_thread(_fallback_gtts, clean_text, temp_path, tts_lang), timeout=15.0)
                if os.path.exists(temp_path) and os.path.getsize(temp_path) > 0:
                    success = True
            except Exception as e:
                print(f"[TTS] gTTS fallback error/timeout ({type(e).__name__}): {e}")

        if success and os.path.exists(temp_path) and os.path.getsize(temp_path) > 0:
            with open(temp_path, "rb") as f:
                encoded = base64.b64encode(f.read()).decode("utf-8")
                elapsed = time.time() - start_time
                print(f"[TTS] Synthesized audio in {elapsed:.2f}s (zero content logged)")
                
                # Cache audio response in LRU memory
                _AUDIO_CACHE[cache_key] = encoded
                if len(_AUDIO_CACHE) > _MAX_CACHE_SIZE:
                    _AUDIO_CACHE.popitem(last=False)

                return encoded
    finally:
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except Exception:
                pass

    return None

def _fallback_gtts(text: str, output_path: str, lang: str = "bn"):
    try:
        from gtts import gTTS
        tts = gTTS(text=text, lang=lang, slow=False)
        tts.save(output_path)
    except Exception as e:
        print(f"[TTS] gTTS error: {e}")


async def warm_tts_engine():
    """Pre-warms neural Edge-TTS websocket/cache in background on server boot."""
    try:
        await text_to_speech_base64("শোনো আপু, আমি মন দিয়ে শুনছি।")
    except Exception as e:
        print(f"[TTS] Warmup skipped: {e}")

# -*- coding: utf-8 -*-
"""
Siri AI Action & Personal Context Dispatcher for Shoi (সই).
Enables iPhone Siri-style voice navigation, personal health status queries,
quick voice logging, and hands-free app/privacy controls in Bangla & English.
"""

import json
import re
from datetime import date
from typing import Any, Dict, List, Optional, Tuple
from sqlalchemy.orm import Session

from app.models.user import User
from app.models.tracker import PeriodLog, MoodLog
from app.models.pregnancy import PregnancyLog
from app.services.cycle_engine import analyze_cycles, format_bn_date
from app.services.mood_engine import analyze_moods
from app.services.pregnancy_engine import get_pregnancy_status
from app.services.rag import normalize_bangla_text


def _has_any(text: str, patterns: List[str]) -> bool:
    return any(re.search(pat, text) for pat in patterns)


def handle_siri_action(
    transcript: str,
    session_id: str,
    current_user: Optional[User],
    db: Session,
) -> Optional[Tuple[str, Dict[str, Any], List[str]]]:
    """
    Detects Siri AI voice commands and personal context queries.
    Returns (reply_bn, siri_action_payload, suggestions) or None if standard dialogue should handle it.
    """
    if not transcript or not transcript.strip():
        return None

    norm = normalize_bangla_text(transcript.lower().strip())

    # --- 1. Siri Capabilities / Voice Help ---
    if _has_any(norm, [
        r"(সিরি|siri).*(কমান্ড|কাজ|কি\s*করতে|কিভাবে|হেল্প|help|features?)",
        r"(ভয়েস|voice)\s*(কমান্ড|command)",
        r"what\s+can\s+siri\s+do",
    ]):
        reply = (
            "আমি আপনার সই সিরি এআই আপু! আপনি বোতাম চেপে ধরে বলতে পারেন— "
            "'আমার পরবর্তী পিরিয়ড কবে?', 'পিরিয়ড ট্র্যাকার খোলো', 'আজকের মেজাজ ভালো সেভ করো', "
            "'গোপন মোড চালু করো' অথবা যেকোনো স্বাস্থ্য প্রশ্ন।"
        )
        return (
            reply,
            {
                "type": "capabilities",
                "badge_bn": "✨ সই সিরি এআই কমান্ড",
                "card_title_bn": "সিরি ভয়েস কমান্ডসমূহ",
                "card_items": [
                    "🩸 আমার পরবর্তী পিরিয়ড কবে?",
                    "📊 পিরিয়ড / মেজাজ / পিসিওএস / গর্ভকাল ট্র্যাকার খোলো",
                    "😊 আজকের মেজাজ ভালো লগ করো",
                    "🛡️ গোপন মোড চালু করো / আস্তে বলো",
                ],
            },
            [
                "আমার পরবর্তী পিরিয়ড কবে?",
                "পিরিয়ড ট্র্যাকার খোলো",
                "আজকের মেজাজ ভালো সেভ করো",
            ],
        )

    # --- 2. Privacy / App Controls ---
    if _has_any(norm, [
        r"(গোপন\s*মোড|ক্যামোফ্লেজ|পর্দা\s*লুকা|স্ক্রিন\s*লুকা|ছদ্মবেশ).*(চালু|অন|কর|হও)",
        r"(activate|turn\s*on|open)\s*(privacy|camouflage|decoy)\s*mode",
        r"hide\s*(the\s*)?screen",
    ]):
        return (
            "ঠিক আছে আপু, গোপন মোড চালু করা হচ্ছে।",
            {
                "type": "app_control",
                "command": "activate_camouflage",
                "badge_bn": "🛡️ গোপন মোড চালু",
            },
            [],
        )

    if _has_any(norm, [
        r"(আস্তে|ধীরে|ধীরগতিতে)\s*(বলো|বলুন|কথা\s*বলো|কথা\s*বলুন|শোনাও)",
        r"ধীরগতি\s*(চালু|অন)\s*কর",
        r"speak\s*slow(er|ly)?",
    ]):
        return (
            "ঠিক আছে আপু, এখন থেকে আমি আরেকটু ধীরে ও স্পষ্টভাবে কথা বলব।",
            {
                "type": "app_control",
                "command": "speed_slow",
                "badge_bn": "🐢 ধীরগতির কণ্ঠস্বর চালু",
            },
            ["স্বাভাবিক গতিতে বলো", "আমার পরবর্তী পিরিয়ড কবে?"],
        )

    if _has_any(norm, [
        r"(স্বাভাবিক|দ্রুত|আগের)\s*গতিতে\s*(বলো|বলুন|কথা\s*বলো)",
        r"(নরমাল|normal)\s*স্পিড",
        r"speak\s*normal(ly)?",
    ]):
        return (
            "ঠিক আছে আপু, স্বাভাবিক গতির কণ্ঠস্বর চালু করা হয়েছে।",
            {
                "type": "app_control",
                "command": "speed_normal",
                "badge_bn": "🔊 স্বাভাবিক কণ্ঠস্বর চালু",
            },
            ["আস্তে কথা বলো"],
        )

    if _has_any(norm, [
        r"(ইয়ারপিস|earpiece|কানে\s*শোনা)\s*(মোড)?\s*(চালু|অন|কর)",
    ]):
        return (
            "ইয়ারপিস মোড চালু হয়েছে আপু, এখন ফোনটি কানের কাছে নিয়ে নিরাপদে শুনতে পারেন।",
            {
                "type": "app_control",
                "command": "earpiece_on",
                "badge_bn": "👂 ইয়ারপিস মোড চালু",
            },
            ["স্পিকার মোড চালু করো"],
        )

    if _has_any(norm, [
        r"(স্পিকার|speaker)\s*(মোড)?\s*(চালু|অন|কর)",
    ]):
        return (
            "স্পিকার মোড চালু করা হয়েছে আপু।",
            {
                "type": "app_control",
                "command": "earpiece_off",
                "badge_bn": "🔊 স্পিকার মোড চালু",
            },
            ["ইয়ারপিস মোড চালু করো"],
        )

    if _has_any(norm, [
        r"(নতুন\s*(আলাপ|কথা|কথোপকথন|চ্যাট|সেশন)\s*(শুরু|খোল|কর))",
        r"start\s*(a\s*)?new\s*(chat|conversation|session)",
    ]):
        return (
            "নতুন কথোপকথন শুরু হয়েছে আপু! বলো, এখন কী নিয়ে কথা বলতে চাও?",
            {
                "type": "app_control",
                "command": "new_session",
                "badge_bn": "➕ নতুন আলাপ শুরু",
            },
            ["আমার পরবর্তী পিরিয়ড কবে?", "পিসিওএস এর লক্ষণ কি?"],
        )

    # --- 3. Personal Context Queries (Apple Intelligence Style) ---
    if _has_any(norm, [
        r"(আমার\s*)?(পরবর্তী|পরের|সামনের|আগামী|নেক্সট|next)\s*(পিরিয়ড|মাসিক|ডেট|period)\s*(কবে|কখন|কত\s*তারিখে|হতে\s*পারে|হবে)",
        r"(পিরিয়ড|মাসিক|চক্র)(?:ের)?\s*(পূর্বাভাস|হিসাব)\s*(বলো|বলুন|দেখাও)",
        r"when\s+is\s+my\s+next\s+period",
    ]):
        if not current_user:
            return (
                "আপু, আপনার ব্যক্তিগত পিরিয়ড পূর্বাভাস দেখতে পিরিয়ড ট্র্যাকারে অন্তত একটি পিরিয়ডের তারিখ যোগ করুন।",
                {
                    "type": "navigate",
                    "screen": "screen-period",
                    "badge_bn": "🩸 পিরিয়ড ট্র্যাকার",
                },
                ["পিরিয়ড ট্র্যাক করতে চাই", "পিরিয়ডের ব্যথা কমানোর উপায় কি?"],
            )

        logs = (
            db.query(PeriodLog)
            .filter(PeriodLog.user_id == current_user.id)
            .order_by(PeriodLog.start_date.asc())
            .all()
        )
        analysis = analyze_cycles([(l.start_date, l.end_date) for l in logs])
        if analysis.cycles_recorded == 0:
            reply = "আপু, এখনো কোনো পিরিয়ডের তারিখ সংরক্ষিত নেই। পিরিয়ড শুরু হলে বলুন—'আজ আমার পিরিয়ড শুরু হয়েছে', আমি হিসাব রেখে দেব।"
            items = ["কোনো পূর্ববর্তী রেকর্ড পাওয়া যায়নি"]
        else:
            next_str = (
                format_bn_date(analysis.predicted_next_period_start)
                if analysis.predicted_next_period_start
                else "হিসাবযোগ্য নয়"
            )
            ovul_str = (
                f"{format_bn_date(analysis.ovulation_window_start, False)} - {format_bn_date(analysis.ovulation_window_end, False)}"
                if analysis.ovulation_window_start and analysis.ovulation_window_end
                else None
            )
            avg_txt = f"গড় চক্র: {round(analysis.average_cycle_length)} দিন" if analysis.average_cycle_length else "প্রাথমিক ২৮ দিনের অনুমান"
            reply = f"আপু, আপনার পরবর্তী পিরিয়ড সম্ভাব্য {next_str} তারিখের আশেপাশে শুরু হতে পারে।"
            if analysis.is_irregular:
                reply += " আপনার চক্রে কিছুটা অনিয়ম দেখা যাচ্ছে, তাই নিয়মিত ট্র্যাক করা ভালো।"
            items = [f"📅 সম্ভাব্য তারিখ: {next_str}", f"🔄 {avg_txt}"]
            if ovul_str:
                items.append(f"🌸 সম্ভাব্য ওভুলেশন: {ovul_str}")

        return (
            reply,
            {
                "type": "period_prediction",
                "screen": "screen-period",
                "command": "refresh_periods",
                "badge_bn": "🩸 পিরিয়ড পূর্বাভাস",
                "card_title_bn": "পরবর্তী মাসিক চক্রের হিসাব",
                "card_items": items,
            },
            ["পিরিয়ড ট্র্যাকার খোলো", "আজ আমার পিরিয়ড শুরু হয়েছে"],
        )

    if _has_any(norm, [
        r"(আমার\s*)?(গর্ভকাল|প্রেগন্যান্সি|প্রেগনেন্সি|বাচ্চা|সন্তান)\s*(কত\s*সপ্তাহ|কত\s*দিন|অবস্থা|স্ট্যাটাস|কেমন)",
        r"(সম্ভাব্য\s*)?(প্রসব|ডেলিভারি)(?:র)?\s*তারিখ\s*(কবে|কখন)",
        r"my\s+pregnancy\s+(status|week|timeline)",
    ]):
        active_preg = None
        if current_user:
            active_preg = (
                db.query(PregnancyLog)
                .filter(PregnancyLog.user_id == current_user.id, PregnancyLog.active == True)
                .first()
            )
        if not active_preg:
            return (
                "আপু, আপনার গর্ভকালীন সপ্তাহ হিসাব করতে গর্ভকাল স্ক্রিনে শেষ মাসিকের প্রথম দিন (LMP) যোগ করুন। আমি এখন গর্ভকাল স্ক্রিন খুলে দিচ্ছি।",
                {
                    "type": "navigate",
                    "screen": "screen-pregnancy",
                    "badge_bn": "🤰 গর্ভকাল ট্র্যাকার খোলা হয়েছে",
                },
                ["গর্ভকালের ৫টি বিপদচিহ্ন কি?", "গর্ভবতী মায়ের খাবার কেমন হবে?"],
            )

        preg = get_pregnancy_status(active_preg.lmp_date)
        edd_str = format_bn_date(preg.edd)
        reply = (
            f"আপু, বর্তমানে আপনার গর্ভকালের {preg.gestational_weeks} সপ্তাহ {preg.gestational_days} দিন চলছে "
            f"({preg.current_trimester}ম ত্রৈমাসিক)। সম্ভাব্য প্রসবের তারিখ {edd_str}।"
        )
        return (
            reply,
            {
                "type": "pregnancy_status",
                "screen": "screen-pregnancy",
                "badge_bn": "🤰 গর্ভকালীন অবস্থা",
                "card_title_bn": f"গর্ভকাল: {preg.gestational_weeks} সপ্তাহ {preg.gestational_days} দিন",
                "card_items": [
                    f"👶 শিশুর আকার: {preg.current_milestone.baby_size_bn}",
                    f"📅 সম্ভাব্য প্রসব (EDD): {edd_str}",
                ],
            },
            ["গর্ভকাল ট্র্যাকার খোলো", "গর্ভকালের বিপদচিহ্ন কি?"],
        )

    # Quick Voice Mood Logging ("আজকের মেজাজ ভালো সেভ করো")
    if _has_any(norm, [
        r"(আজ|আজকে|আজকের|আমার)?\s*(মন|মেজাজ).*(লগ|সেভ|সংরক্ষণ|রেকর্ড)\s*কর",
        r"log\s+(my\s+)?mood",
    ]):
        score = 3
        label_bn = "স্বাভাবিক"
        if _has_any(norm, [r"(খুব\s*ভালো|দারুণ|চমৎকার|অনেক\s*খুশি|great|awesome)"]):
            score, label_bn = 5, "দারুণ"
        elif _has_any(norm, [r"(ভালো|খুশি|আনন্দ|happy|good)"]):
            score, label_bn = 4, "ভালো"
        elif _has_any(norm, [r"(খুব\s*খারাপ|অস্থির|কান্না|ভয়াবহ|terrible|distressed)"]):
            score, label_bn = 1, "অস্থির"
        elif _has_any(norm, [r"(খারাপ|মনমরা|ক্লান্ত|sad|bad|low)"]):
            score, label_bn = 2, "মন খারাপ"

        if current_user:
            m_log = MoodLog(
                user_id=current_user.id,
                date=date.today(),
                mood_score=score,
                tags=json.dumps(["voice_siri"]),
                note="সই সিরি ভয়েস দ্বারা সংরক্ষিত",
            )
            db.add(m_log)
            db.commit()
            reply = f"আপনার আজকের মেজাজ '{label_bn}' হিসেবে সংরক্ষণ করা হয়েছে আপু। নিজের মনের যত্ন নেবেন।"
        else:
            reply = f"আজকের অনুভূতি '{label_bn}' হিসেবে চিহ্নিত হয়েছে আপু। স্থায়ীভাবে সংরক্ষণ করতে মেজাজ ট্র্যাকারে গিয়ে সংরক্ষণ করুন।"

        return (
            reply,
            {
                "type": "mood_logged",
                "command": "refresh_moods",
                "badge_bn": f"😊 মেজাজ সংরক্ষিত: {label_bn}",
                "card_title_bn": f"আজকের মেজাজ: {label_bn} ({score}/5)",
                "card_items": [f"তারিখ: {format_bn_date(date.today())}"],
            },
            ["আমার মেজাজের অবস্থা দেখাও", "মন ভালো করার পরামর্শ দাও"],
        )

    if _has_any(norm, [
        r"(আমার\s*)?(মেজাজ|মন)(?:ের)?\s*(অবস্থা|বিশ্লেষণ|রিপোর্ট|হিসাব)\s*(দেখাও|বলো|বলুন)",
        r"mood\s+(summary|analysis|report)",
    ]):
        if not current_user:
            return (
                "মেজাজের বিশ্লেষণ দেখতে মেজাজ ট্র্যাকার খুলে আপনার অনুভূতি যোগ করুন আপু।",
                {"type": "navigate", "screen": "screen-mood", "badge_bn": "😊 মেজাজ ট্র্যাকার"},
                ["আজকের মেজাজ ভালো সেভ করো"],
            )
        mood_logs = (
            db.query(MoodLog)
            .filter(MoodLog.user_id == current_user.id)
            .order_by(MoodLog.date.asc())
            .all()
        )
        period_logs = (
            db.query(PeriodLog)
            .filter(PeriodLog.user_id == current_user.id)
            .order_by(PeriodLog.start_date.asc())
            .all()
        )
        cycle_analysis = analyze_cycles([(p.start_date, p.end_date) for p in period_logs])
        mood_analysis = analyze_moods(
            [(m.date, m.mood_score) for m in mood_logs],
            last_period_start=period_logs[-1].start_date if period_logs else None,
            predicted_next_period_start=cycle_analysis.predicted_next_period_start,
        )
        avg_part = (
            f"গত ৭ দিনের গড় মেজাজ {mood_analysis.seven_day_avg}/৫। "
            if mood_analysis.seven_day_avg is not None
            else ""
        )
        reply = f"আপু, {avg_part}{mood_analysis.gentle_suggestion_bn}"
        items = []
        if mood_analysis.seven_day_avg is not None:
            items.append(f"📊 ৭ দিনের গড়: {mood_analysis.seven_day_avg} / ৫")
        if mood_analysis.phase_correlation_bn:
            items.append(f"🌸 {mood_analysis.phase_correlation_bn}")
        return (
            reply,
            {
                "type": "mood_summary",
                "screen": "screen-mood",
                "command": "refresh_moods",
                "badge_bn": "😊 মেজাজের বিশ্লেষণ",
                "card_title_bn": "আপনার মনের সারসংক্ষেপ",
                "card_items": items or ["নিয়মিত মেজাজ লগ করলে ধারা দেখা যাবে"],
            },
            ["মেজাজ ট্র্যাকার খোলো", "আজকের মেজাজ ভালো সেভ করো"],
        )

    # --- 4. Explicit Screen Navigation Commands ---
    nav_verb = r"(খোল|খুলে\s*দাও|খুলুন|দেখাও|দেখান|যাও|যান|ওপেন|open|show|go\s*to)"
    if re.search(nav_verb, norm):
        nav_targets = [
            (
                [r"(পিরিয়ড|মাসিক)\s*(ট্র্যাকার|ক্যালেন্ডার|স্ক্রিন|পাতা)?", r"period\s*tracker"],
                "screen-period",
                "🩸 পিরিয়ড ট্র্যাকার খোলা হয়েছে",
                "পিরিয়ড ট্র্যাকার খুলে দিয়েছি আপু। এখানে আপনার চক্রের পূর্বাভাস ও নতুন তারিখ যোগ করতে পারবেন।",
                ["আমার পরবর্তী পিরিয়ড কবে?", "আজ আমার পিরিয়ড শুরু হয়েছে"],
            ),
            (
                [r"(মেজাজ|মনের\s*যত্ন|মুড)\s*(ট্র্যাকার|স্ক্রিন|পাতা)?", r"mood\s*tracker"],
                "screen-mood",
                "😊 মেজাজ ট্র্যাকার খোলা হয়েছে",
                "মেজাজ ট্র্যাকার খুলে দিয়েছি আপু। আজ আপনার মন কেমন তা এখানে লগ করতে পারেন।",
                ["আজকের মেজাজ ভালো সেভ করো", "আমার মেজাজের অবস্থা দেখাও"],
            ),
            (
                [r"(পিসিওএস|pcos)\s*(চেক|পরীক্ষা|স্ক্রিনিং|কুইজ|স্ক্রিন)?", r"pcos\s*(check|screening|test)"],
                "screen-pcos",
                "🩺 পিসিওএস স্ক্রিনিং খোলা হয়েছে",
                "পিসিওএস ঝুঁকি যাচাই স্ক্রিন খুলে দিয়েছি আপু। সহজ প্রশ্নগুলোর উত্তর দিয়ে ঝুঁকি জানতে পারেন।",
                ["পিসিওএস এর লক্ষণ কি?", "পিসিওএস নিয়ন্ত্রণের উপায় কি?"],
            ),
            (
                [r"(গর্ভকাল|গর্ভকালীন|প্রেগন্যান্সি|প্রেগনেন্সি)\s*(ট্র্যাকার|সময়রেখা|স্ক্রিন)?", r"pregnancy\s*(tracker|timeline)?"],
                "screen-pregnancy",
                "🤰 গর্ভকাল ট্র্যাকার খোলা হয়েছে",
                "গর্ভকালীন যত্ন ও সময়রেখা খুলে দিয়েছি আপু।",
                ["আমার গর্ভকাল কত সপ্তাহ?", "গর্ভকালের বিপদচিহ্ন কি?"],
            ),
            (
                [r"(সেটিংস|সেটিং|settings|গোপন\s*আইডি|ইউনিক\s*আইডি|my\s*id)"],
                "screen-settings",
                "⚙️ সেটিংস খোলা হয়েছে",
                "সেটিংস ও সুরক্ষা স্ক্রিন খুলে দিয়েছি আপু। এখানে আপনার গোপন ইউনিক আইডি ও পিন পরিচালনা করতে পারবেন।",
                ["গোপন মোড চালু করো"],
            ),
            (
                [r"(হোম|মূল\s*স্ক্রিন|মূল\s*পর্দা|ভয়েস\s*স্ক্রিন|home|voice\s*screen)"],
                "screen-voice",
                "🎙️ মূল ভয়েস স্ক্রিন",
                "মূল ভয়েস স্ক্রিনে ফিরে এসেছি আপু।",
                ["আমার পরবর্তী পিরিয়ড কবে?", "সই তুমি কি কি করতে পারো?"],
            ),
        ]

        for patterns, screen_id, badge, reply, suggs in nav_targets:
            if _has_any(norm, patterns):
                return (
                    reply,
                    {
                        "type": "navigate",
                        "screen": screen_id,
                        "badge_bn": badge,
                    },
                    suggs,
                )

        if _has_any(norm, [r"(স্বাস্থ্য\s*মেমোরি|মেমোরি|memories|memory)"]):
            return (
                "আপনার সংরক্ষিত স্বাস্থ্য মেমোরি খুলে দিয়েছি আপু।",
                {
                    "type": "app_control",
                    "command": "open_memories",
                    "badge_bn": "🧠 স্বাস্থ্য মেমোরি খোলা হয়েছে",
                },
                [],
            )

        if _has_any(norm, [r"(লিখিত\s*চ্যাট|টেক্সট\s*চ্যাট|চ্যাট\s*বক্স|text\s*chat|chat\s*drawer)"]):
            return (
                "লিখিত চ্যাট বক্স খুলে দিয়েছি আপু।",
                {
                    "type": "app_control",
                    "command": "open_chat",
                    "badge_bn": "⌨️ লিখিত চ্যাট খোলা হয়েছে",
                },
                [],
            )

        if _has_any(norm, [r"(জরুরি|ইমার্জেন্সি|হেল্পলাইন|emergency|helpline)"]):
            return (
                "জরুরি সহায়তা তথ্য ও কল করার অপশন খুলে দিয়েছি আপু। আপনি ৯৯৯ বা ১০৯ নম্বরে সরাসরি কল করতে পারেন।",
                {
                    "type": "app_control",
                    "command": "open_emergency",
                    "badge_bn": "🚨 জরুরি সহায়তা",
                },
                [],
            )

    return None

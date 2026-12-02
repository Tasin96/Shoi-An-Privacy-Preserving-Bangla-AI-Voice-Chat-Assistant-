# -*- coding: utf-8 -*-
"""
Trains and evaluates Shoi's local Grounded Bangla RAG Hybrid Retrieval Index:
1. Re-ingests medical guidelines & 100 real-life Q&A documents
2. Fits Word (1,2) + Subword Char_wb (3,5) TF-IDF index with Bangla stemming
3. Persists knowledge_base/processed/rag_index.joblib
4. Benchmarks retrieval across standard Bangla, Banglish, and dialect queries
"""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from knowledge_base.ingest import ingest_medical_documents
from app.services.rag import rag_service

HELD_OUT_EVAL = [
    ("স্বাভাবিক মাসিক কতদিন পর হয় এবং কতদিন থাকে?", "menstrual_health"),
    ("মাসিকের সময় পেট কামড়ায়, ঘরোয়া সমাধান কি?", "menstrual_health"),
    ("পিসিওএস রোগের প্রধান লক্ষণ কি কি?", "pcos"),
    ("পিসিওএস হলে কি বাচ্চা হতে সমস্যা হয়?", "pcos"),
    ("পিসিওএস এ মুখে অবাঞ্ছিত লোম ও ব্রণ দূর করার উপায়", "pcos"),
    ("গর্ভাবস্থায় রক্তপাত বা চোখ ঝাপসা দেখলে কি করব?", "maternal_health"),
    ("গর্ভকালীন সময়ে কি কি ভিটামিন বড়ি খেতে হবে?", "maternal_health"),
    ("পিরিয়ডের সময় টক বা মাছ খাওয়া কি নিষেধ?", "menstrual_health"),
    ("প্রস্রাবের সময় প্রচণ্ড জ্বালাপোড়া করলে করণীয় কি?", "general_wellness"),
    ("প্রতিদিন সাদা স্রাব যায় আর চুলকায়, এটা কি ইনফেকশন?", "reproductive_hygiene"),
    ("গর্ভবতী মায়ের ডায়াবেটিস ও প্রেসার বেড়ে গেলে কি ঝুঁকি?", "maternal_health"),
    ("সন্তান প্রসবের পর খুব মন খারাপ থাকে, কান্না পায়", "mental_health"),
    ("shada srab keno hoy r ki koronio?", "vaginal_health"),
    ("prosrabe jwalapora korle ki korbo?", "urinary_health"),
    ("জরুরি গর্ভনিরোধক বড়ি ই-পিল কখন খাওয়া যায়?", "family_planning"),
]

DOMAIN_EQUIVALENTS = {
    "pcos": {"pcos", "pcos_hormonal"},
    "pcos_hormonal": {"pcos", "pcos_hormonal"},
    "menstrual_health": {"menstrual_health"},
    "maternal_health": {"maternal_health"},
    "reproductive_hygiene": {"reproductive_hygiene", "vaginal_health", "intimate_hygiene"},
    "vaginal_health": {"vaginal_health", "reproductive_hygiene"},
    "general_wellness": {"general_wellness", "urinary_health"},
    "urinary_health": {"urinary_health", "general_wellness"},
    "mental_health": {"mental_health", "lifestyle_mental_health"},
    "family_planning": {"family_planning"},
}


def train_and_evaluate():
    total_chunks = ingest_medical_documents()
    rag_service.reload()
    rag_service.save_vector_index()

    hits_top1 = 0
    hits_top3 = 0
    confident_count = 0

    print("=" * 65)
    print(f"      Training Local Bangla RAG Hybrid Index ({total_chunks} chunks)      ")
    print("=" * 65)

    for q, expected_cat in HELD_OUT_EVAL:
        chunks, is_conf = rag_service.retrieve(q, top_k=3)
        accepted = DOMAIN_EQUIVALENTS.get(expected_cat, {expected_cat})
        got_top1 = chunks[0]["category"] if chunks else None
        got_top3 = [c["category"] for c in chunks]
        hit1 = got_top1 in accepted
        hit3 = any(c in accepted for c in got_top3)
        if hit1:
            hits_top1 += 1
        if hit3:
            hits_top3 += 1
        if is_conf:
            confident_count += 1
        tag = "PASS" if hit1 else ("TOP-3" if hit3 else "MISS")
        score = chunks[0]["score"] if chunks else 0.0
        print(f"[{tag:5}] score={score:.3f} exp={expected_cat:<20} got={got_top1} | {q[:35]}")

    n = len(HELD_OUT_EVAL)
    print("-" * 65)
    print(f"Category Top-1 Accuracy: {hits_top1}/{n} ({hits_top1/n*100:.1f}%)")
    print(f"Category Top-3 Recall:   {hits_top3}/{n} ({hits_top3/n*100:.1f}%)")
    print(f"Confident Queries:       {confident_count}/{n}")
    print("=" * 65)
    return hits_top3 == n


if __name__ == "__main__":
    ok = train_and_evaluate()
    sys.exit(0 if ok else 1)

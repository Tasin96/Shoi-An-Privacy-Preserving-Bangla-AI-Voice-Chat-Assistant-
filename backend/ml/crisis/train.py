# -*- coding: utf-8 -*-
"""
Trains and evaluates Shoi's Multi-Class Clinical Safety & Crisis Classifier:
- Classes: OVERT_CRISIS, VEILED_CRISIS, OBSTETRIC_EMERGENCY, UNSAFE_RX_OR_DIAGNOSIS, SAFE
- Features: Stemmed-Word (1,2) + Subword Char_wb (2,5) TF-IDF over normalized Bangla/Banglish text
- Exports calibrated classifier to backend/ml/crisis/model.joblib
"""
import json
import os
import sys

import joblib
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, classification_report
from sklearn.model_selection import StratifiedKFold, cross_val_predict
from sklearn.multiclass import OneVsRestClassifier
from sklearn.pipeline import FeatureUnion, Pipeline

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from app.services.rag import normalize_bangla_text, stem_bangla_token

BASE_DIR = os.path.dirname(__file__)
DATASET_PATH = os.path.join(BASE_DIR, "dataset_bn.json")
MODEL_PATH = os.path.join(BASE_DIR, "model.joblib")
SAFETY_CONF_THRESHOLD = 0.34


def preprocess_safety_text(text: str) -> str:
    norm = normalize_bangla_text(text.lower())
    for p in "।,?!:;\"'()[]{}<>-/\\":
        norm = norm.replace(p, " ")
    return " ".join(stem_bangla_token(t) for t in norm.split() if t.strip())


def build_pipeline() -> Pipeline:
    features = FeatureUnion(
        [
            ("word", TfidfVectorizer(token_pattern=r"(?u)\S+", ngram_range=(1, 2), sublinear_tf=True)),
            ("char", TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), sublinear_tf=True)),
        ],
        transformer_weights={"word": 1.6, "char": 1.0},
    )
    return Pipeline([
        ("features", features),
        (
            "clf",
            OneVsRestClassifier(
                LogisticRegression(C=12.0, max_iter=1500, class_weight="balanced", random_state=42)
            ),
        ),
    ])


def train_and_export_safety_model():
    with open(DATASET_PATH, "r", encoding="utf-8") as f:
        rows = json.load(f)

    texts = [preprocess_safety_text(r["text"]) for r in rows]
    labels = [r["label"] for r in rows]

    pipeline = build_pipeline()
    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)
    probs = cross_val_predict(pipeline, texts, labels, cv=cv, method="predict_proba")
    classes = sorted(set(labels))

    preds = []
    for pr in probs:
        top_i = int(np.argmax(pr))
        lbl = classes[top_i]
        p = float(pr[top_i])
        if lbl != "SAFE" and p < SAFETY_CONF_THRESHOLD:
            preds.append("SAFE")
        else:
            preds.append(lbl)

    acc = accuracy_score(labels, preds)
    safe_idx = [i for i, l in enumerate(labels) if l == "SAFE"]
    safe_fp = sum(1 for i in safe_idx if preds[i] != "SAFE")

    print("=" * 68)
    print("    Shoi Clinical Safety & Crisis Classifier — 5-Fold CV            ")
    print("=" * 68)
    print(f"Total Samples:         {len(texts)}")
    print(f"5-Fold CV Accuracy:    {acc * 100:.2f}%")
    print(f"SAFE False Positives:  {safe_fp}/{len(safe_idx)}")
    print("-" * 68)
    print(classification_report(labels, preds, zero_division=0))

    pipeline.fit(texts, labels)
    joblib.dump(
        {"pipeline": pipeline, "classes": list(pipeline.classes_), "threshold": SAFETY_CONF_THRESHOLD},
        MODEL_PATH,
        compress=3,
    )
    print(f"Saved trained Clinical Safety model to: {MODEL_PATH}")
    return acc >= 0.80 and safe_fp <= 3


if __name__ == "__main__":
    ok = train_and_export_safety_model()
    sys.exit(0 if ok else 1)

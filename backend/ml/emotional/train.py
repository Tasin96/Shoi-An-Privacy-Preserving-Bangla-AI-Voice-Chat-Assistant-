# -*- coding: utf-8 -*-
"""
Trains and evaluates Shoi's Cause-Aware Female Emotional Intelligence Classifier:
- Uses Dual Stemmed-Word (1,2) + Char_wb (2,5) TF-IDF features (weighted toward domain words)
- Uses OneVsRest LogisticRegression across 13 emotional distress domains + NEUTRAL_CLINICAL control
- Evaluates 5-Fold Cross-Validation with zero-FP neutral gating and exports model.joblib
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

EI_CONFIDENCE_THRESHOLD = 0.20
EI_NEUTRAL_MARGIN = 0.09


def preprocess_ei_text(text: str) -> str:
    norm = normalize_bangla_text(text.lower())
    for p in "।,?!:;\"'()[]{}<>-/\\":
        norm = norm.replace(p, " ")
    tokens = [stem_bangla_token(t) for t in norm.split() if t.strip()]
    return " ".join(tokens)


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
                LogisticRegression(C=18.0, max_iter=1500, class_weight="balanced", random_state=42)
            ),
        ),
    ])


def train_and_export_emotional_model():
    with open(DATASET_PATH, "r", encoding="utf-8") as f:
        rows = json.load(f)

    texts = [preprocess_ei_text(r["text"]) for r in rows]
    labels = [r["label"] for r in rows]

    pipeline = build_pipeline()
    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)
    probs = cross_val_predict(pipeline, texts, labels, cv=cv, method="predict_proba")
    classes = sorted(set(labels))
    neu_idx = classes.index("NEUTRAL_CLINICAL")

    gated_preds = []
    for pr in probs:
        top_i = int(np.argmax(pr))
        top_lbl = classes[top_i]
        top_p = float(pr[top_i])
        neu_p = float(pr[neu_idx])
        if top_lbl != "NEUTRAL_CLINICAL" and (top_p < EI_CONFIDENCE_THRESHOLD or (top_p - neu_p) < EI_NEUTRAL_MARGIN):
            gated_preds.append("NEUTRAL_CLINICAL")
        else:
            gated_preds.append(top_lbl)

    acc = accuracy_score(labels, gated_preds)
    neutral_indices = [i for i, lbl in enumerate(labels) if lbl == "NEUTRAL_CLINICAL"]
    neutral_fp = sum(1 for idx in neutral_indices if gated_preds[idx] != "NEUTRAL_CLINICAL")

    print("=" * 68)
    print("    Shoi Emotional Intelligence Engine — 5-Fold Cross-Validation    ")
    print("=" * 68)
    print(f"Total Training Samples:           {len(texts)}")
    print(f"5-Fold ML-Only CV Accuracy:       {acc * 100:.2f}%")
    print(f"Neutral/Clinical False Positives: {neutral_fp}/{len(neutral_indices)}")
    print("-" * 68)
    print(classification_report(labels, gated_preds, zero_division=0))

    pipeline.fit(texts, labels)
    joblib.dump(
        {
            "pipeline": pipeline,
            "classes": list(pipeline.classes_),
            "threshold": EI_CONFIDENCE_THRESHOLD,
            "neutral_margin": EI_NEUTRAL_MARGIN,
        },
        MODEL_PATH,
        compress=3,
    )
    print(f"Saved trained Emotional Intelligence model to: {MODEL_PATH}")
    return acc >= 0.72 and neutral_fp == 0


if __name__ == "__main__":
    ok = train_and_export_emotional_model()
    sys.exit(0 if ok else 1)

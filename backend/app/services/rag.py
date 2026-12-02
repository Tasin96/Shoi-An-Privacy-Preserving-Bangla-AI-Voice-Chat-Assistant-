import os
import json
import math
import re
import unicodedata
from typing import List, Dict, Any, Tuple, Optional
from collections import Counter

import joblib
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer

from app.config import settings

KB_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "knowledge_base")
PROCESSED_KB_PATH = os.path.join(KB_DIR, "processed", "knowledge_base.json")
RAG_INDEX_PATH = os.path.join(KB_DIR, "processed", "rag_index.joblib")
RAW_KB_PATH = os.path.join(KB_DIR, "raw", "medical_kb_bn.json")
RAW_QA_PATH = os.path.join(KB_DIR, "raw", "womens_health_100_qa.json")

BANGLA_STOPWORDS = {
    "কি", "কী", "কে", "কেন", "কার", "কিভাবে", "কীভাবে", "হলে", "হলো", "হলো", "হলে কি",
    "বা", "ও", "এবং", "আর", "হয়", "হবে", "হচ্ছে", "করে", "করলে", "করব", "করবেন", "করা",
    "জন্য", "থেকে", "দিয়ে", "দিতে", "আছে", "নেই", "নাই", "একটি", "এই", "সেই", "তা", "এর",
    "দেয়", "গেলে", "না", "যদি", "মতো", "খুব", "সময়", "সময়ে", "সময়ের", "ক্ষেত্রে", "ব্যাপারে",
    "বিষয়ে", "আমার", "তোমার", "আপনার", "আমি", "আমরা", "তুমি", "আপনি", "হওয়া", "যায়", "পারে",
    "উচিত", "দরকার", "প্রয়োজন", "আপু", "বলো", "বলুন", "দাও", "দিন", "কোন", "কোনো", "অনেক",
    "হ্যালো", "হাই", "কেমন", "আছো", "আছেন", "লাগছে", "লাগে", "একটা", "শোনাও", "কথা",
    "আজকে", "বল", "তো", "পাচ্ছো", "মজার", "ভালো", "খারাপ"
}

PROTECTED_STEMS = {
    "মেয়ে", "মায়ে", "ছেলে", "আগে", "পরে", "সাথে", "নিয়ে", "পায়ে", "গায়ে",
    "শরীরে", "মুখে", "পেটে", "স্তনে", "চোখে", "হাতে", "ঘুমে", "রাতে", "দিনে"
}

# Ordered longest-first so compound suffixes are stripped cleanly
BANGLA_SUFFIXES = (
    "গুলোর", "গুলোকে", "গুলোতে", "গুলো", "দেরকে", "য়ের", "দের", "টার", "টির",
    "ের", "কে", "তে", "য়ে", "ায়", "টা", "টি"
)


def stem_bangla_token(token: str) -> str:
    """Safely strips common Bengali case/plural inflections while preserving root words."""
    if not token or len(token) <= 3 or token in PROTECTED_STEMS:
        return token
    for suffix in BANGLA_SUFFIXES:
        if token.endswith(suffix) and len(token) - len(suffix) >= 3:
            stemmed = token[: -len(suffix)]
            if stemmed == "পিরিয়ড":
                return stemmed
            return stemmed
    return token


def normalize_bangla_text(text: str) -> str:
    """
    Normalizes Bengali Unicode representations, Banglish medical tokens, and regional variants:
    - Normalizes decomposed ya/da/rha (\u09af\u09bc -> \u09df, \u09a1\u09bc -> \u09dc, \u09a2\u09bc -> \u09dd)
    - Standardizes NFC/NFKC forms and common spelling variations
    - Maps regional / dialectal & Banglish symptom expressions to canonical medical Bangla
    """
    if not text:
        return ""
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("\u09af\u09bc", "\u09df")  # য + ় -> য়
    text = text.replace("\u09a1\u09bc", "\u09dc")  # ড + ় -> ড়
    text = text.replace("\u09a2\u09bc", "\u09dd")  # ঢ + ় -> ঢ়
    text = text.replace("িয়া", "িয়া")

    # Standardize frequent Bangla orthography variants
    spelling_map = [
        (r"ব্যাথা", "ব্যথা"),
        (r"ক্যানসার", "ক্যান্সার"),
        (r"প্রেগনেন্সি", "প্রেগন্যান্সি"),
        (r"পিরিওড", "পিরিয়ড"),
        (r"ভ্যাজাইনা", "যোনি"),
    ]
    for pattern, repl in spelling_map:
        text = re.sub(pattern, repl, text, flags=re.IGNORECASE)

    # Banglish + rural dialect clinical normalizations
    colloquial_map = [
        (r"কামড়ায়|চাবায়|ব্যথা\s*করতাছে|tolpet\s*betha|pet\s*betha", "ব্যথা"),
        (r"জর\s*জর|গা\s*গরম", "জ্বর"),
        (r"ম্যাজম্যাজ|মেজমেজ", "দুর্বলতা ক্লান্তি"),
        (r"ঘুরায়|চক্কর\s*দেয়|matha\s*ghora", "মাথা ঘোরা"),
        (r"বমিবমি|বমি\s*ভাব|bomi", "বমি"),
        (r"ঘুম\s*ধরে\s*না|ঘুম\s*আয়\s*না", "ঘুম আসে না"),
        (r"সাদা\s*পানি|পানি\s*ভাঙ্গে|shada\s*srab|white\s*discharge", "সাদা স্রাব"),
        (r"প্রস্রাব\s*জ্বলে|prosrab[eo]?(?:\s*jwalapora)?", "প্রস্রাবে জ্বালাপোড়া"),
        (r"মনডা", "মন"),
        (r"লাগতাছে\s*না", "লাগছে না"),
        (r"কান্দন\s*আসে|কান্দন\s*পায়", "কান্না পায়"),
        (r"\bmasik\b|\bperiods?\b", "মাসিক পিরিয়ড"),
        (r"\bpcos\b", "পিসিওএস"),
        (r"\bpcod\b", "পিসিওডি"),
        (r"\buti\b", "ইউটিআই"),
        (r"\bgorbhoboti\b|\bpregnant\b|\bpregnancy\b", "গর্ভবতী গর্ভাবস্থা"),
    ]
    for pattern, repl in colloquial_map:
        text = re.sub(
            rf"(?<![\u0980-\u09ffA-Za-z])(?:{pattern})(?![\u0980-\u09ffA-Za-z])",
            repl,
            text,
            flags=re.IGNORECASE,
        )

    return text


class BanglaRAGService:
    def __init__(self):
        self.chunks: List[Dict[str, Any]] = []
        self.doc_freq: Counter = Counter()
        self.num_docs: int = 0
        self.word_vectorizer: Optional[TfidfVectorizer] = None
        self.char_vectorizer: Optional[TfidfVectorizer] = None
        self.word_matrix = None
        self.char_matrix = None
        self._load_knowledge_base()

    def _build_chunk_text_representations(self, chunk: Dict[str, Any]) -> Tuple[str, str]:
        """Builds stemmed hybrid text representation emphasizing title, question, and keywords."""
        title = chunk.get("title", "")
        question = chunk.get("question", "")
        kw_list = chunk.get("keywords", []) if isinstance(chunk.get("keywords"), list) else []
        keywords = " ".join(str(k) for k in kw_list)
        body = (chunk.get("text", "") + " " + chunk.get("answer", "")).strip()

        raw_header = f"{title} {question} {keywords}".strip()
        stemmed_header = " ".join(self._tokenize(raw_header))
        stemmed_body = " ".join(self._tokenize(body))
        word_doc = f"{stemmed_header} {stemmed_header} {stemmed_header} {stemmed_body}".strip()
        char_doc = normalize_bangla_text(f"{raw_header} {raw_header} {body}".lower()).strip()
        return word_doc, char_doc

    def _fit_vector_index(self):
        """Builds lightweight dual Word (1,2) + Char (3,5) TF-IDF matrices over all chunks."""
        if not self.chunks:
            self.word_vectorizer = None
            self.char_vectorizer = None
            self.word_matrix = None
            self.char_matrix = None
            return

        word_corpus: List[str] = []
        char_corpus: List[str] = []
        for c in self.chunks:
            wd, cd = self._build_chunk_text_representations(c)
            word_corpus.append(wd or "শূন্য")
            char_corpus.append(cd or "শূন্য")

        self.word_vectorizer = TfidfVectorizer(
            token_pattern=r"(?u)\S+",
            ngram_range=(1, 2),
            sublinear_tf=True,
            min_df=1,
        )
        self.char_vectorizer = TfidfVectorizer(
            analyzer="char_wb",
            ngram_range=(3, 5),
            sublinear_tf=True,
            min_df=1,
        )
        self.word_matrix = self.word_vectorizer.fit_transform(word_corpus)
        self.char_matrix = self.char_vectorizer.fit_transform(char_corpus)

    def _load_vector_index(self) -> bool:
        """Loads pre-trained scikit-learn RAG vector index if synchronized with chunk count."""
        if not os.path.exists(RAG_INDEX_PATH):
            return False
        try:
            payload = joblib.load(RAG_INDEX_PATH)
            if payload.get("num_docs") == self.num_docs and self.num_docs > 0:
                self.word_vectorizer = payload["word_vectorizer"]
                self.char_vectorizer = payload["char_vectorizer"]
                self.word_matrix = payload["word_matrix"]
                self.char_matrix = payload["char_matrix"]
                return True
        except Exception as e:
            print(f"RAG vector index reload fallback: {e}")
        return False

    def save_vector_index(self, target_path: str = RAG_INDEX_PATH):
        """Trains (if needed) and saves the hybrid TF-IDF index cleanly to disk."""
        if self.word_vectorizer is None or self.word_matrix is None:
            self._fit_vector_index()
        os.makedirs(os.path.dirname(target_path), exist_ok=True)
        joblib.dump(
            {
                "num_docs": self.num_docs,
                "word_vectorizer": self.word_vectorizer,
                "char_vectorizer": self.char_vectorizer,
                "word_matrix": self.word_matrix,
                "char_matrix": self.char_matrix,
            },
            target_path,
            compress=3,
        )

    def _load_knowledge_base(self):
        self.chunks = []

        # 1. Prefer processed consolidated KB if exists
        if os.path.exists(PROCESSED_KB_PATH):
            try:
                with open(PROCESSED_KB_PATH, "r", encoding="utf-8") as f:
                    self.chunks = json.load(f)
            except Exception as e:
                print(f"Error loading processed knowledge base: {e}")

        # 2. If processed KB not found, load raw files
        if not self.chunks:
            for p in [RAW_KB_PATH, RAW_QA_PATH]:
                if os.path.exists(p):
                    try:
                        with open(p, "r", encoding="utf-8") as f:
                            data = json.load(f)
                            self.chunks.extend(data)
                    except Exception as e:
                        print(f"Error loading raw KB from {p}: {e}")

        self.num_docs = len(self.chunks)
        for chunk in self.chunks:
            title_text = chunk.get("title", "") + " " + chunk.get("question", "")
            keywords_str = " ".join(str(k) for k in chunk.get("keywords", [])) if isinstance(chunk.get("keywords"), list) else ""
            body_text = chunk.get("text", "") + " " + chunk.get("answer", "")
            tokens = set(self._tokenize(f"{title_text} {keywords_str} {body_text}"))
            for t in tokens:
                self.doc_freq[t] += 1

        if not self._load_vector_index():
            self._fit_vector_index()

    def reload(self):
        """Explicitly reloads knowledge base chunks, doc frequencies, and vector index."""
        self.chunks = []
        self.doc_freq = Counter()
        self.num_docs = 0
        self.word_vectorizer = None
        self.char_vectorizer = None
        self.word_matrix = None
        self.char_matrix = None
        self._load_knowledge_base()

    def _tokenize(self, text: str) -> List[str]:
        text = normalize_bangla_text(text.lower())
        for p in "।,?!:;\"'()[]{}<>-/\\•*":
            text = text.replace(p, " ")
        raw_tokens = [w.strip() for w in text.split() if len(w.strip()) > 1]
        tokens: List[str] = []
        for t in raw_tokens:
            if t in BANGLA_STOPWORDS:
                continue
            stemmed = stem_bangla_token(t)
            if stemmed and stemmed not in BANGLA_STOPWORDS:
                tokens.append(stemmed)
        return tokens

    def _expand_query_tokens(self, base_tokens: List[str]) -> Tuple[List[str], bool, bool]:
        """Expands Bangla morphological variants and detects maternal vs family-planning intent."""
        token_set = set(base_tokens)
        extras: List[str] = []

        preg_markers = {
            "গর্ভকালীন", "গর্ভাবস্থায়", "গর্ভাবস্থা", "গর্ভবতী",
            "প্রেগন্যান্সি", "প্রসূতি", "গর্ভপাত", "ডেলিভারি"
        }
        contraception_markers = {
            "জন্মনিয়ন্ত্রণ", "গর্ভনিরোধক", "ই-পিল", "পিল", "কনডম", "কপারটি", "ইমপ্ল্যান্ট", "ইনজেকশন", "ইমার্জেন্সি"
        }
        has_preg = bool(token_set & preg_markers)
        has_contraception = bool(token_set & contraception_markers)

        if has_preg:
            extras.extend(["গর্ভবতী", "গর্ভাবস্থা"])
            if token_set & {"ভিটামিন", "বড়ি", "ট্যাবলেট", "পুষ্টিকর", "খাবার", "পুষ্টি"}:
                extras.extend(["পুষ্টি", "আয়রন", "ফলিক", "ক্যালসিয়াম", "ট্যাবলেট", "খাবার"])

        if token_set & {"পিরিয়ড", "মাসিক"}:
            extras.extend(["মাসিক", "পিরিয়ড"])
        if token_set & {"টক", "তেঁতুল", "নিষেধ", "কুসংস্কার", "মাছ"}:
            extras.extend(["কুসংস্কার", "পুষ্টিকর", "খাবার", "বাধা"])
        if token_set & {"চাকা", "পিণ্ড", "দলা"} and token_set & {"স্তন", "বোঁটা"}:
            extras.extend(["স্তন", "পরীক্ষা", "ক্যান্সার"])

        seen = set(base_tokens)
        synonym_tokens = [t for t in extras if not (t in seen or seen.add(t))]
        return synonym_tokens, has_preg, has_contraception

    def retrieve(self, query: str, top_k: int = 3) -> Tuple[List[Dict[str, Any]], bool]:
        """
        Hybrid medical retriever combining:
        1. IDF-weighted stemmed keyword & title/question lexical matching
        2. Pre-trained scikit-learn Word bigram (1,2) & Char subword (3,5) TF-IDF cosine similarity
        3. Domain disambiguation between prenatal vitamins and emergency contraception
        """
        if not self.chunks or not query:
            return [], False

        query_tokens = self._tokenize(query)
        if not query_tokens:
            return [], False

        synonym_tokens, has_preg, has_contraception = self._expand_query_tokens(query_tokens)

        word_sims = np.zeros(self.num_docs, dtype=np.float32)
        char_sims = np.zeros(self.num_docs, dtype=np.float32)
        if self.word_vectorizer is not None and self.word_matrix is not None:
            q_word_str = " ".join(query_tokens + synonym_tokens)
            q_word_vec = self.word_vectorizer.transform([q_word_str])
            word_sims = (self.word_matrix @ q_word_vec.T).toarray().ravel()
        if self.char_vectorizer is not None and self.char_matrix is not None:
            q_char_str = normalize_bangla_text(query.lower())
            q_char_vec = self.char_vectorizer.transform([q_char_str])
            char_sims = (self.char_matrix @ q_char_vec.T).toarray().ravel()

        scored_chunks = []
        lex_denom = max(len(query_tokens), 1) * 4.2 + 2.5

        for idx, chunk in enumerate(self.chunks):
            title_str = chunk.get("title", "") + " " + chunk.get("question", "")
            keywords_str = " ".join(str(k) for k in chunk.get("keywords", [])) if isinstance(chunk.get("keywords"), list) else ""
            title_tokens = set(self._tokenize(f"{title_str} {keywords_str}"))
            body_tokens = self._tokenize(chunk.get("text", "") + " " + chunk.get("answer", ""))
            chunk_tokens = title_tokens.union(set(body_tokens))

            lex_score = 0.0
            for qt in query_tokens:
                if qt in chunk_tokens:
                    df = self.doc_freq.get(qt, 1)
                    idf = math.log((self.num_docs + 1) / (df + 0.5)) + 1.0
                    weight = 3.5 if qt in title_tokens else 1.15
                    lex_score += idf * weight

            for st in synonym_tokens:
                if st in chunk_tokens:
                    df = self.doc_freq.get(st, 1)
                    idf = math.log((self.num_docs + 1) / (df + 0.5)) + 1.0
                    weight = 2.4 if st in title_tokens else 0.75
                    lex_score += idf * weight

            lex_norm = min(1.0, lex_score / lex_denom)
            semantic_norm = min(1.0, 1.35 * float(word_sims[idx]) + 0.90 * float(char_sims[idx]))
            calibrated = 0.62 * lex_norm + 0.38 * semantic_norm

            # Guard against "বড়ি" alone routing prenatal care queries to emergency contraception pills
            if has_preg and not has_contraception and chunk.get("category") == "family_planning":
                calibrated *= 0.12

            # Require meaningful lexical overlap OR strong dense semantic similarity
            if lex_score > 0 or (float(word_sims[idx]) >= 0.22 and float(char_sims[idx]) >= 0.20):
                scored_chunks.append({
                    "id": chunk.get("id"),
                    "title": chunk.get("title", ""),
                    "question": chunk.get("question", ""),
                    "category": chunk.get("category", ""),
                    "source": chunk.get("source", "DGHS / WHO"),
                    "text": chunk.get("text", ""),
                    "score": round(min(1.0, calibrated), 3),
                    "_raw_score": calibrated,
                })

        scored_chunks.sort(key=lambda x: x["_raw_score"], reverse=True)
        top_results = scored_chunks[:top_k]

        top_score = top_results[0]["score"] if top_results else 0.0
        is_confident = top_score >= settings.KB_CONFIDENCE_THRESHOLD

        return top_results, is_confident


rag_service = BanglaRAGService()

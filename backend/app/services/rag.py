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
    "উচিত", "দরকার", "প্রয়োজন", "আপু", "বলো", "বলুন", "বলবা", "বলবেন", "বলেন", "শোনো",
    "শুনো", "শুনুন", "একটু", "জিজ্ঞেস", "জানতে", "চাচ্ছিলাম", "চাই", "চাইছি", "পারি",
    "পারব", "পারবো", "আচ্ছা", "হুম", "সই", "সহি", "শই", "প্লিজ", "দয়া", "নাকি", "কিনা",
    "তাইলে", "তাহলে", "আসলে", "তেমন", "মনে", "হয়তো", "করেছি", "করছি", "করি", "নিয়ে",
    "জানাও", "জানাবেন", "বুঝিয়ে", "খুলে", "দেখি", "গিয়ে", "দাও", "দিন", "কোন", "কোনো",
    "অনেক", "হ্যালো", "হাই", "কেমন", "আছো", "আছেন", "লাগছে", "লাগে", "একটা", "শোনাও",
    "কথা", "আজকে", "বল", "তো", "পাচ্ছো", "মজার", "ভালো", "খারাপ"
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
        (r"প্রেগনেন্সি|প্রেগন্যান্সী", "প্রেগন্যান্সি"),
        (r"পিরিওড", "পিরিয়ড"),
        (r"ভ্যাজাইনা", "যোনি"),
        (r"ডায়বেটিস", "ডায়াবেটিস"),
        (r"অ্যানিমিয়া|এনিমিয়া", "অ্যানিমিয়া"),
        (r"রক্তশূন্যতা", "রক্তস্বল্পতা"),
        (r"ইনফেকশান", "ইনফেকশন"),
        (r"সিজারিয়ান", "সিজার"),
        (r"জরায়ুমুখ|জরায়ুমুখ", "জরায়ু মুখ"),
        (r"জরায়ু|জরায়ু", "জরায়ু"),
        (r"পর\s+পর", "পরপর"),
    ]
    for pattern, repl in spelling_map:
        text = re.sub(pattern, repl, text, flags=re.IGNORECASE)

    # Banglish + rural dialect + English clinical normalizations
    colloquial_map = [
        (r"tolpet\s*betha|tolpet\s*byatha|pet\s*betha|pet\s*byatha|lower\s*abdominal\s*pain|pelvic\s*pain|stomach\s*pain|stomach\s*ache", "তলপেট পেট ব্যথা"),
        (r"\btolpet\b|\btolpete\b", "তলপেট"),
        (r"\bkomor\s*betha|\bback\s*pain", "কোমর ব্যথা"),
        (r"\bkomor\b", "কোমর"),
        (r"কামড়ায়|চাবায়|ব্যথা\s*করতাছে|ব্যথা\s*করতেছে|\bkamray\b", "কামড়ায় ব্যথা"),
        (r"\bbetha\b|\bbyatha\b|\bpain\b|\bcramps?\b|\bache\b", "ব্যথা"),
        (r"জর\s*জর|গা\s*গরম|\bfever\b|\bjor\b", "জ্বর"),
        (r"ম্যাজম্যাজ|মেজমেজ|\bfatigue\b|\btiredness\b|\bweakness\b|\bdurbol\b", "দুর্বলতা ক্লান্তি"),
        (r"ঘুরায়|চক্কর\s*দেয়|matha\s*ghora|\bdizziness\b|\bdizzy\b", "মাথা ঘোরা"),
        (r"বমিবমি|বমি\s*ভাব|morning\s*sickness|\bnausea\b|\bvomiting\b|\bbomi\b", "বমি বমিভাব"),
        (r"ঘুম\s*ধরে\s*না|ঘুম\s*আয়\s*না|ঘুমের\s*সমস্যা|\binsomnia\b|\bsleep\s*problems?\b", "ঘুম অনিদ্রা"),
        (r"\bsleep\b|\bghumano\b|\bghum\b", "ঘুম"),
        (r"সাদা\s*পানি|পানি\s*ভাঙ্গে|shada\s*srab|sada\s*srab|white\s*discharge|vaginal\s*discharge", "সাদা স্রাব"),
        (r"\bsrab\b|\bdischarge\b", "স্রাব"),
        (r"\bchulkani\b|vaginal\s*itching|\bitching\b|\bitchy\b", "চুলকানি"),
        (r"yeast\s*infection|fungal\s*infection|candidiasis", "ইস্ট ইনফেকশন ছত্রাক"),
        (r"bacterial\s*vaginosis", "ব্যাকটেরিয়াল ভ্যাজাইনোসিস"),
        (r"feminine\s*wash|v[\s-]*wash|intimate\s*wash|vaginal\s*wash", "ফেমিনিন ওয়াশ যোনি পরিচ্ছন্নতা"),
        (r"প্রস্রাব\s*জ্বলে|burning\s*(?:sensation\s*)?(?:when|while|during)?\s*(?:peeing|urinating|urination)|painful\s*urination|prosrab[eo]?(?:\s*jwalapora)?", "প্রস্রাবে জ্বালাপোড়া ইউটিআই"),
        (r"frequent\s*urination|urinary\s*tract\s*infection|\buti\b|\bprosrab\b|\burination\b|\burine\b|\bpeeing\b|\bpee\b", "প্রস্রাব ইউটিআই"),
        (r"folic\s*acid", "ফলিক এসিড"),
        (r"iron\s*deficiency|\banemia\b|\banaemia\b|\bhemoglobin\b|\broktoshunnota\b", "রক্তস্বল্পতা অ্যানিমিয়া আয়রন"),
        (r"\biron\b", "আয়রন"),
        (r"\bcalcium\b", "ক্যালসিয়াম"),
        (r"\bvitamins?\b", "ভিটামিন"),
        (r"high\s*blood\s*pressure|\bhypertension\b|\bpreeclampsia\b|\beclampsia\b", "উচ্চ রক্তচাপ প্রি-এক্লাম্পসিয়া"),
        (r"gestational\s*diabetes|\bgdm\b|\bdiabetes\b|\bsugar\b", "ডায়াবেটিস GDM"),
        (r"breast\s*milk\s*supply|breast\s*milk|\bmilk\s*supply\b|\blactation\b|\bbreastfeeding\b|buke\s*dudh|\bcolostrum\b|বুকে(?:র)?\s*(?:তেমন\s*)?দুধ\s*(?:আসে\s*না|আসছে\s*না|কম|বাড়াতে|বাড়ানো|বাড়ে)", "বুকের দুধ দুধ বৃদ্ধি শালদুধ"),
        (r"breast\s*lump", "স্তন চাকা"),
        (r"breast\s*health|breast\s*pain|\bbreasts?\b", "স্তন"),
        (r"c[\s-]*section|caesarean|cesarean|\bsizar\b|\bsezar\b|সিজারিয়ান", "সিজার অপারেশন"),
        (r"\bselai\b|\bstitch(?:es)?\b|\bwound\b|\bincision\b", "সেলাই যত্ন"),
        (r"postpartum\s*depression|postnatal\s*depression|baby\s*blues", "প্রসবোত্তর বিষণ্নতা পোস্টপার্টাম ডিপ্রেশন"),
        (r"মা\s*হওয়ার\s*পর|বাচ্চা\s*হওয়ার\s*পর|বাবু\s*হওয়ার\s*পর|ডেলিভারির?\s*পর|\bpostpartum\b|\bpostnatal\b|\bafter\s*delivery\b", "প্রসবোত্তর প্রসবের পর"),
        (r"emergency\s*contraceptive(?:\s*pill)?|morning\s*after\s*pill|\bi[\s-]*pill\b|\be[\s-]*pill\b", "জরুরি গর্ভনিরোধক বড়ি ই-পিল"),
        (r"copper[\s-]*t|\biud\b", "কপার-টি জন্মনিয়ন্ত্রণ"),
        (r"birth\s*control|family\s*planning|\bcontraception\b|\bcontraceptive\b", "জন্মনিয়ন্ত্রণ পরিবার পরিকল্পনা"),
        (r"\bcondoms?\b", "কনডম"),
        (r"\bimplant\b", "ইমপ্ল্যান্ট"),
        (r"\bdmpa\b|\binjection\b", "ইনজেকশন"),
        (r"\bhpv\b|cervical\s*cancer|pap\s*smear", "জরায়ু মুখ ক্যান্সার ভ্যাকসিন এইচপিভি"),
        (r"\bovarian\s*cysts?\b|\bcysts?\b", "ডিম্বাশয় সিস্ট"),
        (r"\bendometriosis\b", "এন্ডোমেট্রিওসিস"),
        (r"\bfibroids?\b|\buterine\b|\buterus\b", "ফাইব্রয়েড জরায়ু"),
        (r"\bhypothyroid(?:ism)?\b|\bhyperthyroid(?:ism)?\b|\bthyroid\b", "থাইরয়েড TSH"),
        (r"\bmenopause\b|\bperimenopause\b|hot\s*flash(?:es)?|night\s*sweats?", "মেনোপজ হট ফ্ল্যাশ"),
        (r"first\s*period|\bpuberty\b|\bmenarche\b", "প্রথম মাসিক কিশোরী বয়ঃসন্ধিকাল"),
        (r"how\s*often.*?(?:change|replace).*?(?:sanitary\s*)?pads?|change\s*(?:sanitary\s*)?pads?", "কতক্ষণ পরপর প্যাড পরিবর্তন বদলানো"),
        (r"sanitary\s*pads?|\bpads?\b", "প্যাড"),
        (r"irregular\s*periods?|missed\s*periods?|late\s*periods?|মাসিক\s*দেরি|পিরিয়ড\s*দেরি|পিরিয়ড\s*মিস|মাসিক\s*মিস|মাসিক\s*আসছে\s*না|পিরিয়ড\s*আসছে\s*না", "অনিয়মিত মাসিক পিরিয়ড বন্ধ"),
        (r"heavy\s*bleeding|blood\s*clots?|\bbleeding\b|রক্ত\s*পড়ছে|রক্ত\s*যাচ্ছে|রক্ত\s*আসছে", "রক্তপাত রক্তক্ষরণ"),
        (r"facial\s*hair|chin\s*hair|\bhirsutism\b", "মুখে অবাঞ্ছিত লোম"),
        (r"hair\s*fall|chul\s*pora", "চুল পড়া"),
        (r"\bacne\b|\bpimples?\b", "ব্রণ"),
        (r"weight\s*loss|weight\s*gain|\bweight\b|\bozon\b|\bojon\b", "ওজন"),
        (r"\bexercise\b|\bworkout\b|\bwalking\b", "ব্যায়াম হাঁটা"),
        (r"\bdiet\b|\bfoods?\b|\bnutrition\b|\bkhabo\b|\bkhabar\b", "খাবার পুষ্টি ডায়েট"),
        (r"\bovulation\b|\bfertile\b|\bfertility\b|\bconceive\b", "ওভুলেশন গর্ভধারণ"),
        (r"\bmiscarriage\b|\bectopic\b", "গর্ভপাত এক্টোপিক"),
        (r"\bvaccine\b|\bvaccination\b", "ভ্যাকসিন টিকা"),
        (r"mood\s*swings?|\bpms\b|\bpmdd\b|\banxiety\b|\bdepression\b|\bstress\b", "মানসিক চাপ বিষণ্নতা খিটখিটে মেজাজ"),
        (r"\bmon\s*kharap\b|মনডা", "মন খারাপ"),
        (r"লাগতাছে\s*না", "লাগছে না"),
        (r"কান্দন\s*আসে|কান্দন\s*পায়", "কান্না পায়"),
        (r"\bmasik\b|\bmashik\b|\bmenstrual\b|\bmenstruation\b|\bperiods?\b|পিরিয়ট|পিরিওট|পিওড", "মাসিক পিরিয়ড"),
        (r"\bpcos\b|পিসি\s*ও\s*এস|পি\s*সি\s*ও\s*এস|পিসিওস", "পিসিওএস"),
        (r"\bpcod\b|পিসি\s*ও\s*ডি|পি\s*সি\s*ও\s*ডি|পিসিওড", "পিসিওডি"),
        (r"থাইরয়েট|থাইরয়ড|থাইরোয়েড", "থাইরয়েড"),
        (r"ই\s*পিল|ইপিল", "ই-পিল"),
        (r"কপার\s*টি", "কপার-টি"),
        (r"\bgorbhoboti\b|\bgorvoboti\b|\bgorvabostha\b|\bpregnant\b|\bpregnancy\b|\bmaternal\b|\bantenatal\b", "গর্ভবতী গর্ভাবস্থা"),
        (r"\bbaccha\b|\bshontan\b", "বাচ্চা সন্তান"),
        (r"\bdoktor\b|\bdaktar\b|\bdoctor\b", "ডাক্তার"),
        (r"\bpill\b|\bpills\b|\bbori\b|\btablet\b", "বড়ি পিল"),
        (r"\bjotno\b|\bcare\b", "যত্ন"),
        (r"\bkom\b", "কম"),
        (r"\bhole\b|\bkorbo\b|\bebong\b|\ber\b|\bpor\b", ""),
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

            # Prefer curated bilingual docs slightly when the user asked an English query
            if self._looks_english(query) and self._get_en_summary(chunk) and calibrated >= 0.42:
                calibrated += 0.04

            # Gate out accidental single-word overlaps on non-clinical chit-chat/weather queries
            if not self._has_clinical_signal(query):
                calibrated *= 0.15

            # Guard against "বড়ি" alone routing prenatal care queries to emergency contraception pills
            if has_preg and not has_contraception and chunk.get("category") == "family_planning":
                calibrated *= 0.12

            # Clinical safety guardrail: general abdominal/belly pain without period/gyne/UTI/pregnancy cues
            # must assess differential causes first (food poisoning, gastritis, period, UTI, appendicitis).
            norm_q = normalize_bangla_text(query)
            has_belly_pain = (
                any(w in norm_q for w in ("পেট", "তলপেট", "পেত"))
                and any(w in norm_q for w in ("ব্যথা", "কামড়", "চাবা", "মোচড়"))
            )
            has_specific_cause = any(
                w in norm_q
                for w in (
                    "মাসিক", "পিরিয়ড", "ঋতুস্রাব", "গর্ভ", "প্রেগন্যান্ট", "প্রেগন্যান্সি",
                    "প্রস্রাব", "ইউটিআই", "জরায়ু", "ডিম্বাশয়", "সিস্ট", "ফাইব্রয়েড",
                    "এন্ডোমেট্রিওসিস", "কপার", "সিজার", "ওভুলেশন",
                )
            )
            if has_belly_pain and not has_specific_cause:
                if chunk.get("id") == "abdominal_pain_differential_assessment_25":
                    calibrated = min(1.0, calibrated + 0.14)
                elif chunk.get("category") == "menstrual_health":
                    calibrated *= 0.65

            # Keep non-pain PCOS follow-ups ("ঘরোয়া উপায়" after "পিসিওএস") focused on PCOS docs rather than period cramps
            if ("পিসিওএস" in norm_q or "পিসিওডি" in norm_q) and not any(w in norm_q for w in ("ব্যথা", "কামড়", "চাবা", "ডিসমেনোরিয়া")):
                if "pcos" in (chunk.get("category") or ""):
                    calibrated = min(1.0, calibrated + 0.08)
                elif chunk.get("id") in {"wh_qa_020", "menstrual_pain_02"}:
                    calibrated *= 0.60

            # Route gas/acidity/heartburn queries cleanly to gastritis differential rather than urinary UTI burning
            has_gastric_cue = any(w in norm_q for w in ("গ্যাস", "গ্যাস্ট্রিক", "এসিডিটি", "বদহজম", "পেট ফাঁপা", "বুক জ্বালা", "অস্বাস্থ্যকর খাবার", "ফুড পয়জনিং"))
            has_urinary_cue = any(w in norm_q for w in ("প্রস্রাব", "মূত্র", "ইউটিআই", "ইউরিন"))
            if has_gastric_cue and not has_urinary_cue:
                if chunk.get("id") == "abdominal_pain_differential_assessment_25":
                    calibrated = min(1.0, calibrated + 0.18)
                elif chunk.get("id") in {"uti_prevention_11", "wh_qa_081", "wh_qa_089"}:
                    calibrated *= 0.25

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

        # Attach bilingual summary on returned copies if loaded externally via ingest
        for item in top_results:
            en_text = self._get_en_summary(item)
            if en_text:
                item["en_summary"] = en_text

        top_score = top_results[0]["score"] if top_results else 0.0
        is_confident = (
            top_score >= settings.KB_CONFIDENCE_THRESHOLD
            and self._has_clinical_signal(query)
        )

        return top_results, is_confident

    _RAW_CLINICAL_ROOTS = (
        "মাসিক", "পিরিয়ড", "ঋতুস্রাব", "চক্র", "প্যাড", "কাপড়", "ওভুলেশন",
        "ডিম্ব", "জরায়ু", "সিস্ট", "ফাইব্রয়েড", "এন্ডোমেট্রিওসিস", "মেনোপজ",
        "মেনার্কি", "বয়ঃসন্ধি", "পিএমএস", "হরমোন", "পিসিও", "পলিসিস্টিক",
        "ব্যথা", "কামড়ায়", "রক্ত", "স্রাব", "প্রস্রাব", "মূত্র", "চুলকানি",
        "জ্বালা", "জ্বর", "বমি", "মাথা", "ঘোরা", "দুর্বল", "ক্লান্ত",
        "ঘাম", "দুর্গন্ধ", "র্যাশ", "ফুসকুড়ি", "দানা", "ব্রণ", "লোম",
        "চুল", "ওজন", "মেদ", "চর্বি", "কোমর", "পিঠ", "পেট", "তলপেট",
        "গ্যাস্ট্রিক", "এসিডিটি", "যোনি", "স্তন", "বোঁটা", "বগল", "ঘাড়",
        "হাঁচি", "কাশি", "ফোলা", "খিঁচুনি", "পুঁজ", "কালচে", "চাকা", "গাঁট",
        "ঘুম", "অনিদ্রা", "ক্ষুধা", "দই", "ছানা", "গর্ভ", "প্রেগন্যান্ট",
        "প্রেগন্যান্সি", "প্রসব", "ডেলিভারি", "সিজার", "সেলাই", "বাচ্চা",
        "নবজাতক", "শিশু", "মা হতে", "সন্তান", "দুধ", "শালদুধ", "গর্ভপাত",
        "এক্টোপিক", "জন্মনিয়ন্ত্রণ", "পরিবার পরিকল্পনা", "কনডম", "কপার",
        "ইমপ্ল্যান্ট", "ইনজেকশন", "পিল", "বড়ি", "ট্যাবলেট", "ওষুধ",
        "ডাক্তার", "চিকিৎসক", "গাইনি", "হাসপাতাল", "স্বাস্থ্য", "ইনফেকশন",
        "ছত্রাক", "ইস্ট", "ইউটিআই", "অ্যানিমিয়া", "থাইরয়েড", "ডায়াবেটিস",
        "রক্তচাপ", "প্রেসার", "শর্করা", "ইনসুলিন", "ক্যান্সার", "ভ্যাকসিন",
        "টিকা", "টেস্ট", "পরীক্ষা", "আল্ট্রা", "আয়রন", "ফলিক", "ক্যালসিয়াম",
        "ভিটামিন", "হিমোগ্লোবিন", "গোসল", "সাবান", "ওয়াশ", "অন্তর্বাস",
        "প্যান্টি", "শেভ", "পরিষ্কার", "পরিচ্ছন্ন", "ব্যায়াম", "হাঁটা",
        "খাবার", "পুষ্টি", "ডায়েট", "লেবু", "তেঁতুল", "টক", "মাছ", "মিষ্টি",
        "চিনি", "পানি", "লজ্জা", "মন খারাপ", "কান্না", "বিষণ্ন", "খিটখিটে",
        "রাগ", "উদ্বেগ", "মানসিক চাপ", "ডিপ্রেশন", "বিপদচিহ্ন", "রোগ",
        "সমস্যা", "লক্ষণ", "ব্যক্তিগত অঙ্গ", "যৌন", "মিলন",
    )

    _STANDALONE_TOPIC_ROOTS = (
        "মাসিক", "পিরিয়ড", "স্রাব", "চুলকানি", "জ্বালাপোড়া", "প্রস্রাব",
        "ইউটিআই", "গর্ভ", "প্রেগন্যান্সি", "সিজার", "সেলাই", "প্রসব",
        "ডেলিভারি", "স্তন", "চাকা", "গাঁট", "পিসিও", "থাইরয়েড", "অ্যানিমিয়া",
        "রক্তস্বল্পতা", "ফাইব্রয়েড", "এন্ডোমেট্রিওসিস", "সিস্ট", "মেনোপজ",
        "হট ফ্ল্যাশ", "ক্যান্সার", "ভ্যাকসিন", "এইচপিভি", "কপার", "ইমপ্ল্যান্ট",
        "ই-পিল", "আইপিল", "জন্মনিয়ন্ত্রণ", "কনডম", "ওভুলেশন", "বন্ধ্যাত্ব",
        "দুধ", "শালদুধ", "বিষণ্ন", "ডিপ্রেশন", "ডায়াবেটিস", "রক্তচাপ",
        "গ্যাস্ট্রিক", "এসিডিটি", "তলপেট", "পেট", "কোমর", "মাথা ঘোরা",
        "বমি", "জ্বর", "ইস্ট", "ছত্রাক", "হিরসুটিজম", "ব্রণ", "চুল পড়া",
    )

    def _get_normalized_roots(self, attr_name: str, raw_roots: tuple) -> tuple:
        cached = getattr(self, attr_name, None)
        if cached is None:
            cached = tuple(normalize_bangla_text(r) for r in raw_roots)
            setattr(self, attr_name, cached)
        return cached

    _BANGLISH_MARKER_RE = re.compile(
        r"\b(ki|keno|kivabe|kobe|kothay|korbo|korben|koro|khabo|khaben|hole|hoy|"
        r"ache|nai|amar|amr|apnar|apu|shoi|srab|betha|byatha|jwalapora|prosrab|"
        r"gorvoboti|gorbhoboti|gorvabostha|buke|dudh|selai|baccha|maayer|tolpet|"
        r"komor|masik|mashik|chulkani|dorkar|ebong|jotno|er|ar|por|thakle|"
        r"lagche|lage|korte|hobe|parbo|jani|bolen|bolo)\b",
        re.IGNORECASE,
    )

    def _looks_english(self, text: str) -> bool:
        if not text:
            return False
        ascii_letters = sum(1 for c in text if c.isascii() and c.isalpha())
        bangla_chars = sum(1 for c in text if "\u0980" <= c <= "\u09ff")
        if not (ascii_letters > bangla_chars * 2 and ascii_letters >= 4):
            return False
        return not bool(self._BANGLISH_MARKER_RE.search(text))

    def _has_clinical_signal(self, query: str) -> bool:
        norm = normalize_bangla_text(query or "")
        if not norm:
            return False
        roots = self._get_normalized_roots("_norm_clinical_roots", self._RAW_CLINICAL_ROOTS)
        return any(root and root in norm for root in roots)

    def has_standalone_clinical_topic(self, query: str) -> bool:
        """True when query explicitly names a clinical subject/symptom rather than an elliptical follow-up."""
        norm = normalize_bangla_text(query or "")
        if not norm:
            return False
        roots = self._get_normalized_roots("_norm_topic_roots", self._STANDALONE_TOPIC_ROOTS)
        return any(root and root in norm for root in roots)

    def _get_en_summary_map(self) -> Dict[str, str]:
        from pathlib import Path

        cache = getattr(self, "_en_summary_cache", None)
        if cache is None:
            cache = {}
            kb_raw = (
                Path(__file__).resolve().parents[2]
                / "knowledge_base"
                / "raw"
                / "medical_kb_bn.json"
            )
            if kb_raw.exists():
                try:
                    raw_docs = json.loads(kb_raw.read_text(encoding="utf-8"))
                    for doc in raw_docs:
                        if isinstance(doc, dict) and doc.get("id") and doc.get("en_summary"):
                            cache[doc["id"]] = doc["en_summary"]
                except Exception:
                    pass
            self._en_summary_cache = cache
        return cache

    def _get_en_summary(self, chunk: Dict[str, Any]) -> str:
        if not chunk:
            return ""
        return chunk.get("en_summary") or self._get_en_summary_map().get(chunk.get("id", ""), "")

    _TIMING_Q_RE = re.compile(
        r"(কখন|কত\s*দিন|কত\s*ক্ষণ|কতক্ষণ|কত\s*মাস|কোন\s*মাস|কোন\s*বয়স|কত\s*বছর|কবে|কত\s*বার|কতবার|কত\s*ঘণ্টা|"
        r"\bwhen\b|how\s+often|how\s+long|how\s+many|what\s+age|which\s+month|\bkoto|\bkobe\b|\bkotokkhon\b)",
        re.IGNORECASE,
    )
    _YN_SAFETY_Q_RE = re.compile(
        r"(স্বাভাবিক|বিপজ্জনক|নিষেধ|নিরাপদ|খাওয়া\s*যায়|করা\s*যায়|দেওয়া\s*যাবে|নেওয়া\s*যায়|"
        r"সম্ভব|সারে|ভালো\s*হয়|নিয়মিত\s*খাওয়া|বাধা|ঠিক\s*কিনা|ভয়ের|"
        r"\bis\s+it\s+normal\b|\bsafe\b|\ballowed\b|\bcan\s+i\b|\bpossible\b|\bcure\b)",
        re.IGNORECASE,
    )
    _CAUSE_Q_RE = re.compile(
        r"(কেন|কারণ|কিসের\s*লক্ষণ|হয়\s*কেন|\bwhy\b|\bcause\b|\breason\b|\bkeno\b)",
        re.IGNORECASE,
    )
    _ACTION_Q_RE = re.compile(
        r"(কী\s*করব|কি\s*করব|কী\s*করা|কি\s*করা|কীভাবে|কিভাবে|উপায়|করণীয়|ঘরোয়া|প্রতিকার|"
        r"দূর\s*করার|কমানোর|নিয়মিত\s*করার|চিকিৎসা|যত্ন|ব্যবহার|"
        r"\bhow\s+to\b|what\s+should\s+i\s+do|\bremedy\b|\bcare\b|\btreatment\b|\bki\s+korbo\b|\bkivabe\b)",
        re.IGNORECASE,
    )
    _FOOD_Q_RE = re.compile(
        r"(কী\s*খাব|কি\s*খাব|কী\s*খেতে|কি\s*খেতে|খাবার|খাদ্যতালিকা|ডায়েট|পুষ্টি|টক|মাছ|ফলিক|আয়রন|"
        r"ক্যালসিয়াম|ভিটামিন|পানি|মেথি|দারুচিনি|লেবু|দুধ|শাক|"
        r"what\s+to\s+eat|\bdiet\b|\bfood\b|\bnutrition\b|\bki\s+khabo\b)",
        re.IGNORECASE,
    )
    _TEST_Q_RE = re.compile(
        r"(পরীক্ষা|টেস্ট|শনাক্ত|আল্ট্রা|রিপোর্ট|স্ক্রিনিং|\btest|\bdiagnosis\b|\bultrasound\b|\busg\b)",
        re.IGNORECASE,
    )
    _DANGER_Q_RE = re.compile(
        r"(ডাক্তার|বিপদচিহ্ন|হাসপাতাল|জরুরি|ভয়াবহ|\bwhen\s+to\s+see|\bemergency\b|\bwarning\b|\bdoctor\b)",
        re.IGNORECASE,
    )

    def _detect_question_aspects(self, query: str) -> set:
        aspects = set()
        if not query:
            return aspects
        checks = (
            ("timing", self._TIMING_Q_RE),
            ("yes_no", self._YN_SAFETY_Q_RE),
            ("cause", self._CAUSE_Q_RE),
            ("action", self._ACTION_Q_RE),
            ("food", self._FOOD_Q_RE),
            ("test", self._TEST_Q_RE),
            ("danger", self._DANGER_Q_RE),
        )
        for name, rx in checks:
            if rx.search(query):
                aspects.add(name)
        return aspects

    def _strip_qa_headers(self, chunk: Dict[str, Any]) -> str:
        raw_ans = (chunk.get("answer") or chunk.get("text") or "").strip()
        if "উত্তর:" in raw_ans:
            raw_ans = raw_ans.split("উত্তর:", 1)[-1].strip()
        elif raw_ans.startswith("প্রশ্ন:"):
            parts = raw_ans.split("\n", 1)
            raw_ans = parts[-1].strip() if len(parts) > 1 else raw_ans
        return raw_ans

    def _split_answer_units(self, text: str) -> List[str]:
        """Splits structured KB text into coherent answer units (keeping colon headers attached to dash-bullets)."""
        if not text:
            return []
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        units: List[str] = []
        i = 0
        while i < len(lines):
            cur = lines[i]
            # Merge a short heading ending with ":" + following bullet lines ("- ...")
            if cur.endswith(":") and i + 1 < len(lines) and re.match(r"^[•\-\*]\s+", lines[i + 1]):
                grp = [cur]
                i += 1
                while i < len(lines) and re.match(r"^[•\-\*]\s+", lines[i]):
                    grp.append(lines[i])
                    i += 1
                units.append("\n".join(grp))
                continue
            # Numbered section line stays whole if <= 260 chars, else split cleanly on sentences
            if len(cur) > 200 and not re.match(r"^[০-৯0-9]+[.)]", cur):
                sents = [s.strip() for s in re.split(r"(?<=[।?!])\s+", cur) if s.strip()]
                units.extend(sents)
            else:
                units.append(cur)
            i += 1
        return units

    def _score_answer_unit(self, unit: str, q_tokens: set, aspects: set, is_lead: bool) -> float:
        unit_tokens = set(self._tokenize(unit))
        overlap = len(q_tokens & unit_tokens)
        score = 2.4 * overlap
        if "timing" in aspects and re.search(r"([০-৯0-9]+|ঘণ্টা|দিন|মাস|বছর|সপ্তাহ|চতুর্থ|বয়স|প্রতিদিন|পরপর|বার|আগে|পর)", unit):
            score += 2.6 if re.search(r"(?:প্রতি\s*[০-৯0-9]+|চতুর্থ\s*মাস|[০-৯0-9]+\s*(?:থেকে|–|-)\s*[০-৯0-9]+\s*(?:ঘণ্টা|দিন|মাস|বছর|সপ্তাহ))", unit) else 1.8
        if "yes_no" in aspects and re.search(r"(স্বাভাবিক|নিরাপদ|বিপজ্জনক|কুসংস্কার|নিষেধ|বাধা\s*নেই|সম্ভব|প্রয়োজন\s*নেই|নিয়মিত.*নয়|ম্যাজিক.*নয়|স্থায়ী.*নয়|হ্যাঁ|না)", unit):
            score += 1.8
        if "cause" in aspects and re.search(r"(কারণ|কারণে|হরমোন|প্রভাবে|অভাব|ঘাটতি|রেজিস্ট্যান্স|সংক্রমণ|ফলে|উৎপাদন|দেখা\s*দেয়|বলা\s*হয়)", unit):
            score += 1.6
        if "action" in aspects and re.search(r"(করণীয়|উপায়|ব্যবহার|পান\s*কর|খাওয়া\s*উচিত|খান|রাখুন|করুন|করো|সেঁক|ধোয়া|পরিবর্তন|ব্যায়াম|হাঁটা|^\s*[•\-১-৫])", unit):
            score += 1.5
        if "food" in aspects and re.search(r"(খাবার|খাদ্য|খাওয়া|শাক|ফল|ডিম|মাছ|ডাল|দুধ|পানি|আয়রন|ফলিক|ক্যালসিয়াম|ভিটামিন|মেথি|দারুচিনি|লেবু|বাদাম|বীজ|চিনি|আমিষ)", unit):
            score += 1.8
        if "test" in aspects and re.search(r"(পরীক্ষা|টেস্ট|আল্ট্রা|USG|TSH|LH|FSH|AMH|OGTT|VIA|প্যাপ|স্ক্রিনিং|হরমোন|হিমোগ্লোবিন)", unit, re.IGNORECASE):
            score += 2.2
        if "danger" in aspects and re.search(r"(সতর্কতা|জরুরি|বিপদচিহ্ন|হাসপাতাল|অবিলম্বে|চিকিৎসক|ডাক্তার|গাইনি|৯৯৯)", unit):
            score += 2.0
        if is_lead:
            score += 0.3
        return score

    def extract_focused_answer(
        self,
        query: str,
        chunks: List[Dict[str, Any]],
        max_chars: int = 580,
    ) -> str:
        """
        Extracts a direct, question-focused answer from top retrieved chunks without repeating
        the user's question:
        - Returns focused English summaries when the query is genuinely English.
        - Elevates exact answer sentences (timing, safety verdict, test, food, action) directly
          to the lead position when answering targeted sub-questions.
        - Synthesizes uncovered secondary sub-topics from chunks[1:3] for multi-part questions.
        """
        if not chunks:
            return ""

        if self._looks_english(query):
            selected_en: List[str] = []
            for c in chunks[:3]:
                en_text = self._get_en_summary(c)
                if en_text and (not selected_en or (c.get("score", 0) >= 0.55 and len(" ".join(selected_en)) < 260)):
                    clean_en = en_text.strip()
                    if clean_en not in selected_en:
                        selected_en.append(clean_en)
                    # Only pull second doc if it has strong score gap closure and query looks multi-part
                    if len(selected_en) >= 1 and " and " not in query.lower():
                        break
            if selected_en:
                return " ".join(selected_en)[: max_chars + 150].strip()

        top_chunk = chunks[0]
        raw_ans = self._strip_qa_headers(top_chunk)
        if not raw_ans:
            return ""

        # Preserve full differential assessment checklist for unspecified belly pain safety
        norm_q = normalize_bangla_text(query)
        has_belly = any(w in norm_q for w in ("পেট", "তলপেট", "পেত")) and any(w in norm_q for w in ("ব্যথা", "কামড়", "চাবা", "মোচড়"))
        if top_chunk.get("id") == "abdominal_pain_differential_assessment_25" and has_belly:
            return raw_ans

        units = self._split_answer_units(raw_ans)
        if len(units) <= 1 and len(raw_ans) <= max_chars:
            primary_text = raw_ans
            primary_tokens = set(self._tokenize(primary_text))
        else:
            q_tokens = set(self._tokenize(query))
            aspects = self._detect_question_aspects(query)
            scored = [
                (idx, self._score_answer_unit(u, q_tokens, aspects, is_lead=(idx == 0)), u)
                for idx, u in enumerate(units)
            ]
            lead_score = scored[0][1]
            best_idx, best_score, _ = max(scored, key=lambda t: t[1])

            # Promote exact-matching unit to the very front when query targets a specific detail later in doc
            promote_best = best_idx > 0 and best_score >= lead_score + 1.8 and len(raw_ans) > 200
            chosen_indices: List[int] = []
            if promote_best:
                chosen_indices.append(best_idx)
            else:
                chosen_indices.append(0)

            ranked_rest = sorted((t for t in scored if t[0] not in chosen_indices), key=lambda t: t[1], reverse=True)
            cur_len = len(units[chosen_indices[0]])
            for idx, sc, u in ranked_rest:
                if sc <= 0 and len(chosen_indices) >= 2:
                    continue
                if cur_len + len(u) + 1 <= max_chars:
                    chosen_indices.append(idx)
                    cur_len += len(u) + 1
                elif len(chosen_indices) == 1 and cur_len < 160:
                    chosen_indices.append(idx)
                    cur_len += len(u) + 1
                    break

            # Keep chosen rest in natural reading order AFTER any promoted direct-answer sentence
            if promote_best:
                ordered = [chosen_indices[0]] + sorted(chosen_indices[1:])
                first_clean = re.sub(r"^[০-৯0-9]+[.)]\s*", "", units[ordered[0]])
                rest_parts = [units[i] for i in ordered[1:]]
                primary_text = "\n".join([first_clean] + rest_parts).strip()
            else:
                ordered = sorted(chosen_indices)
                primary_text = "\n".join(units[i] for i in ordered).strip()
            primary_tokens = set(self._tokenize(primary_text))

        # Compound multi-topic enhancement: pull uncovered sub-question sentence from secondary retrieved docs
        q_content = set(self._tokenize(query))
        uncovered = q_content - primary_tokens
        if uncovered and len(chunks) > 1 and len(primary_text) < max_chars + 40:
            aspects = self._detect_question_aspects(query)
            best_extra = ("", 0.0)
            for sec in chunks[1:3]:
                if sec.get("score", 0) < 0.50:
                    continue
                sec_raw = self._strip_qa_headers(sec)
                for su in self._split_answer_units(sec_raw):
                    su_tokens = set(self._tokenize(su))
                    cov = len(uncovered & su_tokens)
                    if cov >= 1:
                        sc = 2.5 * cov + (1.0 if ("test" in aspects and re.search(r"পরীক্ষা|টেস্ট|USG|TSH|AMH|VIA", su)) else 0.0)
                        clean_su = re.sub(r"^[০-৯0-9]+[.)]\s*", "", su)
                        if sc > best_extra[1] and clean_su not in primary_text and len(clean_su) <= 280:
                            best_extra = (clean_su, sc)
            if best_extra[0] and best_extra[1] >= 2.5:
                combined = f"{primary_text}\n{best_extra[0]}"
                if len(combined) <= max_chars + 160:
                    primary_text = combined

        return primary_text


rag_service = BanglaRAGService()

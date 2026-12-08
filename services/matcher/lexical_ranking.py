"""JDM-017 Option A / JDM-T14 (lexical_v1): deterministic BM25 lexical fallback ranker."""
from collections import Counter, defaultdict
import html
import math
import re

from bank_ranking import validated_ranking

LEXICAL_VERSION = "lexical_v1"

STOP_WORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has", "have",
    "in", "is", "of", "on", "or", "our", "that", "the", "their", "this", "to",
    "was", "we", "were", "will", "with", "you", "your",
})

_HTML_TAG_RE = re.compile(r"</?[a-zA-Z][^>]*>")
_TOKEN_RE = re.compile(r"[a-z0-9+#.]+")


def tokenize(text):
    """Lowercase alphanumeric tokenization preserving C++, C#, and Node.js-style terms."""
    if not isinstance(text, str) or not text:
        return []
    cleaned = _HTML_TAG_RE.sub(" ", html.unescape(text)).lower()
    tokens = []
    for raw in _TOKEN_RE.findall(cleaned):
        token = raw.strip(".").lstrip("#+")
        if not token or token in STOP_WORDS or not any(ch.isalnum() for ch in token):
            continue
        tokens.append(token)
    return tokens


def _candidate_text(row):
    text = row.get("text", "")
    if isinstance(text, dict):
        return " ".join(str(v) for v in text.values() if isinstance(v, str) and v)
    return text if isinstance(text, str) else ""


def score_candidates(post, rows, *, k1=1.5, b=0.75):
    """Score every candidate in [0, 1] using BM25 against title (2x) and description."""
    corpus_ids = list(rows)
    if not corpus_ids:
        return {}

    query_weights = Counter()
    for token in tokenize(post.get("title") or ""):
        query_weights[token] += 2
    for token in tokenize(post.get("description") or ""):
        query_weights[token] += 1

    if not query_weights:
        return {ident: 0.0 for ident in corpus_ids}

    doc_tfs = {}
    doc_lens = {}
    df = Counter()
    for ident in corpus_ids:
        tokens = tokenize(_candidate_text(rows[ident]))
        tf = Counter(tokens)
        doc_tfs[ident] = tf
        doc_lens[ident] = len(tokens)
        for token in tf:
            df[token] += 1

    n_docs = len(corpus_ids)
    avgdl = sum(doc_lens.values()) / n_docs
    if avgdl <= 0.0:
        return {ident: 0.0 for ident in corpus_ids}

    idf = {
        token: math.log(1.0 + (n_docs - df[token] + 0.5) / (df[token] + 0.5))
        for token in query_weights
        if df[token] > 0
    }
    if not idf:
        return {ident: 0.0 for ident in corpus_ids}

    raw = {}
    for ident in corpus_ids:
        dl = doc_lens[ident]
        if dl == 0:
            raw[ident] = 0.0
            continue
        tf = doc_tfs[ident]
        length_norm = 1.0 - b + b * (dl / avgdl)
        total = 0.0
        for token, q_weight in query_weights.items():
            freq = tf.get(token, 0)
            if freq:
                total += q_weight * idf[token] * (freq * (k1 + 1.0)) / (freq + k1 * length_norm)
        raw[ident] = total

    children = defaultdict(list)
    for ident, row in rows.items():
        if row["parent"]:
            children[row["parent"]].append(ident)

    propagated = {}

    def resolve(ident):
        if ident in propagated:
            return propagated[ident]
        kind = rows[ident]["kind"]
        child_scores = [resolve(child) for child in children.get(ident, [])]
        if kind == "category":
            value = max(child_scores, default=0.0)
        elif kind in ("role", "project"):
            value = max([raw[ident], *child_scores])
        else:
            value = raw[ident]
        propagated[ident] = value
        return value

    for ident in corpus_ids:
        resolve(ident)

    peak = max(propagated.values(), default=0.0)
    if peak <= 0.0:
        return {ident: 0.0 for ident in corpus_ids}
    return {ident: min(1.0, max(0.0, propagated[ident] / peak)) for ident in corpus_ids}


def lexical_rank(post, rows):
    """Produce a validated JDM-005 ranking summary from deterministic BM25 scores."""
    scores = score_candidates(post, rows)
    reply = {
        "stopReason": "tool_use",
        "output": {
            "message": {
                "content": [{
                    "toolUse": {
                        "name": "record_scores",
                        "input": {
                            "scores": [
                                {"id": ident, "parent": rows[ident]["parent"], "score": scores[ident]}
                                for ident in rows
                            ],
                        },
                    },
                }],
            },
        },
    }
    return validated_ranking(reply, rows)

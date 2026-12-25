"""Policy Q&A retrieval with citations.

A merchant's policy is a few pages of markdown, so we don't need a vector database: we split
it into sections (each `## Heading {#anchor}`), score sections with BM25 over stemmed tokens
and return the top hits with stable citation ids like `policy:return-window`. Swapping in
embeddings later only changes `search()`; the citation contract stays.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources

_STOP = set(
    "a an the and or of to in on for is are be can i my me we you your our it if with at by do does how what when "
    "this that from as will was have has not no yes there their them they please".split()
)
SYNONYMS = {
    "refund": ["return", "money"],
    "return": ["refund"],
    "ship": ["deliver", "shipping"],
    "deliver": ["ship", "shipping"],
    "broken": ["damaged", "defective"],
    "damage": ["damaged"],
    "sale": ["clearance", "final"],
    "abroad": ["international"],
    "canada": ["international"],
    "europe": ["international"],
    "lost": ["missing"],
    "missing": ["lost"],
    "late": ["shipping"],
}


def _stem(w: str) -> str:
    for suf in ("ing", "ed", "es", "s"):
        if len(w) > 4 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def tokenize(text: str) -> list[str]:
    words = [_stem(w) for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in _STOP]
    out = list(words)
    for w in words:
        out.extend(_stem(s) for s in SYNONYMS.get(w, []))
    return out


@dataclass(frozen=True)
class Section:
    id: str
    title: str
    text: str


@lru_cache
def load_policy(store_key: str) -> tuple[Section, ...]:
    md = resources.files("supportpilot.data.policies").joinpath(f"{store_key}.md").read_text("utf-8")
    sections = []
    for block in re.split(r"^## ", md, flags=re.M)[1:]:
        head, _, body = block.partition("\n")
        m = re.match(r"(.*?)\s*\{#([\w-]+)\}", head)
        title, anchor = (
            (m.group(1), m.group(2)) if m else (head.strip(), re.sub(r"\W+", "-", head.lower()).strip("-"))
        )
        sections.append(Section(f"policy:{anchor}", title.strip(), body.strip()))
    return tuple(sections)


def search(store_key: str, query: str, k: int = 3) -> list[dict]:
    sections = load_policy(store_key)
    docs = [tokenize(s.title + " " + s.title + " " + s.text) for s in sections]  # title counts double
    avgdl = sum(map(len, docs)) / max(len(docs), 1)
    q = set(tokenize(query))
    n = len(docs)
    scored = []
    for s, d in zip(sections, docs, strict=True):
        score = 0.0
        for term in q:
            tf = d.count(term)
            if not tf:
                continue
            df = sum(1 for dd in docs if term in dd)
            idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
            score += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * len(d) / avgdl))
        if score > 0:
            scored.append((score, s))
    scored.sort(key=lambda x: -x[0])
    return [
        {"citation": s.id, "title": s.title, "text": s.text, "score": round(sc, 3)} for sc, s in scored[:k]
    ]

"""Turn natural-language research questions into search-engine queries.

Sub-queries are full sentences ("How does PostgreSQL MVCC handle
concurrent updates?").  Keyword engines (Algolia, Wikipedia's CirrusSearch,
Stack Exchange) match every word, so a sentence usually finds nothing.
"""

from __future__ import annotations

import re

# Question, filler and generic verbs.
STOPWORDS = frozenset(
    """
    a about above after again against all am an and any are as at be because
    been before being below between both but by can could did do does doing
    down during each few for from further had has have having he her here hers
    how i if in into is it its itself just let me more most my no nor not now
    of off on once only or other our out over own same she should so some such
    than that the their them then there these they this those through to too
    under until up use used using very vs versus was we were what when where
    which while who whom why will with would you your compare comparison
    difference differences between best good explain work works
    allow allows allowing include includes including role roles play plays
    make makes help helps create creates way ways get gets kind kinds
    """.split()
)
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9+#.\-/]*")


def keywords(query: str, max_words: int = 8) -> list[str]:
    """Distinct lowercase content words of *query*, in order."""
    out: list[str] = []
    for token in _TOKEN.findall(query):
        word = token.strip(".-/").lower()
        if len(word) < 2 or word in STOPWORDS or word in out:
            continue
        out.append(word)
    return out[:max_words]


def _is_technical(token: str) -> bool:
    """Product names, acronyms and code-like words: PostgreSQL, MVCC, C++,
    node.js, HTTP/2, k8s."""
    if any(c.isdigit() for c in token) or any(c in "+#./" for c in token):
        return True
    if len(token) >= 3 and token.isupper():
        return True
    return any(c.isupper() for c in token[1:]) and any(c.islower() for c in token)


def key_terms(query: str, max_terms: int = 3) -> list[str]:
    """The few words most likely to find relevant pages, in query order.

    Technical-looking words come first; the rest are filled with the
    longest remaining content words.
    """
    seen: set[str] = set()
    technical: list[tuple[int, str]] = []
    plain: list[tuple[int, str]] = []
    for index, token in enumerate(_TOKEN.findall(query)):
        cleaned = token.strip(".-/")
        word = cleaned.lower()
        if len(word) < 2 or word in STOPWORDS or word in seen:
            continue
        seen.add(word)
        (technical if _is_technical(cleaned) else plain).append((index, word))
    chosen = technical[:max_terms]
    chosen += sorted(plain, key=lambda p: (-len(p[1]), p[0]))[: max_terms - len(chosen)]
    return [word for _, word in sorted(chosen)]


def search_phrase(query: str, max_terms: int = 3) -> str:
    """*query* itself when it is already short, else its key terms."""
    if len(keywords(query)) <= max_terms:
        return query.strip()
    return " ".join(key_terms(query, max_terms)) or query.strip()

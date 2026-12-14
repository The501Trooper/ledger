"""Turn a raw bank description into a stable merchant key for grouping and matching.

Deterministic and idempotent. Strips Chase prefixes, IDs, phone numbers, dates, store
numbers, URLs and a trailing US state code. City names are kept (we cannot reliably
tell them apart from merchant words). Rules use starts_with to cover city variants.
"""

import re

from ledger.money import collapse_ws

# Bump when the output changes; stored keys are recomputed on startup (labels/keys.py).
NORMALIZER_VERSION = 2

US_STATES = frozenset(
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH "  # noqa: SIM905
    "NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC".split()
)
_ORIG_CO = re.compile(r"^ORIG CO NAME:\s*(.*?)\s+CO ENTRY DESCR:", re.S)
# A description that starts with a domain names the merchant by it: keep the bare name.
_LEADING_DOMAIN = re.compile(r"^([A-Z0-9][A-Z0-9-]*)\.(?:COM|NET|ORG|IO)\b\S*")
_PREFIX = re.compile(r"^(?:POS DEBIT|POS CREDIT|DEBIT CARD PURCHASE|RECURRING CARD PURCHASE)\s+")
_REMOVE = [
    re.compile(r"TRANSACTION#:\s*\d+"),
    re.compile(r"\b(?:PPD|WEB|CCD|TEL|IND) ID:\s*\S+"),
    re.compile(r"HTTPS?://\S+"),
    re.compile(r"\S+\.(?:COM|NET|ORG|IO)(?:/\S*)?(?=\s|$)"),
    re.compile(r"\b\d{3}[-.]\d{3}[-.]\d{4}\b"),
    re.compile(r"\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b"),
    re.compile(r"#\s*\d+"),
]
_WORD_WITH_DIGIT = re.compile(r"\b\w*\d\w*\b")
_EDGE_PUNCT = "*#-.:/"


def normalize_match_key(v: str) -> str:
    """The one normalizer for a loan's payment match key, stored and previewed alike: the
    same form as `transactions.normalized_key`, so a stored key prefixes the rows it names."""
    return normalize_description(" ".join(v.split()))


def normalize_description(raw: str) -> str:
    s = collapse_ws(raw.upper())
    if not s:
        return ""
    m = _ORIG_CO.match(s)
    if m:
        s = m.group(1)
    s = _PREFIX.sub("", s)
    s = _LEADING_DOMAIN.sub(r"\1", s)
    for pattern in _REMOVE:
        s = pattern.sub(" ", s)
    s = _WORD_WITH_DIGIT.sub(lambda w: " " if len(w.group()) >= 3 else w.group(), s)
    tokens = [t.strip(_EDGE_PUNCT) for t in s.split()]
    tokens = [t for t in tokens if t]
    if len(tokens) > 1 and tokens[-1] in US_STATES:
        tokens.pop()
    result = " ".join(tokens)
    return result or collapse_ws(raw.upper())

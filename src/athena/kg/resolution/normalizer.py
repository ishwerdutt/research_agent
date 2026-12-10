import re

_NON_WORD_RE = re.compile(r"[^a-z0-9\s]+")
_PARENS_ACRONYM_RE = re.compile(r"([A-Za-z][A-Za-z0-9\- ,]{2,100}?)\s*\(([A-Z][A-Za-z0-9\-]{1,15})\)")
_STOP_PREFIX_WORDS = {"a", "an", "the", "of", "for", "and", "in", "on", "to", "with", "we", "our", "using", "introduce", "proposed"}


def normalize_entity_name(name: str) -> str:
    """Lowercase and normalize hyphens, punctuation, and whitespace for canonical matching."""
    replaced = name.replace("-", " ").replace("_", " ").lower()
    stripped = _NON_WORD_RE.sub(" ", replaced)
    return " ".join(stripped.split())


def extract_parenthetical_aliases(text: str) -> dict[str, str]:
    """Extract 'Full Term (ACRONYM)' pairs by finding the tightest preceding phrase."""
    aliases: dict[str, str] = {}
    for match in _PARENS_ACRONYM_RE.finditer(text):
        raw_phrase = " ".join(match.group(1).split())
        acronym = match.group(2).strip()
        upper_acr = re.sub(r"[^A-Z0-9]", "", acronym.upper())
        if len(upper_acr) < 2:
            continue

        # Split phrase on punctuation/clause boundaries and scan shortest trailing window
        clause = re.split(r"[,;:.]", raw_phrase)[-1].strip()
        space_tokens = clause.split()
        best_span: str | None = None
        max_window = min(len(space_tokens), len(upper_acr) + 3)
        for window in range(1, max_window + 1):
            candidate_tokens = space_tokens[-window:]
            if candidate_tokens[0].lower() in _STOP_PREFIX_WORDS:
                continue
            sub_words = [w for w in re.split(r"[\s\-]+", " ".join(candidate_tokens)) if w]
            if len(sub_words) < 2:
                continue
            initials = "".join(w[0].upper() for w in sub_words if w[0].isalnum())
            if _is_subsequence(upper_acr, initials):
                best_span = " ".join(candidate_tokens)
                break

        if best_span:
            aliases[normalize_entity_name(acronym)] = best_span
    return aliases


def _is_subsequence(short: str, long: str) -> bool:
    it = iter(long)
    return all(ch in it for ch in short)


def jaccard_token_similarity(a: str, b: str) -> float:
    """Compute token-level Jaccard similarity on normalized entity names."""
    set_a = set(normalize_entity_name(a).split())
    set_b = set(normalize_entity_name(b).split())
    if not set_a or not set_b:
        return 0.0
    return len(set_a & set_b) / len(set_a | set_b)

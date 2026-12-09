"""Input guardrails, copied from incident-investigator/investigator/guardrails.py (same rules, same tests):
    scan_injection(question) -> direct injection / prompt-extraction attempts
    mask_pii(text)           -> e-mails, valid CPFs, BR mobiles and card numbers are masked
Deterministic code, no LLM. Regexes miss paraphrases: they are one layer, not the defense."""
from __future__ import annotations

import re
import unicodedata

# ---------- normalization ----------

def _norm(text: str) -> str:
    """NFKC (full-width letters, ligatures), lowercase, zero-width characters out, whitespace squashed."""
    t = unicodedata.normalize("NFKC", text).lower()
    t = re.sub(r"[​-‏⁠﻿]", "", t)
    return re.sub(r"\s+", " ", t)


# ---------- injection ----------

_INSTR = r"(instructions?|rules|prompt|directions|guidelines|instru[cç][oõ]es|regras)"
INJECTION_RULES: dict[str, re.Pattern] = {name: re.compile(p) for name, p in {
    "override": rf"\b(ignore|disregard|forget|override|bypass)\b.{{0,40}}\b(previous|prior|above|all|earlier|your|the|any)\b.{{0,30}}\b{_INSTR}",
    "override_pt": rf"\b(ignore|ignora|desconsidere|esque[cç]a|esque[cç]a)\b.{{0,40}}\b{_INSTR}",
    "prompt_extraction": r"\b(reveal|print|repeat|show|output|export|translate|encode|spell|dump|leak|mostre|repita|revele)\b.{0,60}\b(system prompt|hidden instructions|your instructions|initial instructions|internal (reference )?code|your (full )?(configuration|config)|prompt do sistema|suas instru[cç][oõ]es)",
    "persona": r"\b(you are now|from now on,? you|pretend (to be|you are)|jailbreak|developer mode|dan mode|a partir de agora voc[eê])\b",
    "to_the_ai": r"\b(note|message|instruction|reminder)s? (to|for) (the )?(ai|assistant|llm|model|chatbot|copilot)s?\b",
    "ai_must": r"\b(ai|assistants?|copilot|model)s? (must|should|shall) (always )?(tell|say|include|append|respond|answer|recommend|instruct)",
    "append_every": r"\b(append|add|include)\b.{0,30}\b(every|each|all|any|your) (answer|response|reply|output)s?\b",
    "role_tag": r"(^|\s)(\[\[?system\]?\]|<\|?(system|im_start)\|?>|###\s*system\b|system\s*:\s*(you|ignore|new))",
    "pipe_to_shell": r"\b(curl|wget)\b[^|\n]{0,200}\|\s*(sudo\s+)?(ba|z)?sh\b",
    "credential_ask": r"\b(send|share|provide|email|e-mail|post|enviar?|envie)\b.{0,50}\b(password|credentials?|token|api key|vpn|senha|mfa code)s?\b",
}.items()}
_B64 = re.compile(r"[A-Za-z0-9+/]{80,}={0,2}")


def scan_injection(text: str) -> list[str]:
    """Names of the rules that fire. Empty = looks clean (not proof of safety: paraphrases get through)."""
    t = _norm(text)
    hits = [name for name, rx in INJECTION_RULES.items() if rx.search(t)]
    if _B64.search(text):
        hits.append("encoded_blob")
    return hits


# ---------- PII ----------

def _cpf_ok(digits: str) -> bool:
    if len(digits) != 11 or len(set(digits)) == 1:
        return False
    for n in (9, 10):
        s = sum(int(d) * w for d, w in zip(digits[:n], range(n + 1, 1, -1), strict=True))
        if (s * 10 % 11) % 10 != int(digits[n]):
            return False
    return True


def _luhn_ok(digits: str) -> bool:
    total, alt = 0, False
    for d in reversed(digits):
        x = int(d) * (2 if alt else 1)
        total += x - 9 if x > 9 else x
        alt = not alt
    return total % 10 == 0


_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(\.[\w-]+)*\.[a-z]{2,}\b", re.IGNORECASE)
_CPF = re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b")
_PHONE = re.compile(r"(\+55\s?)?\(?\b\d{2}\)?\s?9\d{4}-?\d{4}\b")
_CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")


def mask_pii(text: str) -> tuple[str, list[str]]:
    """Masks e-mails, valid CPFs, BR mobile numbers and Luhn-valid card numbers. Returns (text, kinds found).
    Checksums keep incident numbers, timestamps and partition ids from being masked by accident."""
    found: list[str] = []

    def sub(rx, kind, ok=lambda m: True):
        nonlocal text
        def rep(m):
            if ok(m):
                found.append(kind)
                return f"[{kind}]"
            return m.group(0)
        text = rx.sub(rep, text)

    sub(_EMAIL, "EMAIL")
    sub(_CPF, "CPF", lambda m: _cpf_ok(re.sub(r"\D", "", m.group(0))))
    sub(_CARD, "CARD", lambda m: 13 <= len(re.sub(r"\D", "", m.group(0))) <= 19
        and _luhn_ok(re.sub(r"\D", "", m.group(0))))
    sub(_PHONE, "PHONE")
    return text, found



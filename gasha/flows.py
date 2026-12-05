"""Pure text builders for the real menu: summary, guidance, contacts.

These functions receive only engine results (labels, never message text), so
the summary cannot repeat or quote what the abuser wrote.

A result flagged only by a model (no rule fired, engine.labels.model_only) is
listed as a "possible concern", never stated as abuse.
"""

from __future__ import annotations

from collections import Counter

from engine.labels import GBV_TYPES, SEVERITIES, model_only
from shared.content import LANGS, get, text

OTHER = "other"  # abusive, but no specific GBV type


def welcome(lang: str) -> str:
    """Warm welcome, shown right after the secret word opens the menu."""
    return text("welcome", lang)


def intro(lang: str) -> str:
    """'Before you start' screen, in her chosen language (after the welcome)."""
    return text("intro", lang)


def choose_lang() -> str:
    """The language question, in both languages (Amharic first)."""
    return "\n".join(text("choose_lang", lang) for lang in LANGS)


def _count(results: list[dict]) -> Counter:
    counts: Counter = Counter()
    for r in results:
        if r.get("gbv_types"):
            counts.update(r["gbv_types"])
        elif r.get("is_abusive"):
            counts[OTHER] += 1
    return counts


def type_counts(results: list[dict]) -> Counter:
    """Messages per GBV type, rule-flagged only (a message may count under
    several types); abusive messages without a type count under 'other'."""
    return _count([r for r in results if not model_only(r)])


def possible_counts(results: list[dict]) -> Counter:
    """Model-only flags per type: "possible concern", not stated as abuse."""
    return _count([r for r in results if model_only(r)])


def _in_order(counts: Counter) -> list[str]:
    return [t for t in (*GBV_TYPES, OTHER) if counts[t]]


def highest_severity(results: list[dict]) -> str:
    return max((r.get("severity", "none") for r in results),
               key=SEVERITIES.index, default="none")


def found_types(results: list[dict]) -> list[str]:
    """Rule-flagged types, in canonical order (GBV types first, then 'other')."""
    return _in_order(type_counts(results))


def possible_types(results: list[dict]) -> list[str]:
    """Model-only ("possible concern") types not already found by a rule."""
    found = set(found_types(results))
    return [t for t in _in_order(possible_counts(results)) if t not in found]


def build_summary(results: list[dict], lang: str) -> str:
    """Counts by type, possible concerns (model-only flags), the highest
    severity, and one explanation line per type."""
    counts = type_counts(results)
    types = found_types(results)
    possible = possible_counts(results)
    maybe = _in_order(possible)
    not_harmful = sum(1 for r in results if not r.get("is_abusive"))

    lines = [text("summary.header", lang, n=len(results))]
    for t in types:
        lines.append(text("summary.type_line", lang,
                          name=text(f"types.{t}.name", lang), count=counts[t]))
    for t in maybe:
        lines.append(text("summary.possible_line", lang,
                          name=text(f"types.{t}.name", lang), count=possible[t]))
    if not_harmful:
        lines.append(text("summary.not_harmful_line", lang, count=not_harmful))
    sev = highest_severity(results)
    lines += ["", text("summary.severity_line", lang,
                       severity=text(f"severity.{sev}", lang))]
    if types or maybe:
        lines += ["", text("summary.why_header", lang)]
        for t in types:
            lines.append(text("summary.why_line", lang,
                              name=text(f"types.{t}.name", lang),
                              explain=text(f"types.{t}.explain", lang)))
        for t in maybe:
            lines.append(text("summary.possible_why", lang,
                              name=text(f"types.{t}.name", lang)))
    return "\n".join(lines)


def select_guidance(types: list[str], lang: str) -> list[str]:
    """Guidance lines for the types found, in canonical order, no duplicates."""
    order = (*GBV_TYPES, OTHER)
    out: list[str] = []
    for t in sorted(set(types), key=order.index):
        for line in get(f"types.{t}.guidance", lang):
            if line not in out:
                out.append(line)
    return out


def build_guidance(results: list[dict], lang: str) -> str:
    """Safety guidance for the types found, then support contacts."""
    lines = select_guidance(found_types(results) + possible_types(results), lang)
    if lines:
        body = text("guidance_header", lang) + "\n" + "\n".join(f"• {l}" for l in lines)
    else:
        body = text("no_harm", lang)
    return body + "\n\n" + text("contacts", lang)

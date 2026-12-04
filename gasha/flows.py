"""Pure text builders for the real menu: summary, guidance, contacts.

These functions receive only engine results (labels, never message text), so
the summary cannot repeat or quote what the abuser wrote.
"""

from __future__ import annotations

from collections import Counter

from engine.labels import GBV_TYPES, SEVERITIES
from shared.content import LANGS, get, text

OTHER = "other"  # abusive, but no specific GBV type


def intro(langs=LANGS) -> str:
    """'Before you start' screen, in both languages (shown before she picks one)."""
    return "\n\n".join(text("intro", lang) for lang in langs)


def type_counts(results: list[dict]) -> Counter:
    """Messages per GBV type (a message may count under several types);
    abusive messages without a type count under 'other'."""
    counts: Counter = Counter()
    for r in results:
        if r.get("gbv_types"):
            counts.update(r["gbv_types"])
        elif r.get("is_abusive"):
            counts[OTHER] += 1
    return counts


def highest_severity(results: list[dict]) -> str:
    return max((r.get("severity", "none") for r in results),
               key=SEVERITIES.index, default="none")


def found_types(results: list[dict]) -> list[str]:
    """Types found, in canonical order (GBV types first, then 'other')."""
    counts = type_counts(results)
    return [t for t in (*GBV_TYPES, OTHER) if counts[t]]


def build_summary(results: list[dict], lang: str) -> str:
    """Counts by type, the highest severity, and one explanation line per type."""
    counts = type_counts(results)
    types = found_types(results)
    not_harmful = sum(1 for r in results if not r.get("is_abusive"))

    lines = [text("summary.header", lang, n=len(results))]
    for t in types:
        lines.append(text("summary.type_line", lang,
                          name=text(f"types.{t}.name", lang), count=counts[t]))
    if not_harmful:
        lines.append(text("summary.not_harmful_line", lang, count=not_harmful))
    sev = highest_severity(results)
    lines += ["", text("summary.severity_line", lang,
                       severity=text(f"severity.{sev}", lang))]
    if types:
        lines += ["", text("summary.why_header", lang)]
        for t in types:
            lines.append(text("summary.why_line", lang,
                              name=text(f"types.{t}.name", lang),
                              explain=text(f"types.{t}.explain", lang)))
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
    lines = select_guidance(found_types(results), lang)
    if lines:
        body = text("guidance_header", lang) + "\n" + "\n".join(f"• {l}" for l in lines)
    else:
        body = text("no_harm", lang)
    return body + "\n\n" + text("contacts", lang)

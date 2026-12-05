"""Which words of a message made the rules fire (for highlighting).

Used only through classify(text, context, highlights=True). Rules work on a
normalised, transliterated copy of the text, so spans cannot be read off the
regexes directly. Instead each word of the ORIGINAL text is probed with the
rules alone (no model):

- leave-one-out: without this word, an abuse reason disappears
  (catches combinations: exposure word + condition, a spaced phone number);
- alone: this word by itself fires an abuse reason
  (catches repeated words: "kill ... kill");
- a reason no single word explains (a repeated phrase): the shortest runs
  of up to MAX_RUN words that fire it on their own.

Best effort: highlighting helps an admin read the message; it never changes
the classification. Returns character spans
into the original text, so nothing is copied out of it here.
"""

from __future__ import annotations

import re

from engine import rules
from engine.normalize import prepare

MAX_WORDS = 150  # longer messages: only the "alone" probe (cost is one rules pass per word)
MAX_RUN = 6  # longest run of words tried for a reason no single word explains
_WORD = re.compile(r"\S+")
_TRIM = "\"'“”‘’«»„()[]{}.,;:!?።፣፤፥፦፧፨…-"


def _abuse_reasons(text: str, context: str | None) -> set[str]:
    return {r for r in rules.detect(prepare(text), context).reasons if r in rules.ABUSE_REASONS}


def _trim(text: str, start: int, end: int) -> tuple[int, int]:
    while start < end and text[start] in _TRIM:
        start += 1
    while end > start and text[end - 1] in _TRIM:
        end -= 1
    return start, end


def trigger_spans(text: str, context: str | None = None) -> list[tuple[int, int]]:
    """(start, end) character spans of the words in `text` that trigger rules."""
    base = _abuse_reasons(text, context)
    if not base:
        return []
    words = list(_WORD.finditer(text))
    marked: set[int] = set()  # word indexes
    covered: set[str] = set()  # reasons explained by a marked word
    for i, m in enumerate(words):
        alone = _abuse_reasons(m.group(), context) & base
        dropped = set()
        if not alone and len(words) <= MAX_WORDS:
            dropped = base - _abuse_reasons(text[:m.start()] + " " + text[m.end():], context)
        if alone or dropped:
            marked.add(i)
            covered |= alone | dropped
    # A repeated phrase ("I will kill you, I will kill you"): no single word
    # matters, so mark the shortest runs of words that fire a reason alone.
    for reason in sorted(base - covered):
        for size in range(2, min(MAX_RUN, len(words)) + 1):
            runs = [range(i, i + size) for i in range(len(words) - size + 1)
                    if reason in _abuse_reasons(
                        text[words[i].start():words[i + size - 1].end()], context)]
            if runs:
                marked.update(j for run in runs for j in run)
                break
    spans = []
    for i in sorted(marked):
        m = words[i]
        start, end = _trim(text, m.start(), m.end())
        spans.append((start, end) if start < end else (m.start(), m.end()))
    return spans

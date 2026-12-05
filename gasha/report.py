"""Evidence PDF, built in memory (only with her consent).

    pdf: bytes = build_pdf(items, include_text=True)

Nothing is written to disk: the PDF is built in a BytesIO and returned as
bytes; Gasha sends it and drops it. All labels come from content/{am,en}.yaml
(`report:`); the PDF is bilingual ("Amharic / English").

Contents: title, generated time (Addis Ababa, UTC+3), a short neutral intro,
then per message (in time order): received time, GBV type, severity, the
SHA-256 of the original text (UTF-8) and, unless include_text=False (hashes
only), the text itself; an escalation timeline marking where severity rises;
on every page a footer with EWLA 7711, police 991 and "This report was
created by the person it concerns."

Fonts (assets/fonts/, SIL OFL 1.1): Noto Sans Ethiopic for Ge'ez, Noto Sans
for Latin script, digits and punctuation (the Ethiopic font has no Latin).
Text is split into runs by script so each run uses the right font. The fonts
have no emoji, so emoji are written as a word in brackets ("🔪" -> "[ቢላዋ /
knife]", names in content `report.emoji`, else the Unicode name); the SHA-256
is still of the original text. Other scripts may show as blank boxes.

An item may have no text (a message saved from a group by Zebegna: Gasha
only gets its fingerprint); the PDF then says so instead of the text.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.pdfmetrics import registerFontFamily
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

from engine.labels import GBV_TYPES, SEVERITIES, model_only
from shared.content import get, text

FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"
FONTS = {  # registered name -> file
    "NotoSans": "NotoSans-Regular.ttf",
    "NotoSans-Bold": "NotoSans-Bold.ttf",
    "NotoEthiopic": "NotoSansEthiopic-Regular.ttf",
    "NotoEthiopic-Bold": "NotoSansEthiopic-Bold.ttf",
}
EAT = timezone(timedelta(hours=3), "EAT")  # Ethiopia, UTC+3 (no daylight saving)
# Ethiopic, Ethiopic Supplement, Ethiopic Extended, Ethiopic Extended-A
_ETHIOPIC = re.compile("([ሀ-᎟ⶀ-⷟꬀-꬯]+)")
MARGIN = 18 * mm
FOOTER_HEIGHT = 16 * mm


# Emoji, pictographs, dingbats, arrows/symbols used as emoji, flags.
_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\u2190-\u21FF"
                    "\u2300-\u23FF\u3030\u303D\u3297\u3299\u00A9\u00AE\u203C\u2049\u2122\u2139]")
_JOINERS = re.compile("[\uFE0E\uFE0F\u200D\u20E3\U0001F3FB-\U0001F3FF]")  # variation, ZWJ, skin tone


@dataclass
class ReportItem:
    """One saved message. `text` is the original text exactly as received,
    or None when only its fingerprint is known (`digest`, from a group)."""
    received_at: datetime
    text: str | None
    result: dict  # classify() result
    digest: str | None = None  # SHA-256 when there is no text

    @property
    def fingerprint(self) -> str:
        return self.digest if self.text is None else sha256(self.text)


def sha256(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


@lru_cache(maxsize=1)
def register_fonts() -> None:
    for name, file in FONTS.items():
        path = FONT_DIR / file
        if not path.exists():
            raise FileNotFoundError(f"font missing: {path} (see assets/fonts/)")
        pdfmetrics.registerFont(TTFont(name, str(path)))
    for family in ("NotoSans", "NotoEthiopic"):  # so <b> picks the bold file
        registerFontFamily(family, normal=family, bold=f"{family}-Bold", italic=family,
                           boldItalic=f"{family}-Bold")


def markup(s: str, bold: bool = False) -> str:
    """Paragraph markup: XML-escaped, Ge'ez runs in the Ethiopic font, line
    breaks kept. The paragraph's own font (Noto Sans) covers the rest."""
    eth = "NotoEthiopic-Bold" if bold else "NotoEthiopic"
    parts = []
    for i, part in enumerate(_ETHIOPIC.split(s)):
        if not part:
            continue
        part = escape(part)
        parts.append(f'<font name="{eth}">{part}</font>' if i % 2 else part)
    return "".join(parts).replace("\n", "<br/>")


def emoji_word(ch: str) -> str:
    """'[ቢላዋ / knife]' for a known emoji, else '[<unicode name>]'."""
    names = {lang: get("report.emoji", lang) for lang in ("am", "en")}
    if ch in names["en"]:
        return f"[{names['am'][ch]} / {names['en'][ch]}]"
    return f"[{unicodedata.name(ch, 'emoji').lower()}]"


def replace_emoji(s: str) -> str:
    """Emoji -> a word in brackets (the PDF fonts have no emoji glyphs).
    Joiners, variation selectors and skin tones are dropped."""
    return _EMOJI.sub(lambda m: emoji_word(m.group(0)), _JOINERS.sub("", s))


def both(key: str, **fmt) -> str:
    """'Amharic / English' for a report label."""
    return f"{text(f'report.{key}', 'am', **fmt)} / {text(f'report.{key}', 'en', **fmt)}"


def fmt_time(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(EAT).strftime("%Y-%m-%d %H:%M:%S") + " (UTC+3)"


def type_label(result: dict) -> str:
    """GBV type names in both languages; model-only flags marked as possible."""
    if not result.get("is_abusive"):
        return "—"
    types = [t for t in result.get("gbv_types") or [] if t in GBV_TYPES] or ["other"]
    label = ", ".join(f"{text(f'types.{t}.name', 'am')} / {text(f'types.{t}.name', 'en')}"
                      for t in types)
    if model_only(result):
        label += f" ({both('possible')})"
    return label


def severity_of(result: dict) -> str:
    sev = result.get("severity") if result.get("is_abusive") else "none"
    return sev if sev in SEVERITIES else "none"


def severity_label(sev: str) -> str:
    return f"{text(f'severity.{sev}', 'am')} / {text(f'severity.{sev}', 'en')}"


def _styles() -> dict[str, ParagraphStyle]:
    base = ParagraphStyle("base", fontName="NotoSans", fontSize=9.5, leading=14)
    return {
        "base": base,
        "title": ParagraphStyle("title", base, fontName="NotoSans-Bold", fontSize=17, leading=23,
                                spaceAfter=4),
        "meta": ParagraphStyle("meta", base, fontSize=9, textColor=HexColor("#555555"), spaceAfter=8),
        "h2": ParagraphStyle("h2", base, fontName="NotoSans-Bold", fontSize=12, leading=17,
                             spaceBefore=10, spaceAfter=4),
        "h3": ParagraphStyle("h3", base, fontName="NotoSans-Bold", fontSize=10.5, leading=15,
                             spaceBefore=8, spaceAfter=2),
        "hash": ParagraphStyle("hash", base, fontSize=8, leading=11),
        "quote": ParagraphStyle("quote", base, leftIndent=8, borderPadding=(4, 4, 4, 6),
                                backColor=HexColor("#f3f3f3"), spaceBefore=3, spaceAfter=4),
        "footer": ParagraphStyle("footer", base, fontSize=8, leading=11, textColor=HexColor("#444444")),
    }


def _field(label_key: str, value: str, st: ParagraphStyle) -> Paragraph:
    return Paragraph(f"<b>{markup(both(label_key), bold=True)}:</b> {markup(value)}", st)


def timeline(items: list[ReportItem]) -> list[tuple[int, ReportItem, bool]]:
    """(number, item, severity rises) in time order. "Rises": higher than the
    message before it."""
    out, prev = [], None
    for n, item in enumerate(sorted(items, key=lambda i: _aware(i.received_at)), 1):
        rank = SEVERITIES.index(severity_of(item.result))
        out.append((n, item, prev is not None and rank > prev))
        prev = rank
    return out


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def build_pdf(items: list[ReportItem], include_text: bool = True,
              now: datetime | None = None) -> bytes:
    """The evidence PDF as bytes (built in memory, never written to disk)."""
    register_fonts()
    st = _styles()
    generated = now or datetime.now(EAT)
    steps = timeline(items)

    story = [
        Paragraph(markup(both("title"), bold=True), st["title"]),
        Paragraph(markup(f"{both('generated')}: {fmt_time(generated)}"), st["meta"]),
        Paragraph(markup(text("report.intro", "am")), st["base"]),
        Spacer(1, 4),
        Paragraph(markup(text("report.intro", "en")), st["base"]),
    ]
    if not include_text:
        story += [Spacer(1, 4), Paragraph(markup(both("hashes_only")), st["base"])]

    story.append(Paragraph(markup(both("messages"), bold=True), st["h2"]))
    for n, item, _ in steps:
        story += [
            Paragraph(markup(both("item", n=n), bold=True), st["h3"]),
            _field("received", fmt_time(item.received_at), st["base"]),
            _field("type", type_label(item.result), st["base"]),
            _field("severity", severity_label(severity_of(item.result)), st["base"]),
            _field("sha256", item.fingerprint or "—", st["hash"]),
        ]
        if include_text and item.text is None:
            story.append(_field("text", both("from_group"), st["base"]))
        elif include_text:
            story += [Paragraph(f"<b>{markup(both('text'), bold=True)}:</b>", st["base"]),
                      Paragraph(markup(replace_emoji(item.text)) or "—", st["quote"])]

    story.append(Paragraph(markup(both("timeline"), bold=True), st["h2"]))
    for n, item, rises in steps:
        line = (f"{n}. {fmt_time(item.received_at)} — {type_label(item.result)} — "
                f"{severity_label(severity_of(item.result))}")
        body = markup(line)
        if rises:
            body += f" <b>— {markup(both('rises'), bold=True)}</b>"
        story.append(Paragraph(body, st["base"]))

    def footer(canvas, doc) -> None:
        lines = [text("report.contacts", "am") + "  |  " + text("report.contacts", "en"),
                 text("report.created_by", "am"), text("report.created_by", "en"),
                 both("page", n=doc.page)]
        p = Paragraph("<br/>".join(markup(x) for x in lines), st["footer"])
        width = doc.pagesize[0] - 2 * MARGIN
        _, h = p.wrap(width, FOOTER_HEIGHT * 2)
        canvas.saveState()
        canvas.setStrokeColor(HexColor("#999999"))
        canvas.line(MARGIN, MARGIN + h + 3, doc.pagesize[0] - MARGIN, MARGIN + h + 3)
        p.drawOn(canvas, MARGIN, MARGIN - 4)
        canvas.restoreState()

    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN,
                            topMargin=MARGIN, bottomMargin=MARGIN + FOOTER_HEIGHT + 6 * mm,
                            title="Evidence report", author="", subject="", creator="",
                            producer="")
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()

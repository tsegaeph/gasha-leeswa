"""Three fictional demo cases (DASHBOARD_DEMO=1). Fake numbers (0911-000-xxx),
fictional usernames, made-up evidence text: no real data."""

from __future__ import annotations

from datetime import datetime, timedelta

from dashboard.store import CaseStore

DEMO_REFS = ("GSH-DEMO0001", "GSH-DEMO0002", "GSH-DEMO0003")


def _request(ref, need, urgency, window, contact, summary, evidence, created) -> dict:
    method = "callback" if contact["method"] == "phone" else "telegram_message"
    return {"ref": ref, "need": need, "urgency": urgency,
            "safe_contact": {"method": method, "window": window},
            "abuse_summary": summary, "evidence_shared": evidence,
            "consent": {"referral": True, "evidence": evidence},
            "created_at": created.replace(microsecond=0).isoformat(), "contact": contact}


def demo_pdf() -> bytes:
    """An evidence PDF built from fictional messages (gasha/report.py)."""
    from gasha.report import ReportItem, build_pdf

    at = datetime(2026, 12, 4, 21, 5).astimezone()
    threat = {"is_abusive": True, "gbv_types": ["threat"], "severity": "high", "confidence": "high",
              "reasons": ["threat_phrase"]}
    dox = {"is_abusive": True, "gbv_types": ["doxxing"], "severity": "high", "confidence": "high",
           "reasons": ["phone_number"]}
    items = [ReportItem(at, "[DEMO] I know where you live. You will regret this 🔪", threat),
             ReportItem(at + timedelta(minutes=7), "[DEMO] everyone will have your number: 0911-000-999", dox)]
    return build_pdf(items, include_text=True)


def seed(store: CaseStore, users: list[str]) -> None:
    now = store.clock()
    store.add(_request("GSH-DEMO0001", "protection", "immediate", "17:00-20:00",
                       {"method": "phone", "value": "+251911000101"},
                       {"threat": 3, "doxxing": 1, "severity": "high"}, True, now - timedelta(minutes=12)))
    try:
        store.add_evidence("GSH-DEMO0001", demo_pdf())
    except Exception:  # noqa: BLE001 - the demo works without its PDF
        pass
    store.add(_request("GSH-DEMO0002", "counselling", "soon", "12:00-17:00",
                       {"method": "username", "value": "@demo_case_two"},
                       {"sexual_harassment": 2, "severity": "medium"}, False, now - timedelta(hours=3)))
    store.add(_request("GSH-DEMO0003", "legal", "soon", "08:00-12:00", {"method": "gasha"},
                       {"blackmail": 1, "gendered_insult": 2, "severity": "high"}, False,
                       now - timedelta(days=2)))
    if users:
        who = users[0]
        store.assign("GSH-DEMO0002", who)
        store.set_status("GSH-DEMO0002", who, "accepted", "Demo: case accepted.")
        store.assign("GSH-DEMO0003", who)
        for status in ("accepted", "contacted", "in_progress", "follow_up", "closed"):
            store.set_status("GSH-DEMO0003", who, status, f"Demo: moved to {status}.")

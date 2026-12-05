"""Cases in memory only (a restart forgets everything). Nothing is written
to disk.

- Contact details (her @username / phone number) and evidence PDFs are
  encrypted with Fernet (FERNET_KEY). The contact is shown masked
  (09••••••67, @ha•••) until the assigned caseworker reveals it; every
  reveal is audit-logged. Closing a case deletes the contact.
- Evidence (only with her consent) can be deleted by a caseworker and is
  deleted automatically 30 days after upload.
- Status workflow: New -> Accepted -> Contacted -> Support in progress ->
  Follow-up -> Closed (one step forward, or Close from any open status).
  Every change needs a short note, without identifying details.
- Audit log per case: who, what, when. Cases are identified by ref only.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable

from cryptography.fernet import Fernet

from shared.contact import contains_pii, mask
from shared.referral_schema import GBV_TYPES, SEVERITIES

EAT = timezone(timedelta(hours=3), "EAT")
STATUSES = ("new", "accepted", "contacted", "in_progress", "follow_up", "closed")
OPEN = STATUSES[:-1]
IN_PROGRESS = STATUSES[1:-1]
URGENCY_ORDER = {"immediate": 0, "soon": 1, "within_24h": 2, "this_week": 3}
EVIDENCE_TTL = timedelta(days=30)
NOTE_MAX = 500
SYSTEM = "system"


def now_eat() -> datetime:
    return datetime.now(EAT)


class CaseError(Exception):
    """A refused action. `key`: dashboard.errors.<key> in content/*.yaml."""

    def __init__(self, key: str):
        super().__init__(key)
        self.key = key


@dataclass
class AuditEntry:
    at: datetime
    who: str
    action: str  # dashboard.audit.<action> in content/*.yaml
    detail: str = ""  # a status, a short note (never contact details)


@dataclass
class Case:
    ref: str
    received_at: datetime
    created_at: str
    need: str
    urgency: str
    window: str
    safe_method: str  # telegram_message / callback
    contact_method: str  # gasha / username / phone
    contact_masked: str  # "" for gasha
    abuse: dict[str, int]
    severity: str
    consent_referral: bool
    consent_evidence: bool
    evidence_shared: bool
    status: str = "new"
    assigned_to: str | None = None
    audit: list[AuditEntry] = field(default_factory=list)
    _contact: bytes | None = field(default=None, repr=False)  # Fernet token
    _evidence: bytes | None = field(default=None, repr=False)  # Fernet token
    evidence_at: datetime | None = None
    evidence_size: int = 0
    evidence_gone: str | None = None  # "deleted" / "expired" once removed

    @property
    def has_contact(self) -> bool:
        return self._contact is not None

    @property
    def has_evidence(self) -> bool:
        return self._evidence is not None

    @property
    def is_open(self) -> bool:
        return self.status != "closed"

    def next_statuses(self) -> list[str]:
        """Allowed next statuses: one step forward, or closed."""
        if not self.is_open:
            return []
        nxt = STATUSES[STATUSES.index(self.status) + 1]
        return [nxt] if nxt == "closed" else [nxt, "closed"]

    def public(self) -> dict:
        """The contract fields plus status, without contact details or evidence."""
        return {
            "ref": self.ref, "need": self.need, "urgency": self.urgency,
            "safe_contact": {"method": self.safe_method, "window": self.window},
            "abuse_summary": {**{t: n for t, n in self.abuse.items() if n}, "severity": self.severity},
            "evidence_shared": self.evidence_shared,
            "consent": {"referral": self.consent_referral, "evidence": self.consent_evidence},
            "created_at": self.created_at,
            "contact": {"method": self.contact_method, "masked": self.contact_masked},
            "status": self.status, "evidence": "yes" if self.has_evidence else "no",
            "received_at": self.received_at.isoformat(),
        }


class CaseStore:
    def __init__(self, key: bytes | None = None, clock: Callable[[], datetime] = now_eat,
                 evidence_ttl: timedelta = EVIDENCE_TTL):
        self.fernet = Fernet(key or Fernet.generate_key())
        self.clock = clock
        self.evidence_ttl = evidence_ttl
        self._cases: dict[str, Case] = {}
        self._lock = threading.RLock()

    # ---------- intake (API) ----------

    def add(self, req: dict) -> tuple[Case, bool]:
        """A validated referral (shared.referral_schema). Returns (case,
        created); the same ref again is a client retry: (existing, False)."""
        with self._lock:
            if req["ref"] in self._cases:
                return self._cases[req["ref"]], False
            contact = req.get("contact") or {"method": "gasha"}
            value = contact.get("value")
            summary = req["abuse_summary"]
            case = Case(
                ref=req["ref"], received_at=self.clock(), created_at=req["created_at"],
                need=req["need"], urgency=req["urgency"], window=req["safe_contact"]["window"],
                safe_method=req["safe_contact"]["method"], contact_method=contact["method"],
                contact_masked=mask(contact["method"], value),
                abuse={t: int(summary.get(t, 0)) for t in GBV_TYPES}, severity=summary["severity"],
                consent_referral=req["consent"]["referral"], consent_evidence=req["consent"]["evidence"],
                evidence_shared=req["evidence_shared"],
                _contact=self.fernet.encrypt(value.encode()) if value else None)
            self._log(case, SYSTEM, "received")
            self._cases[case.ref] = case
            return case, True

    def add_evidence(self, ref: str, pdf: bytes) -> Case:
        with self._lock:
            case = self._need(ref)
            if not case.consent_evidence:
                raise CaseError("no_evidence_consent")
            case._evidence = self.fernet.encrypt(pdf)
            case.evidence_at, case.evidence_size, case.evidence_gone = self.clock(), len(pdf), None
            self._log(case, SYSTEM, "evidence_received")
            return case

    # ---------- reading ----------

    def get(self, ref: str) -> Case | None:
        with self._lock:
            return self._cases.get(ref)

    def _need(self, ref: str) -> Case:
        case = self._cases.get(ref)
        if case is None:
            raise CaseError("unknown_case")
        return case

    def all(self) -> list[Case]:
        with self._lock:
            return list(self._cases.values())

    def counts(self) -> dict[str, int]:
        cases = self.all()
        return {"new": sum(c.status == "new" for c in cases),
                "in_progress": sum(c.status in IN_PROGRESS for c in cases),
                "closed": sum(c.status == "closed" for c in cases)}

    def query(self, status: str = "open", need: str = "", urgency: str = "",
              ref: str = "") -> list[Case]:
        """Filtered cases, sorted by urgency (immediate first), then by time
        received (oldest first, so nobody waits longest)."""
        out = []
        for c in self.all():
            if status == "open" and not c.is_open:
                continue
            if status not in ("open", "all", "") and c.status != status:
                continue
            if need and c.need != need:
                continue
            if urgency and c.urgency != urgency:
                continue
            if ref and ref.strip().upper() not in c.ref:
                continue
            out.append(c)
        return sorted(out, key=lambda c: (URGENCY_ORDER.get(c.urgency, 9), c.received_at))

    # ---------- caseworker actions ----------

    def assign(self, ref: str, who: str) -> Case:
        with self._lock:
            case = self._need(ref)
            if not case.is_open:
                raise CaseError("closed")
            if case.assigned_to != who:
                previous = case.assigned_to
                case.assigned_to = who
                self._log(case, who, "assigned", previous or "")
            return case

    def set_status(self, ref: str, who: str, status: str, note: str) -> Case:
        note = (note or "").strip()
        with self._lock:
            case = self._need(ref)
            if case.assigned_to != who:
                raise CaseError("not_assigned")
            if status not in case.next_statuses():
                raise CaseError("bad_status")
            if not note:
                raise CaseError("note_required")
            if len(note) > NOTE_MAX:
                raise CaseError("note_too_long")
            if contains_pii(note):
                raise CaseError("note_identifying")
            old, case.status = case.status, status
            self._log(case, who, "status", f"{old} → {status}: {note}")
            if status == "closed" and case._contact is not None:
                case._contact = None
                self._log(case, SYSTEM, "contact_deleted_closed")
            return case

    def reveal_contact(self, ref: str, who: str) -> str:
        with self._lock:
            case = self._need(ref)
            if case.assigned_to != who:
                raise CaseError("not_assigned")
            if case._contact is None:
                raise CaseError("no_contact")
            self._log(case, who, "contact_revealed")
            return self.fernet.decrypt(case._contact).decode()

    def evidence(self, ref: str, who: str, download: bool = False) -> bytes:
        with self._lock:
            case = self._need(ref)
            if not case.consent_evidence or case._evidence is None:
                raise CaseError("no_evidence")
            self._log(case, who, "evidence_downloaded" if download else "evidence_viewed")
            return self.fernet.decrypt(case._evidence)

    def delete_evidence(self, ref: str, who: str) -> Case:
        with self._lock:
            case = self._need(ref)
            if case._evidence is None:
                raise CaseError("no_evidence")
            case._evidence, case.evidence_gone = None, "deleted"
            self._log(case, who, "evidence_deleted")
            return case

    def log_message(self, ref: str, who: str, delivered: bool) -> None:
        with self._lock:
            case = self._need(ref)
            self._log(case, who, "message_delivered" if delivered else "message_failed")

    # ---------- housekeeping ----------

    def sweep(self) -> list[str]:
        """Delete evidence older than the TTL; return the refs touched."""
        now, gone = self.clock(), []
        with self._lock:
            for case in self._cases.values():
                if case._evidence is not None and now - case.evidence_at >= self.evidence_ttl:
                    case._evidence, case.evidence_gone = None, "expired"
                    self._log(case, SYSTEM, "evidence_expired")
                    gone.append(case.ref)
        return gone

    def _log(self, case: Case, who: str, action: str, detail: str = "") -> None:
        case.audit.append(AuditEntry(self.clock(), who, action, detail))


def max_count(case: Case) -> int:
    return max([n for n in case.abuse.values()] + [1])


SEVERITY_RANK = {s: i for i, s in enumerate(SEVERITIES)}

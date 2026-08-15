from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.db.models import utc_now
from app.db.models_audit import AuditLogEntry

ZERO_HASH = "0" * 64


def compute_entry_hash(
    timestamp: datetime, event_type: str, payload_json: dict, prev_hash: str
) -> str:
    # SQLite round-trips DateTime(timezone=True) as naive (drops the UTC
    # offset), which would otherwise make the recomputed hash diverge from
    # the stored one after the ORM session expires and reloads the row.
    # Every timestamp in this table is UTC by construction (utc_now()), so
    # normalizing naive datetimes to UTC here is safe and keeps the hash
    # stable across write and verify regardless of backend/session state.
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    else:
        timestamp = timestamp.astimezone(timezone.utc)
    timestamp_iso = timestamp.isoformat(timespec="microseconds")
    payload_str = json.dumps(payload_json, sort_keys=True, separators=(",", ":"), default=str)
    raw = f"{timestamp_iso}|{event_type}|{payload_str}|{prev_hash}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def append_audit_entry(
    session: Session, run_id: str, event_type: str, payload: dict
) -> AuditLogEntry:
    if session.bind.dialect.name == "postgresql":
        # Transaction-scoped: released on commit/rollback. Serializes
        # concurrent writers for the same run_id so a race between, say, a
        # node write and a human-decision write can't read the same "latest
        # entry" and fork the chain. SQLite has no equivalent — it already
        # serializes writes at the file level, so this is a no-op there.
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:rid))"),
            {"rid": run_id},
        )

    latest = session.execute(
        select(AuditLogEntry)
        .where(AuditLogEntry.run_id == run_id)
        .order_by(AuditLogEntry.id.desc())
        .limit(1)
    ).scalar_one_or_none()
    prev_hash = latest.entry_hash if latest is not None else ZERO_HASH

    # Normalize through the same json.dumps/loads round-trip that JSONB
    # storage performs, so the hashed form matches what verify_chain reads
    # back later — no drift from key ordering, tuples, etc.
    payload = json.loads(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    )

    timestamp = utc_now()
    entry_hash = compute_entry_hash(timestamp, event_type, payload, prev_hash)

    entry = AuditLogEntry(
        run_id=run_id,
        timestamp=timestamp,
        event_type=event_type,
        payload_json=payload,
        prev_hash=prev_hash,
        entry_hash=entry_hash,
    )
    session.add(entry)
    session.flush()
    return entry


def verify_chain(session: Session, run_id: str) -> tuple[bool, int | None]:
    entries = (
        session.execute(
            select(AuditLogEntry)
            .where(AuditLogEntry.run_id == run_id)
            .order_by(AuditLogEntry.id.asc())
        )
        .scalars()
        .all()
    )

    expected_prev = ZERO_HASH
    for entry in entries:
        expected_hash = compute_entry_hash(
            entry.timestamp, entry.event_type, entry.payload_json, entry.prev_hash
        )
        if entry.prev_hash != expected_prev or entry.entry_hash != expected_hash:
            return False, entry.id
        expected_prev = entry.entry_hash

    return True, None

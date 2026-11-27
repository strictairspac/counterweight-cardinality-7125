from time import time
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from src.domain.reports import (
    DEFAULT_BATCH,
    InvalidReport,
    MissingNumbers,
    ReportConflict,
    ReportLedger,
    normalize_submission,
)
from src.models.supplier_reports import supplier_handoffs, supplier_report_conflicts, supplier_reports
from .audit import record


def extract_report_items(body: Any) -> list[dict[str, Any]]:
    if isinstance(body, list):
        return [item for item in body if isinstance(item, dict)]
    if not isinstance(body, dict):
        raise InvalidReport("报号内容必须是对象或对象数组")

    number_keys = ("number", "report_no", "report_number", "sequence", "seq", "no", "num",
                   "index", "idx", "报号", "号码", "序号", "id")
    is_submission = any(body.get(key) is not None for key in number_keys)
    if is_submission:
        return [body]

    for key in ("reports", "submissions", "records", "entries", "items", "报数记录", "报告", "来件"):
        if key in body and isinstance(body[key], list):
            return [item for item in body[key] if isinstance(item, dict)]
    return [body]


def receive(db, body: Any, actor: str, default_batch: str | None = None) -> dict[str, Any]:
    items = extract_report_items(body)
    if not items:
        raise InvalidReport("没有可受理的报号记录")

    now = int(time())
    results = []
    conflicts = []
    accepted = 0
    duplicates = 0

    for raw_item in items:
        raw = dict(raw_item)
        if default_batch and not any(key in raw for key in ("batch", "batch_id", "lot", "lot_id", "批次", "批号")):
            raw["batch"] = default_batch
        submission = normalize_submission(raw, default_batch=default_batch or DEFAULT_BATCH)
        batch = submission["batch"]
        number = submission["number"]
        digest = submission["fingerprint"]

        existing = db.execute(
            select(supplier_reports).where(
                supplier_reports.c.batch == batch,
                supplier_reports.c.report_no == number,
            )
        ).mappings().first()

        if existing is not None:
            if existing["content_hash"] == digest:
                duplicates += 1
                results.append({"status": "duplicate", "duplicate": True, "conflict": False,
                                "batch": batch, "number": number})
                continue

            db.execute(supplier_report_conflicts.insert().values(
                batch=batch, report_no=number, content_hash=digest, payload=submission["raw"],
                reason=f"同号内容与首次受理记录 {existing['content_hash'][:12]} 不同",
                actor=actor, created_at=now,
            ))
            conflict = {"status": "conflict", "duplicate": False, "conflict": True,
                        "batch": batch, "number": number,
                        "stored_hash": existing["content_hash"], "incoming_hash": digest}
            conflicts.append(conflict)
            results.append(conflict)
            continue

        try:
            db.execute(supplier_reports.insert().values(
                batch=batch, report_no=number, content_hash=digest, payload=submission["raw"],
                actor=actor, created_at=now,
            ))
        except IntegrityError:
            # 并发同号重试：另一个事务已经插入时，回查并按幂等/冲突处理。
            existing = db.execute(
                select(supplier_reports).where(
                    supplier_reports.c.batch == batch,
                    supplier_reports.c.report_no == number,
                )
            ).mappings().one()
            if existing["content_hash"] != digest:
                raise ReportConflict(batch, number, existing["content_hash"], digest)
            duplicates += 1
            results.append({"status": "duplicate", "duplicate": True, "conflict": False,
                            "batch": batch, "number": number})
        else:
            accepted += 1
            results.append({"status": "accepted", "duplicate": False, "conflict": False,
                            "batch": batch, "number": number})

    if results:
        first_batch = results[0]["batch"]
        record(db, "receive_supplier_reports", actor, "supplier_batch", first_batch)

    return {
        "accepted": accepted,
        "duplicates": duplicates,
        "conflicts": len(conflicts),
        "conflict_details": conflicts,
        "results": results,
    }


def load_ledger(db, batch: str) -> ReportLedger:
    ledger = ReportLedger()
    rows = db.execute(
        select(supplier_reports).where(supplier_reports.c.batch == batch).order_by(supplier_reports.c.report_no)
    ).mappings()
    for row in rows:
        ledger.receive(row["payload"])

    conflict_rows = db.execute(
        select(supplier_report_conflicts).where(supplier_report_conflicts.c.batch == batch)
    ).mappings()
    state = ledger._state(batch)  # noqa: SLF001 - persistence adapter rebuilds aggregate state
    for row in conflict_rows:
        state.conflict_attempts.setdefault(row["report_no"], []).append({
            "fingerprint": row["content_hash"],
            "reason": row["reason"],
        })
    return ledger


def require_known_batch(db, batch: str):
    exists = db.execute(
        select(supplier_reports.c.id).where(supplier_reports.c.batch == batch).limit(1)
    ).first()
    handed = db.execute(
        select(supplier_handoffs.c.id).where(supplier_handoffs.c.batch == batch).limit(1)
    ).first()
    if exists is None and handed is None:
        raise HTTPException(404, "没有这个供货批次的报号记录")


def preview(db, batch: str, end: int | None = None) -> dict[str, Any]:
    require_known_batch(db, batch)
    ledger = load_ledger(db, batch)
    return ledger.handoff(batch=batch, end=end)


def issue(db, batch: str, end: int, actor: str) -> dict[str, Any]:
    require_known_batch(db, batch)
    existing = db.execute(
        select(supplier_handoffs).where(
            supplier_handoffs.c.batch == batch,
            supplier_handoffs.c.end_no == end,
        )
    ).mappings().first()
    if existing is not None:
        return existing["snapshot"]

    ledger = load_ledger(db, batch)
    try:
        snapshot = ledger.issue(batch=batch, end=end)
    except MissingNumbers as exc:
        raise HTTPException(409, {"message": str(exc), "missing": exc.missing}) from exc
    except ReportConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except InvalidReport as exc:
        raise HTTPException(422, str(exc)) from exc

    db.execute(supplier_handoffs.insert().values(
        batch=batch, end_no=end, digest=snapshot["digest"], snapshot=snapshot,
        actor=actor, created_at=int(time()),
    ))
    record(db, "issue_supplier_handoff", actor, "supplier_batch", f"{batch}:{end}")
    return snapshot


def list_batches(db) -> list[dict[str, Any]]:
    report_rows = db.execute(select(
        supplier_reports.c.batch,
    ).distinct()).scalars().all()
    handoff_rows = db.execute(select(
        supplier_handoffs.c.batch,
        supplier_handoffs.c.end_no,
        supplier_handoffs.c.digest,
        supplier_handoffs.c.created_at,
    )).mappings().all()
    handoffs_by_batch: dict[str, list[dict[str, Any]]] = {}
    for row in handoff_rows:
        handoffs_by_batch.setdefault(row["batch"], []).append({
            "end": row["end_no"], "digest": row["digest"], "created_at": row["created_at"],
        })
    batches = sorted(set(report_rows) | set(handoffs_by_batch))
    return [{"batch": batch, "handoffs": handoffs_by_batch.get(batch, [])} for batch in batches]

from time import time

from fastapi import HTTPException
from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError

from src.constants.job_state import JobState
from src.models.reviews import reviews
from . import audit, runs


def get(db, run_id):
    row = db.execute(select(reviews).where(reviews.c.run_id == run_id)).mappings().first()
    return dict(row) if row else None


def sign(db, run_id, data, actor):
    run = runs.get(db, run_id)
    if run["status"] != JobState.DONE:
        raise HTTPException(409, "批次执行成功后才能签核")
    result = run.get("result") or {}
    report_handoff = result.get("report_handoff") if isinstance(result, dict) else None
    if isinstance(result, dict) and (
        result.get("handoff_allowed") is False
        or (isinstance(report_handoff, dict) and (report_handoff.get("缺号") or report_handoff.get("conflicts")))
    ):
        raise HTTPException(409, "报号末号未收齐或存在冲突，补齐后才能签署证明")
    try:
        db.execute(insert(reviews).values(run_id=run_id, note=data.note, actor=actor, created_at=int(time())))
    except IntegrityError as exc:
        raise HTTPException(409, "该批次已经签核") from exc
    audit.record(db, "review", actor, "run", run_id)
    return get(db, run_id)

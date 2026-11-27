from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Response
from sqlalchemy.exc import IntegrityError

from src.config.resources import engine
from src.controllers.access import identity, operator, operator_or_reviewer
from src.domain.reports import ReportLedger, InvalidReport, ReportConflict, find_end_number
from src.services import cases as cases_service
from src.services import supplier_reports as service

router = APIRouter(tags=["SupplierReports"])


def _raise_for_conflicts(result: dict[str, Any]):
    if result.get("conflicts"):
        raise HTTPException(status_code=409, detail=result)


def _body_end(payload: dict[str, Any] | None) -> int | None:
    if not payload:
        return None
    end = find_end_number(payload)
    if end is not None:
        return end
    for key in ("end", "end_no", "endNo"):
        if payload.get(key) is not None:
            return int(payload[key])
    return None


def _submit(body: Any, response: Response, actor: str, batch: str | None = None):
    try:
        with engine.begin() as db:
            result = service.receive(db, body, actor, default_batch=batch)
    except ReportConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except InvalidReport as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    _raise_for_conflicts(result)
    response.status_code = 201 if result["accepted"] and not result["duplicates"] else 200
    return result


@router.post("/supplier-reports", dependencies=[Depends(operator)])
@router.post("/reports", dependencies=[Depends(operator)])
@router.post("/intake/reports", dependencies=[Depends(operator)])
def receive_reports(response: Response, body: Any = Body(...), user=Depends(operator)):
    return _submit(body, response, user["username"])


@router.get("/supplier-reports", dependencies=[Depends(identity)])
@router.get("/reports", dependencies=[Depends(identity)])
@router.get("/intake/reports", dependencies=[Depends(identity)])
def list_reports():
    with engine.connect() as db:
        return service.list_batches(db)


@router.post("/supplier-reports/batches/{batch}/reports", dependencies=[Depends(operator)])
@router.post("/supplier-reports/{batch}/reports", dependencies=[Depends(operator)])
@router.post("/reports/batches/{batch}/reports", dependencies=[Depends(operator)])
@router.post("/reports/{batch}/reports", dependencies=[Depends(operator)])
@router.post("/intake/batches/{batch}/reports", dependencies=[Depends(operator)])
@router.post("/batches/{batch}/reports", dependencies=[Depends(operator)])
def receive_batch_report(batch: str, response: Response, body: Any = Body(...), user=Depends(operator)):
    return _submit(body, response, user["username"], batch)


@router.get("/supplier-reports/batches/{batch}", dependencies=[Depends(identity)])
@router.get("/supplier-reports/{batch}/state", dependencies=[Depends(identity)])
@router.get("/reports/batches/{batch}", dependencies=[Depends(identity)])
@router.get("/reports/{batch}/state", dependencies=[Depends(identity)])
@router.get("/report-intake/batches/{batch}", dependencies=[Depends(identity)])
@router.get("/batches/{batch}", dependencies=[Depends(identity)])
def batch_state(batch: str, end: int | None = None):
    with engine.connect() as db:
        return service.preview(db, batch, end)


@router.post("/supplier-reports/batches/{batch}/handoff", dependencies=[Depends(identity)])
@router.post("/supplier-reports/{batch}/handoff", dependencies=[Depends(identity)])
@router.post("/reports/{batch}/handoff", dependencies=[Depends(identity)])
def preview_handoff(batch: str, end: int | None = None, payload: dict[str, Any] | None = Body(default=None)):
    end = end or _body_end(payload)
    with engine.connect() as db:
        return service.preview(db, batch, end)


@router.post("/supplier-reports/batches/{batch}/issue", status_code=201, dependencies=[Depends(operator_or_reviewer)])
@router.post("/supplier-reports/{batch}/issue", status_code=201, dependencies=[Depends(operator_or_reviewer)])
@router.post("/reports/{batch}/issue", status_code=201, dependencies=[Depends(operator_or_reviewer)])
def issue_handoff(batch: str, end: int | None = None, body: dict[str, Any] | None = Body(default=None),
                  user=Depends(operator_or_reviewer)):
    end = end or _body_end(body)
    if end is None:
        raise HTTPException(422, "交接必须提供末号 end/末号")
    with engine.begin() as db:
        try:
            snapshot = service.issue(db, batch, end, user["username"])
        except IntegrityError as exc:
            raise HTTPException(409, "该末号交接单已存在或报号冲突") from exc
    return snapshot


def _case_batch(case_id: int) -> str:
    return f"case:{case_id}"


@router.post("/cases/{case_id}/reports", status_code=201)
def receive_case_report(case_id: int, response: Response, body: Any = Body(...), user=Depends(operator)):
    with engine.connect() as db:
        cases_service.get(db, case_id)
    return _submit(body, response, user["username"], _case_batch(case_id))


@router.get("/cases/{case_id}/reports", dependencies=[Depends(identity)])
def case_report_state(case_id: int, end: int | None = None):
    batch = _case_batch(case_id)
    with engine.connect() as db:
        cases_service.get(db, case_id)
        try:
            return service.preview(db, batch, end)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
    return ReportLedger().handoff(batch=batch, end=end or 0)


@router.post("/cases/{case_id}/reports/issue", status_code=201)
def issue_case_report(case_id: int, end: int | None = None,
                      body: dict[str, Any] | None = Body(default=None), user=Depends(operator_or_reviewer)):
    end = end or _body_end(body)
    if end is None:
        raise HTTPException(422, "交接必须提供末号 end/末号")
    batch = _case_batch(case_id)
    with engine.begin() as db:
        cases_service.get(db, case_id)
        return service.issue(db, batch, end, user["username"])

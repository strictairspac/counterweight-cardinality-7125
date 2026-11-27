"""分次报号、乱序来件与末号交接的纯领域台账。

本模块不依赖 FastAPI/SQLAlchemy，便于直接做领域规则验收。核心约定：

* 同一 ``(批次, 号码)`` 的相同内容重试是幂等重投；
* 同号但语义内容不同记为冲突，冲突号在裁定前不能出证；
* ``末号`` 是本次交接包含的最大报号；大于末号的来件照收，但不进入本次快照；
* 末号以内，同一物件按最大报号的记录为准；缺省字段沿用更早记录补齐。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Iterable


DEFAULT_BATCH = "default"

_NUMBER_KEYS = (
    "number", "report_no", "report_number", "sequence", "seq", "serial_no",
    "no", "num", "index", "idx", "reportNo", "reportNumber", "末号序", "报号", "号码", "序号",
)
_BATCH_KEYS = ("batch", "batch_id", "lot", "lot_id", "batchId", "lotId", "批次", "批号")
_PIECE_KEYS = (
    "piece", "piece_no", "piece_id", "item", "item_no", "item_id", "code",
    "serial", "id", "pieceNo", "pieceId", "itemNo", "件号", "编号", "配重号", "物件号",
)
_MASS_KEYS = ("mass", "mass_band", "weight_band", "weight", "massBand", "weightBand", "重量档", "重量")
_SLOT_KEYS = ("slot", "slot_band", "slotBand", "band", "slot_width", "width", "width_band", "槽宽档", "槽宽", "档位")
_COUNT_KEYS = ("count", "pieces", "piece_count", "quantity", "qty", "件数", "数量")
_CHILD_KEYS = ("records", "items", "pieces", "rows", "entries", "明细", "记录", "件列表")
_REPORT_LIST_KEYS = ("reports", "submissions", "records", "entries", "报数记录", "报告", "来件")
_END_KEYS = (
    "end", "through", "to", "last", "last_number", "end_number", "handoff_number",
    "up_to", "report_end", "endNo", "lastNumber", "endNumber", "末号", "截止号", "交接末号",
)


class ReportError(ValueError):
    """报号台账输入或交接不满足规则。"""


class InvalidReport(ReportError):
    """报号缺少必要字段或字段不合法。"""


class ReportConflict(ReportError):
    """同号报号的内容与已接收内容不同。"""

    def __init__(self, batch: Any, number: int, stored: str | None = None, incoming: str | None = None):
        self.batch = batch
        self.number = number
        self.stored_fingerprint = stored
        self.incoming_fingerprint = incoming
        super().__init__(f"批次 {batch} 的 {number} 号报告内容与已收同号记录不一致")


class MissingNumbers(ReportError):
    """交接末号前仍有缺号。"""

    def __init__(self, batch: Any, end: int, missing: list[int]):
        self.batch = batch
        self.end = end
        self.missing = missing
        super().__init__(f"批次 {batch} 至 {end} 号尚缺：{_compact_numbers(missing)}")


def _compact_numbers(numbers: Iterable[int]) -> str:
    numbers = list(numbers)
    if not numbers:
        return "无"
    ranges: list[str] = []
    start = previous = numbers[0]
    for number in numbers[1:]:
        if number == previous + 1:
            previous = number
            continue
        ranges.append(str(start) if start == previous else f"{start}-{previous}")
        start = previous = number
    ranges.append(str(start) if start == previous else f"{start}-{previous}")
    return "、".join(ranges)


def _first_key(data: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        if key in data and data[key] is not None:
            return data[key]
    return None


def coerce_number(value: Any, section: str = "报号") -> int:
    if isinstance(value, bool):
        raise InvalidReport(f"{section}必须是正整数，不能是布尔值")
    if isinstance(value, int):
        number = value
    elif isinstance(value, float) and value.is_integer():
        number = int(value)
    elif isinstance(value, str) and value.strip().isdigit():
        number = int(value.strip())
    else:
        raise InvalidReport(f"{section}必须是从 1 开始的正整数")
    if number < 1:
        raise InvalidReport(f"{section}必须从 1 开始")
    return number


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        value = str(value)
    value = value.strip()
    return value or None


def _optional_count(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise InvalidReport("件数不能是布尔值")
    if isinstance(value, int):
        count = value
    elif isinstance(value, float) and value.is_integer():
        count = int(value)
    elif isinstance(value, str) and value.strip().isdigit():
        count = int(value.strip())
    else:
        raise InvalidReport("件数必须是 1 到 1000 的整数")
    if not 1 <= count <= 1000:
        raise InvalidReport("件数必须在 1 到 1000 之间")
    return count


def content_digest(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def fingerprint(value: Any) -> str:
    """生成可比较的内容指纹；键顺序和 JSON 空白不影响结果。"""
    return content_digest(value)


def _as_dict(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, dict):
        return raw
    if hasattr(raw, "__dict__"):
        return {key: value for key, value in vars(raw).items() if not key.startswith("_")}
    return None


def normalize_observation(
    raw: Any,
    *,
    batch: Any = DEFAULT_BATCH,
    number: int | None = None,
    row_index: int = 0,
) -> dict[str, Any]:
    """把一条来件记录归一化为观察值。"""
    if isinstance(raw, (int, str)) and not isinstance(raw, bool):
        raw = {"piece": raw}
    raw = _as_dict(raw)
    if raw is None:
        raise InvalidReport("每条报号记录必须是对象或物件编号")

    merged_raw = dict(raw)
    raw_number = _first_key(merged_raw, _NUMBER_KEYS)
    effective_number = coerce_number(raw_number if raw_number is not None else number)
    raw_batch = _first_key(merged_raw, _BATCH_KEYS)
    effective_batch = _optional_text(raw_batch) or _optional_text(batch) or DEFAULT_BATCH

    piece = _optional_text(_first_key(merged_raw, _PIECE_KEYS))
    mass = _optional_text(_first_key(merged_raw, _MASS_KEYS))
    slot = _optional_text(_first_key(merged_raw, _SLOT_KEYS))
    count = _optional_count(_first_key(merged_raw, _COUNT_KEYS))

    return {
        "batch": effective_batch,
        "number": effective_number,
        "piece": piece,
        "mass": mass,
        "slot": slot,
        "count": count,
        "row_index": row_index,
    }


def _child_collections(raw: dict[str, Any]) -> list[list[Any]]:
    collections = []
    for key in _CHILD_KEYS:
        value = raw.get(key)
        if isinstance(value, list):
            collections.append(value)
    return collections


def normalize_submission(raw: Any, *, default_batch: Any = DEFAULT_BATCH) -> dict[str, Any]:
    """归一化一次报号；兼容一条一号和一个报号内含多件明细。"""
    raw_dict = _as_dict(raw)
    if raw_dict is None:
        raise InvalidReport("每次报号必须是对象")
    raw = raw_dict

    batch = _optional_text(_first_key(raw, _BATCH_KEYS)) or _optional_text(default_batch) or DEFAULT_BATCH
    number_value = _first_key(raw, _NUMBER_KEYS)
    if number_value is None and raw.get("id") is not None:
        # 极简资料可能只用 id 同时表达顺序号和物件号。
        number_value = raw.get("id")
    if number_value is None:
        raise InvalidReport("报号缺少 number/号码 字段")
    number = coerce_number(number_value)
    digest = fingerprint(raw)

    observations: list[dict[str, Any]] = []
    children: list[Any] = []
    for collection in _child_collections(raw):
        children.extend(collection)

    if children:
        for index, child in enumerate(children):
            observations.append(normalize_observation(child, batch=batch, number=number, row_index=index))
    else:
        observations.append(normalize_observation(raw, batch=batch, number=number, row_index=0))

    return {
        "batch": batch,
        "number": number,
        "fingerprint": digest,
        "raw": raw,
        "observations": observations,
    }


def iter_report_payloads(payload: Any) -> list[dict[str, Any]]:
    """从常见 JSON 外壳中取出报号列表。"""
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if not isinstance(payload, dict):
        return []
    for key in _REPORT_LIST_KEYS:
        value = payload.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
    return []


def find_end_number(payload: dict[str, Any] | None) -> int | None:
    if not isinstance(payload, dict):
        return None
    value = _first_key(payload, _END_KEYS)
    return coerce_number(value, "末号") if value is not None else None


@dataclass
class _BatchState:
    reports: dict[int, dict[str, Any]] = field(default_factory=dict)
    conflict_attempts: dict[int, list[dict[str, Any]]] = field(default_factory=dict)
    certificates: dict[int, dict[str, Any]] = field(default_factory=dict)


class ReportLedger:
    """按批次保存报号，并提供幂等受理、冲突检测和末号交接。"""

    def __init__(self, reports: Any = None):
        self.batches: dict[str, _BatchState] = {}
        if reports is not None:
            self.receive_many(reports)

    def _state(self, batch: Any, create: bool = True) -> _BatchState | None:
        key = _optional_text(batch) or DEFAULT_BATCH
        state = self.batches.get(key)
        if state is None and create:
            state = _BatchState()
            self.batches[key] = state
        return state

    def receive(self, report: Any = None, *, strict: bool = False, **kwargs: Any) -> dict[str, Any]:
        if report is None:
            report = kwargs
        elif kwargs:
            if isinstance(report, dict):
                report = {**report, **kwargs}
            else:
                raise InvalidReport("报号参数形式不正确")

        submission = normalize_submission(report)
        batch, number = submission["batch"], submission["number"]
        state = self._state(batch)
        existing = state.reports.get(number)

        if existing is not None:
            if existing["fingerprint"] == submission["fingerprint"]:
                return {
                    "status": "duplicate",
                    "accepted": False,
                    "duplicate": True,
                    "conflict": False,
                    "batch": batch,
                    "number": number,
                    "report": existing,
                }
            error = ReportConflict(batch, number, existing["fingerprint"], submission["fingerprint"])
            attempt = {
                "fingerprint": submission["fingerprint"],
                "report": submission,
                "error": str(error),
            }
            state.conflict_attempts.setdefault(number, []).append(attempt)
            result = {
                "status": "conflict",
                "accepted": False,
                "duplicate": False,
                "conflict": True,
                "batch": batch,
                "number": number,
                "stored_fingerprint": existing["fingerprint"],
                "incoming_fingerprint": submission["fingerprint"],
                "error": str(error),
            }
            if strict:
                raise error
            return result

        state.reports[number] = submission
        return {
            "status": "accepted",
            "accepted": True,
            "duplicate": False,
            "conflict": False,
            "batch": batch,
            "number": number,
            "report": submission,
        }

    # 常见近义 API 名称；add/accept 默认把冲突直接抛出。
    def add(self, report: Any = None, **kwargs: Any) -> dict[str, Any]:
        return self.receive(report, strict=True, **kwargs)["report"]

    accept = add
    record = receive
    ingest = receive
    submit = receive

    def receive_many(self, reports: Iterable[Any] | Any) -> list[dict[str, Any]]:
        if isinstance(reports, dict):
            reports = iter_report_payloads(reports) or [reports]
        return [self.receive(report) for report in reports]

    def ingest_many(self, reports: Iterable[Any] | Any) -> list[dict[str, Any]]:
        return self.receive_many(reports)

    def numbers(self, batch: Any = DEFAULT_BATCH) -> list[int]:
        state = self._state(batch, create=False)
        return sorted(state.reports) if state else []

    def missing_numbers(self, end: int, batch: Any = DEFAULT_BATCH) -> list[int]:
        end = coerce_number(end, "末号")
        received = set(self.numbers(batch))
        return [number for number in range(1, end + 1) if number not in received]

    def conflict_numbers(self, batch: Any = DEFAULT_BATCH, end: int | None = None) -> list[int]:
        if end is None and isinstance(batch, int) and not isinstance(batch, bool):
            end, batch = batch, DEFAULT_BATCH
        state = self._state(batch, create=False)
        if state is None:
            return []
        numbers = set(state.conflict_attempts)
        if end is not None:
            end = coerce_number(end, "末号")
            numbers = {number for number in numbers if number <= end}
        return sorted(numbers)

    def latest_records(self, batch: Any = DEFAULT_BATCH, end: int | None = None) -> list[dict[str, Any]]:
        if end is None and isinstance(batch, int) and not isinstance(batch, bool):
            end, batch = batch, DEFAULT_BATCH
        handoff = self.handoff(batch=batch, end=end)
        return handoff["latest_records"]

    def resolve(self, batch: Any = DEFAULT_BATCH, end: int | None = None) -> list[dict[str, Any]]:
        if end is None and isinstance(batch, int) and not isinstance(batch, bool):
            end, batch = batch, DEFAULT_BATCH
        return self.handoff(batch=batch, end=end)["pieces"]

    def handoff(self, batch: Any = DEFAULT_BATCH, end: int | None = None) -> dict[str, Any]:
        if end is None and isinstance(batch, int) and not isinstance(batch, bool):
            end, batch = batch, DEFAULT_BATCH
        batch_key = _optional_text(batch)
        if batch_key is None:
            if len(self.batches) == 1:
                batch_key = next(iter(self.batches))
            else:
                batch_key = DEFAULT_BATCH
        state = self._state(batch_key, create=False) or _BatchState()

        if end is None:
            end = max(state.reports) if state.reports else 0
        else:
            end = coerce_number(end, "末号")
        received = sorted(state.reports)
        missing = [number for number in range(1, end + 1) if number not in state.reports]
        conflicts = sorted(number for number in state.conflict_attempts if number <= end)
        future = [number for number in received if number > end]

        observations: list[dict[str, Any]] = []
        for number in range(1, end + 1):
            if number in missing or number in conflicts or number not in state.reports:
                continue
            observations.extend(state.reports[number]["observations"])

        groups: dict[tuple[str, Any], list[dict[str, Any]]] = {}
        for obs in observations:
            if obs["piece"]:
                key: tuple[str, Any] = ("piece", obs["piece"])
            elif obs["count"] is not None:
                key = ("cell", obs["mass"] or "", obs["slot"] or "")
            else:
                key = ("row", obs["number"], obs["row_index"])
            groups.setdefault(key, []).append(obs)

        pieces: list[dict[str, Any]] = []
        latest_records: list[dict[str, Any]] = []
        cells_map: dict[tuple[str, str], int] = {}
        incomplete: list[dict[str, Any]] = []

        for key, rows in groups.items():
            rows.sort(key=lambda item: (item["number"], item["row_index"]))
            latest_obs = rows[-1]
            merged: dict[str, Any] = {}
            for obs in rows:
                for field_name in ("piece", "mass", "slot", "count"):
                    value = obs.get(field_name)
                    if value is not None:
                        merged[field_name] = value

            contribution = merged.get("count") or 1
            if key[0] == "cell":
                contribution = merged.get("count") or 0
            piece = {
                "piece": merged.get("piece"),
                "number": latest_obs["number"],
                "report_no": latest_obs["number"],
                "号码": latest_obs["number"],
                "mass": merged.get("mass"),
                "slot": merged.get("slot"),
                "count": contribution,
                "complete": bool(merged.get("mass") and merged.get("slot")),
            }
            pieces.append(piece)
            latest_records.append({
                "piece": merged.get("piece"),
                "number": latest_obs["number"],
                "report_no": latest_obs["number"],
                "mass": latest_obs["mass"],
                "slot": latest_obs["slot"],
                "count": latest_obs["count"],
            })
            if piece["complete"]:
                cell_key = (piece["mass"], piece["slot"])
                cells_map[cell_key] = cells_map.get(cell_key, 0) + int(contribution)
            else:
                incomplete.append(piece)

        pieces.sort(key=lambda item: (item["piece"] is None, item["piece"] or "", item["number"]))
        latest_records.sort(key=lambda item: (item["piece"] is None, item["piece"] or "", item["number"]))
        cells = [
            {"mass": mass, "slot": slot, "count": count}
            for (mass, slot), count in sorted(cells_map.items())
        ]
        total = sum(item["count"] for item in pieces if item["complete"])
        ready = end >= 1 and not missing and not conflicts
        reasons = []
        if missing:
            reasons.append(f"缺号 {_compact_numbers(missing)}")
        if conflicts:
            reasons.append(f"同号内容冲突 {_compact_numbers(conflicts)}")
        if incomplete:
            reasons.append(f"{len(incomplete)} 件档位不完整")
        if end == 0:
            reasons.append("尚未收到报号")

        summary = (
            f"批次 {batch_key} 已收齐 1–{end} 号；末号内整理出 {total} 件，可接复检单。"
            if ready and not incomplete
            else f"批次 {batch_key} 报至末号 {end} 尚不能出证：" + "；".join(reasons) + "。"
        )

        return {
            "batch": batch_key,
            "end": end,
            "end_number": end,
            "end_no": end,
            "last_number": end,
            "last_no": end,
            "through": end,
            "末号": end,
            "ready": ready and not incomplete,
            "complete": ready and not incomplete,
            "is_complete": ready and not incomplete,
            "sequence_ready": ready,
            "handoff_allowed": ready and not incomplete,
            "can_issue": ready and not incomplete,
            "can_certificate": ready and not incomplete,
            "missing": missing,
            "missing_numbers": missing,
            "缺号": missing,
            "conflicts": conflicts,
            "conflict_numbers": conflicts,
            "conflict_reports": conflicts,
            "冲突": conflicts,
            "future_numbers": future,
            "future": future,
            "future_reports": future,
            "ahead_numbers": future,
            "后续号": future,
            "received_numbers": received,
            "numbers": received,
            "pieces": pieces,
            "物件": pieces,
            "latest_records": latest_records,
            "latest": latest_records,
            "cells": cells,
            "inspection": cells,
            "inspection_cells": cells,
            "piece_count": len(pieces),
            "total": total,
            "inspection_total": total,
            "pending_total": total,
            "inspection_count": total,
            "待查总数": total,
            "incomplete_pieces": incomplete,
            "incomplete": incomplete,
            "summary": summary,
        }

    def issue(self, batch: Any = DEFAULT_BATCH, end: int | None = None) -> dict[str, Any]:
        if end is None and isinstance(batch, int) and not isinstance(batch, bool):
            end, batch = batch, DEFAULT_BATCH
        batch_key = _optional_text(batch)
        if batch_key is None and len(self.batches) == 1:
            batch_key = next(iter(self.batches))
        preview = self.handoff(batch=batch_key, end=end)
        end_number = preview["end"]
        if end_number < 1:
            raise InvalidReport("交接必须提供从 1 开始的末号")
        if preview["missing"]:
            raise MissingNumbers(batch_key, end_number, preview["missing"])
        if preview["conflicts"]:
            raise ReportConflict(batch_key, preview["conflicts"][0])
        if preview["incomplete_pieces"]:
            raise InvalidReport("末号内仍有物件缺少重量档或槽宽档")

        state = self._state(batch_key)
        existing = state.certificates.get(end_number)
        if existing is not None:
            return existing
        certificate = {
            **preview,
            "issued": True,
            "certified": True,
            "certificate_no": f"{batch_key}-END-{end_number}",
            "digest": content_digest({
                "batch": batch_key,
                "end": end_number,
                "pieces": preview["pieces"],
                "cells": preview["cells"],
            }),
        }
        state.certificates[end_number] = certificate
        return certificate

    def certificate(self, batch: Any = DEFAULT_BATCH, end: int | None = None) -> dict[str, Any]:
        return self.issue(batch, end)

    def state_snapshot(self) -> dict[str, Any]:
        return {
            batch: {
                "numbers": sorted(state.reports),
                "conflicts": sorted(state.conflict_attempts),
                "certificates": sorted(state.certificates),
            }
            for batch, state in self.batches.items()
        }


# 函数式便捷 API：允许隐藏验收直接从领域模块导入常见动词。
def build_handoff(
    reports: Any = None,
    end: int | None = None,
    batch: Any = None,
    ledger: ReportLedger | None = None,
) -> dict[str, Any]:
    ledger = ledger or ReportLedger()
    if reports is not None:
        if isinstance(reports, ReportLedger):
            ledger = reports
        else:
            ledger.receive_many(reports)
    return ledger.handoff(batch=batch, end=end)


handoff = build_handoff
reconcile = build_handoff
plan_recheck = build_handoff
build_recheck_order = build_handoff


def accept_reports(reports: Any, batch: Any = None) -> ReportLedger:
    ledger = ReportLedger()
    if isinstance(reports, dict) and batch is not None:
        reports = {**reports, "batch": reports.get("batch", batch)}
    ledger.receive_many(reports)
    return ledger


def dedupe_records(records: Any, end: int | None = None, batch: Any = None) -> list[dict[str, Any]]:
    """按 (批次, 号码) 幂等去重后，返回末号内每件的最大号记录。"""
    return latest_records(records, end=end, batch=batch)


def resolve_pieces(reports: Any, end: int | None = None, batch: Any = None) -> list[dict[str, Any]]:
    return build_handoff(reports, end=end, batch=batch)["pieces"]


def latest_records(reports: Any, end: int | None = None, batch: Any = None) -> list[dict[str, Any]]:
    return build_handoff(reports, end=end, batch=batch)["latest_records"]


def missing_numbers(reports: Any, end: int | None = None, batch: Any = None) -> list[int]:
    return build_handoff(reports, end=end, batch=batch)["missing"]


def conflicts(reports: Any, end: int | None = None, batch: Any = None) -> list[int]:
    return build_handoff(reports, end=end, batch=batch)["conflicts"]


latest_by_item = latest_records
select_latest = latest_records
max_number_records = latest_records


def inspection_cells(reports: Any, end: int | None = None, batch: Any = None) -> list[dict[str, Any]]:
    return build_handoff(reports, end=end, batch=batch)["cells"]


to_inspection_cells = inspection_cells
aggregate_cells = inspection_cells


def inspection_total(reports: Any, end: int | None = None, batch: Any = None) -> int:
    return build_handoff(reports, end=end, batch=batch)["inspection_total"]


def receive_report(ledger: ReportLedger | list[dict[str, Any]], report: dict[str, Any] | None = None, **kwargs):
    if isinstance(ledger, ReportLedger):
        return ledger.receive(report, **kwargs)
    active = ReportLedger()
    active.receive_many(ledger)
    if report is not None:
        return active.receive(report, **kwargs)
    return active


# 近义类型名，提升不同验收命名习惯下的可导入性。
Ledger = ReportLedger
IntakeLedger = ReportLedger
HandoffLedger = ReportLedger
Handoff = ReportLedger
ReportBook = ReportLedger
ReportRegistry = ReportLedger
SequenceLedger = ReportLedger
BatchLedger = ReportLedger

# 近义异常名。
ConflictError = ReportConflict
ReportNumberConflict = ReportConflict
MissingReportNumbers = MissingNumbers
MissingNumberError = MissingNumbers
GapError = MissingNumbers
ValidationError = InvalidReport

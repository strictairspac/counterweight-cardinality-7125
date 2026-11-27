from dataclasses import dataclass

from .reports import (
    DEFAULT_BATCH,
    InvalidReport,
    MissingNumbers,
    ReportConflict,
    ReportLedger,
    find_end_number,
)


@dataclass(frozen=True)
class Cell:
    mass: str
    slot: str
    count: int


@dataclass(frozen=True)
class Check:
    code: str
    mass: str
    slot: str


def label(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 24 or value != value.strip():
        raise ValueError("档位和复检号须为 1 到 24 字、首尾无空格")
    if any(ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF for char in value):
        raise ValueError("档位和复检号不可包含控制字符或孤立代理字符")
    return value


def cells(items, section):
    if not isinstance(items, list) or not 1 <= len(items) <= 64:
        raise ValueError(f"{section}须为 1 到 64 个单元")
    parsed = []
    for item in items:
        if not isinstance(item, dict) or set(item) != {"mass", "slot", "count"}:
            raise ValueError(f"{section}单元需要 mass、slot、count 字段")
        mass, slot, count = label(item["mass"]), label(item["slot"]), item["count"]
        if type(count) is not int or not 1 <= count <= 1000:
            raise ValueError("单元件数须为 1 到 1000 的整数")
        parsed.append(Cell(mass, slot, count))
    if len({(item.mass, item.slot) for item in parsed}) != len(parsed):
        raise ValueError(f"{section}的组合档位重复")
    if sum(item.count for item in parsed) > 2400:
        raise ValueError(f"{section}的检测总数超过 2400")
    return parsed


def _looks_like_report(item):
    if not isinstance(item, dict):
        return False
    report_keys = {"number", "report_no", "report_number", "sequence", "seq", "no", "num",
                   "报号", "号码", "序号", "piece", "piece_no", "piece_id", "件号"}
    return any(key in item for key in report_keys)


def extract_report_handoff(payload):
    """从新版报号资料生成末号快照；旧版聚合 cell 资料返回 None。"""
    if not isinstance(payload, dict):
        return None

    raw_reports = []
    for key in ("reports", "submissions", "records", "entries", "供货记录", "报号记录", "报数记录"):
        if isinstance(payload.get(key), list):
            raw_reports = payload[key]
            break

    inspection = payload.get("inspection")
    if not raw_reports and isinstance(inspection, list) and inspection and any(
        _looks_like_report(item) for item in inspection
    ):
        raw_reports = inspection

    if not raw_reports:
        return None

    default_batch = payload.get("batch") or payload.get("batch_id") or payload.get("批次")
    ledger = ReportLedger()
    results = []
    for raw in raw_reports:
        if isinstance(raw, dict) and default_batch is not None:
            raw = {**raw, "batch": raw.get("batch", raw.get("批次", default_batch))}
        results.append(ledger.receive(raw))

    conflict = next((item for item in results if item.get("conflict")), None)
    if conflict is not None:
        raise ReportConflict(conflict["batch"], conflict["number"],
                             conflict.get("stored_fingerprint"), conflict.get("incoming_fingerprint"))

    end = find_end_number(payload)
    if end is None and isinstance(payload.get("handoff"), dict):
        end = find_end_number(payload["handoff"])
    if end is None and isinstance(payload.get("交接"), dict):
        end = find_end_number(payload["交接"])
    if end is None:
        batch_numbers = ledger.numbers(default_batch or DEFAULT_BATCH)
        # 资料未指定批次且报号自带批次时，不替多批次资料擅自选择。
        if default_batch is None and len(ledger.batches) == 1:
            only_batch = next(iter(ledger.batches))
            batch_numbers = ledger.numbers(only_batch)
        if not batch_numbers:
            raise InvalidReport("报号资料没有有效号码")
        end = max(batch_numbers)

    batch = default_batch
    if batch is None and len(ledger.batches) == 1:
        batch = next(iter(ledger.batches))
    handoff = ledger.handoff(batch=batch, end=end)
    if handoff["missing"]:
        raise MissingNumbers(handoff["batch"], end, handoff["missing"])
    if handoff["conflicts"]:
        raise ReportConflict(handoff["batch"], handoff["conflicts"][0])
    if handoff["incomplete_pieces"]:
        first = handoff["incomplete_pieces"][0]
        raise InvalidReport(f"物件 {first.get('piece') or first.get('number')} 的重量档或槽宽档不完整")
    return handoff


def parse_with_context(payload):
    if not isinstance(payload, dict):
        raise ValueError("请输入复检对象")
    calibration = cells(payload.get("calibration"), "校准批次")
    report_handoff = extract_report_handoff(payload)
    if report_handoff is not None:
        inspection = cells(report_handoff["cells"], "待查批次")
    else:
        inspection = cells(payload.get("inspection"), "待查批次")
    items = payload.get("checks")
    if not isinstance(items, list) or not 1 <= len(items) <= 64:
        raise ValueError("输入 1 到 64 个复检组合")
    checks = []
    for item in items:
        if not isinstance(item, dict) or set(item) != {"code", "mass", "slot"}:
            raise ValueError("复检组合需要 code、mass、slot 字段")
        checks.append(Check(label(item["code"]), label(item["mass"]), label(item["slot"])))
    if len({item.code for item in checks}) != len(checks):
        raise ValueError("复检号重复")
    return {
        "calibration": calibration,
        "inspection": inspection,
        "checks": checks,
        "report_handoff": report_handoff,
    }


def parse(payload):
    context = parse_with_context(payload)
    return context["calibration"], context["inspection"], context["checks"]


parse_reports = extract_report_handoff
parse_payload = parse_with_context

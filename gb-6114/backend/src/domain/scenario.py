from statistics import mean

from .estimates import JointEstimator, q_error
from .fixtures import FIXTURES
from .inputs import parse_with_context
from .lot_table import actual_count, inspection_table, joint_frequencies
from .reports import (  # re-exported as stable domain seams
    ReportLedger,
    build_handoff as build_report_handoff,
    inspection_cells as report_inspection_cells,
    resolve_pieces as resolve_report_pieces,
)


CONFIG = {
    "title": "铅绳梯检·货梯配重检索估算",
    "team": "铅绳梯检 11 人来料测量与井道复核组",
    "description": "用已校准批次预估组合公差复检清单的大小，拿待查库的真实结果校核单列估算与联合高频项。",
    "direction": "查询基数与相关列统计",
    "mechanism": "比较独立性基线和联合 MCV 估算，用真实 MySQL 双条件查询验核。",
    "modules": ["配重工装台", "批次与复检条件", "基数估算", "复检容量证明"],
    "unit": "检测批次",
    "max_parameter": 64,
    "default_parameter": 2,
    "parameter_label": "联合统计保留的档位对",
    "facts": ["双档位", "独立性估算", "联合高频项"],
    "palette": 14,
    "fixture": "counterweights-2411-calibration.json",
}


def validate(payload):
    parse_with_context(payload)


def run(payload, parameter, db):
    context = parse_with_context(payload)
    calibration, inspection, checks = context["calibration"], context["inspection"], context["checks"]
    report_handoff = context["report_handoff"]
    inspection_size = sum(cell.count for cell in inspection)
    rows = []
    base_errors = []
    joint_errors = []
    with inspection_table(db, calibration, inspection) as table:
        estimator = JointEstimator(joint_frequencies(db, table), parameter)
        for check in checks:
            independent = float(inspection_size * estimator.independent(check.mass, check.slot))
            joint = float(inspection_size * estimator.joint(check.mass, check.slot))
            actual = actual_count(db, table, check)
            base_errors.append(q_error(independent, actual))
            joint_errors.append(q_error(joint, actual))
            rows.append({
                "复检号": check.code,
                "重量档": check.mass,
                "槽宽档": check.slot,
                "独立估算": round(independent, 2),
                "联合估算": round(joint, 2),
                "数据库实测": actual,
                "独立 Q-error": round(base_errors[-1], 3),
                "联合 Q-error": round(joint_errors[-1], 3),
            })
    base_mean, joint_mean = round(mean(base_errors), 3), round(mean(joint_errors), 3)
    result = {
        "summary": f"已核验 {len(checks)} 条双条件查询。平均 Q-error 从 {base_mean:g} 变为 {joint_mean:g}，最优值为 1。",
        "metrics": {"实测查询": len(rows), "独立平均误差": base_mean, "联合平均误差": joint_mean},
        "rows": rows,
    }
    if report_handoff is not None:
        end = report_handoff["end"]
        result["末号"] = end
        result["end_number"] = end
        result["last_number"] = end
        result["handoff_number"] = end
        result["handoff_allowed"] = True
        result["report_handoff"] = {
            "batch": report_handoff["batch"],
            "末号": end,
            "待查总数": report_handoff["inspection_total"],
            "缺号": report_handoff["missing"],
            "后续号": report_handoff["future_numbers"],
        }
        result["metrics"]["交接末号"] = end
        result["summary"] += f" 复检结果按交接末号 {end} 出具，待查总数 {report_handoff['inspection_total']} 件。"
    return result

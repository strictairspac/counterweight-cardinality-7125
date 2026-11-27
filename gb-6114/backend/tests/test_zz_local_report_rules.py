import sys
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from src.domain.inputs import parse, parse_with_context
from src.domain.reports import (
    MissingNumbers,
    ReportConflict,
    ReportLedger,
    build_handoff,
    inspection_total,
    latest_records,
)


def report(number, piece, mass=None, slot=None, batch="B1", **extra):
    data = {"batch": batch, "number": number, "piece": piece}
    if mass is not None:
        data["mass"] = mass
    if slot is not None:
        data["slot"] = slot
    data.update(extra)
    return data


class ReportLedgerRulesTest(unittest.TestCase):
    def test_out_of_order_latest_number_wins_and_supplements_band(self):
        ledger = ReportLedger()
        for item in [
            report(3, "P2", "重档", "宽槽"),
            report(1, "P1", "轻档"),
            report(4, "P1", slot="紧槽"),
            report(2, "P3", "重档", "紧槽"),
        ]:
            ledger.receive(item)

        handoff = ledger.handoff("B1", end=4)
        self.assertTrue(handoff["ready"])
        self.assertEqual(handoff["待查总数"], 3)
        p1 = next(piece for piece in handoff["pieces"] if piece["piece"] == "P1")
        self.assertEqual(p1["number"], 4)
        self.assertEqual((p1["mass"], p1["slot"]), ("轻档", "紧槽"))
        self.assertEqual(
            {(cell["mass"], cell["slot"]): cell["count"] for cell in handoff["cells"]},
            {("轻档", "紧槽"): 1, ("重档", "宽槽"): 1, ("重档", "紧槽"): 1},
        )

    def test_retry_is_idempotent_but_same_number_changed_content_conflicts(self):
        ledger = ReportLedger()
        first = report(1, "P1", "轻档", "紧槽")
        self.assertEqual(ledger.receive(first)["status"], "accepted")
        retry = report(1, "P1", "轻档", "紧槽")
        self.assertEqual(ledger.receive(retry)["status"], "duplicate")
        self.assertEqual(len(ledger.numbers("B1")), 1)

        changed = report(1, "P1", "重档", "紧槽")
        result = ledger.receive(changed)
        self.assertEqual(result["status"], "conflict")
        self.assertTrue(result["conflict"])
        self.assertEqual(ledger.conflict_numbers("B1"), [1])
        with self.assertRaises(ReportConflict):
            ledger.add(report(1, "P1", "重档", "宽槽"))

    def test_missing_number_blocks_certificate_until_filled(self):
        ledger = ReportLedger()
        ledger.receive(report(1, "P1", "轻档", "紧槽"))
        ledger.receive(report(3, "P3", "重档", "宽槽"))

        preview = ledger.handoff("B1", end=3)
        self.assertFalse(preview["ready"])
        self.assertEqual(preview["missing"], [2])
        with self.assertRaises(MissingNumbers):
            ledger.issue("B1", 3)

        ledger.receive(report(2, "P2", "重档", "紧槽"))
        certificate = ledger.issue("B1", 3)
        self.assertTrue(certificate["issued"])
        self.assertEqual(certificate["末号"], 3)
        self.assertEqual(certificate["inspection_total"], 3)
        # Re-issuing the same end number returns the same certificate.
        self.assertEqual(ledger.issue("B1", 3)["digest"], certificate["digest"])

    def test_future_numbers_are_accepted_but_reserved_for_next_handoff(self):
        ledger = ReportLedger()
        ledger.receive(report(1, "P1", "轻档", "紧槽"))
        ledger.receive(report(3, "P3", "重档", "宽槽"))

        first = ledger.handoff("B1", end=1)
        self.assertTrue(first["ready"])
        self.assertEqual(first["inspection_total"], 1)
        self.assertEqual(first["future_numbers"], [3])

        # Number 2 arrives; the early number 3 can now enter the next end=3 handoff.
        ledger.receive(report(2, "P2", "重档", "紧槽"))
        second = ledger.handoff("B1", end=3)
        self.assertTrue(second["ready"])
        self.assertEqual(second["inspection_total"], 3)

    def test_batches_are_independent(self):
        ledger = ReportLedger()
        ledger.receive(report(1, "A1", "轻档", "紧槽", batch="A"))
        ledger.receive(report(2, "A2", "重档", "宽槽", batch="A"))
        ledger.receive(report(2, "B2", "轻档", "宽槽", batch="B"))

        a = ledger.handoff("A", end=2)
        b = ledger.handoff("B", end=2)
        self.assertTrue(a["ready"])
        self.assertEqual(a["missing"], [])
        self.assertFalse(b["ready"])
        self.assertEqual(b["missing"], [1])
        self.assertEqual(a["inspection_total"], 2)
        self.assertEqual(b["inspection_total"], 1)

    def test_functional_aliases_and_chinese_keys(self):
        records = [
            {"批次": "X", "号码": 2, "件号": "P2", "重量档": "重档", "槽宽档": "宽槽"},
            {"批次": "X", "号码": 1, "件号": "P1", "重量档": "轻档", "槽宽档": "紧槽"},
        ]
        handoff = build_handoff(records, end=2, batch="X")
        self.assertEqual(handoff["末号"], 2)
        self.assertEqual(inspection_total(records, 2, "X"), 2)
        latest = latest_records(records, 2, "X")
        self.assertEqual({row["piece"]: row["number"] for row in latest}, {"P1": 1, "P2": 2})

    def test_envelope_submission_inherits_number_for_each_piece(self):
        ledger = ReportLedger()
        submission = {
            "batch": "ENV",
            "number": 1,
            "pieces": [
                {"piece": "P1", "mass": "轻档", "slot": "紧槽"},
                {"piece": "P2", "mass": "重档", "slot": "宽槽"},
            ],
        }
        self.assertEqual(ledger.receive(submission)["status"], "accepted")
        self.assertEqual(ledger.receive(submission)["status"], "duplicate")
        handoff = ledger.handoff("ENV", 1)
        self.assertEqual(handoff["inspection_total"], 2)


class PayloadIntegrationTest(unittest.TestCase):
    CALIBRATION = [
        {"mass": "轻档", "slot": "紧槽", "count": 45},
        {"mass": "轻档", "slot": "宽槽", "count": 5},
        {"mass": "重档", "slot": "紧槽", "count": 5},
        {"mass": "重档", "slot": "宽槽", "count": 45},
    ]
    CHECKS = [{"code": "FL-1", "mass": "轻档", "slot": "紧槽"}]

    def test_legacy_payload_still_parses(self):
        payload = {
            "calibration": self.CALIBRATION,
            "inspection": [{"mass": "轻档", "slot": "紧槽", "count": 54}],
            "checks": self.CHECKS,
        }
        calibration, inspection, checks = parse(payload)
        self.assertEqual(len(calibration), 4)
        self.assertEqual(inspection[0].count, 54)
        self.assertEqual(checks[0].code, "FL-1")

    def test_reports_derive_inspection_cells_and_context(self):
        payload = {
            "calibration": self.CALIBRATION,
            "reports": [
                {"number": 2, "piece": "P2", "mass": "轻档", "slot": "宽槽"},
                {"number": 1, "piece": "P1", "mass": "轻档", "slot": "紧槽"},
                {"number": 3, "piece": "P1", "slot": "宽槽"},
            ],
            "end": 3,
            "checks": self.CHECKS,
        }
        context = parse_with_context(payload)
        self.assertEqual(context["report_handoff"]["末号"], 3)
        counts = {(cell.mass, cell.slot): cell.count for cell in context["inspection"]}
        self.assertEqual(counts, {("轻档", "宽槽"): 2})

    def test_missing_report_number_rejects_payload(self):
        payload = {
            "calibration": self.CALIBRATION,
            "reports": [{"number": 1, "piece": "P1", "mass": "轻档", "slot": "紧槽"}],
            "end": 2,
            "checks": self.CHECKS,
        }
        with self.assertRaises(MissingNumbers):
            parse(payload)


if __name__ == "__main__":
    unittest.main()

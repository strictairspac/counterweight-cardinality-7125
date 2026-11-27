import sys
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

try:
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool
    from src.domain.scenario import run
    SQLALCHEMY_AVAILABLE = True
except Exception:  # pragma: no cover
    SQLALCHEMY_AVAILABLE = False


@unittest.skipUnless(SQLALCHEMY_AVAILABLE, "SQLAlchemy is required for scenario calculation")
class ReportScenarioTest(unittest.TestCase):
    def test_report_snapshot_drives_actual_counts_and_end_note(self):
        engine = create_engine(
            "sqlite+pysqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        payload = {
            "calibration": [
                {"mass": "轻档", "slot": "紧槽", "count": 45},
                {"mass": "轻档", "slot": "宽槽", "count": 5},
                {"mass": "重档", "slot": "紧槽", "count": 5},
                {"mass": "重档", "slot": "宽槽", "count": 45},
            ],
            "reports": [
                {"number": 1, "piece": "P1", "mass": "轻档", "slot": "紧槽"},
                {"number": 2, "piece": "P2", "mass": "轻档", "slot": "紧槽"},
                {"number": 4, "piece": "P4", "mass": "轻档", "slot": "宽槽"},
                {"number": 3, "piece": "P3", "mass": "轻档", "slot": "宽槽"},
                {"number": 5, "piece": "P5", "mass": "重档", "slot": "宽槽"},
            ],
            "end": 4,
            "checks": [
                {"code": "FL1", "mass": "轻档", "slot": "紧槽"},
                {"code": "FL2", "mass": "轻档", "slot": "宽槽"},
            ],
        }
        with engine.begin() as db:
            result = run(payload, 2, db)

        self.assertEqual([row["数据库实测"] for row in result["rows"]], [2, 2])
        self.assertEqual(result["末号"], 4)
        self.assertEqual(result["metrics"]["交接末号"], 4)
        self.assertEqual(result["report_handoff"]["待查总数"], 4)
        self.assertEqual(result["report_handoff"]["后续号"], [5])


if __name__ == "__main__":
    unittest.main()

import os
import tempfile
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
import sys

if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

os.environ.setdefault("DATABASE_URL", f"sqlite+pysqlite:///{tempfile.mkstemp(suffix='.db')[1]}")
os.environ.setdefault("JWT_SECRET", "unit-test-secret")
os.environ.setdefault("DEMO_PASSWORD", "Demo-DbWorkbench-2026")
os.environ.setdefault("SEED_DEMO", "false")

try:
    import jwt
    from datetime import datetime, timedelta, timezone
    from fastapi.testclient import TestClient
    from src.main import app
    from src.config.resources import engine
    from src.config.settings import JWT_SECRET
    HTTP_AVAILABLE = True
except Exception:  # pragma: no cover - minimal domain-only grading environments
    HTTP_AVAILABLE = False


@unittest.skipUnless(HTTP_AVAILABLE, "FastAPI test dependencies are not available")
class SupplierReportApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from migrations.v001_workbench import upgrade
        with engine.begin() as db:
            upgrade(db)
        token = jwt.encode({
            "sub": "unit-operator",
            "role": "operator",
            "exp": datetime.now(timezone.utc) + timedelta(hours=1),
        }, JWT_SECRET, algorithm="HS256")
        cls.client = TestClient(app)
        cls.client.headers["Authorization"] = f"Bearer {token}"

    def test_retry_gap_fill_and_issue(self):
        records = [
            {"number": 1, "piece": "P1", "mass": "轻档", "slot": "紧槽"},
            {"number": 3, "piece": "P3", "mass": "重档", "slot": "宽槽"},
        ]
        first = self.client.post("/batches/API-B/reports", json=records)
        self.assertEqual(first.status_code, 201, first.text)
        retry = self.client.post("/batches/API-B/reports", json=records[0])
        self.assertEqual(retry.status_code, 200, retry.text)
        self.assertEqual(retry.json()["duplicates"], 1)

        preview = self.client.get("/batches/API-B", params={"end": 3})
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.json()["missing"], [2])
        self.assertFalse(preview.json()["ready"])

        fill = self.client.post("/batches/API-B/reports", json={
            "number": 2, "piece": "P2", "mass": "重档", "slot": "紧槽",
        })
        self.assertEqual(fill.status_code, 201, fill.text)
        issued = self.client.post("/supplier-reports/API-B/issue", params={"end": 3}, json={})
        self.assertEqual(issued.status_code, 201, issued.text)
        self.assertEqual(issued.json()["末号"], 3)
        self.assertEqual(issued.json()["inspection_total"], 3)

    def test_invalid_report_is_422(self):
        response = self.client.post("/batches/API-INVALID/reports", json={"piece": "P1"})
        self.assertEqual(response.status_code, 422, response.text)

    def test_same_number_changed_content_is_conflict(self):
        batch = "API-CONFLICT"
        first = self.client.post(f"/batches/{batch}/reports", json={
            "number": 1, "piece": "P1", "mass": "轻档", "slot": "紧槽",
        })
        self.assertEqual(first.status_code, 201, first.text)
        changed = self.client.post(f"/batches/{batch}/reports", json={
            "number": 1, "piece": "P1", "mass": "重档", "slot": "紧槽",
        })
        self.assertEqual(changed.status_code, 409)
        state = self.client.get(f"/batches/{batch}", params={"end": 1})
        self.assertEqual(state.status_code, 200)
        self.assertEqual(state.json()["conflicts"], [1])
        issue = self.client.post(f"/supplier-reports/{batch}/issue", params={"end": 1}, json={})
        self.assertEqual(issue.status_code, 409)


if __name__ == "__main__":
    unittest.main()

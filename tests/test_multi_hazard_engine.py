"""
Comprehensive Test Suite for the Multi-Hazard Risk Intelligence Engine
====================================================================
Tests:
1. Multiple different hazard combinations from SafetyAI checklist data
2. Low/medium individual reports escalating to HIGH/CRITICAL when combined
3. Different reporting users vs same reporting user
4. Same operating unit (including normalized names) vs different units
5. Reports within 24 hours vs outside 24 hours
6. Two-report and 3-report combinations
7. Duplicate prevention & subset subsumption
8. Preservation of existing individual risk scoring
9. Trained Multi-Hazard ML model loading & inference
10. WeakSignalService DB integration (`combined_signals` output)
"""

import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.ai_services.multi_hazard_engine import (
    CHECKLIST_FACTOR_ONTOLOGY,
    discover_multi_hazard_combinations,
    extract_multi_hazard_features,
    get_multi_hazard_model,
)
from app.database import Base
from app.models.organization import Organization
from app.models.safety_report import SafetyReport
from app.models.user import User
from app.services.weak_signal_service import get_weak_signals_for_organization


class TestMultiHazardEngine(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 11, 12, 0, 0)

    def test_trained_ml_model_is_loaded(self):
        """Trained multi-hazard v2 ML model artifact must load and be used."""
        from app.ai_services import multi_hazard_engine as mhe
        model = get_multi_hazard_model()
        self.assertIsNotNone(model, "Expected trained multi_hazard_v2_model.joblib to load")
        self.assertEqual(mhe._MH_MODEL_PATH.name, "multi_hazard_v2_model.joblib")

    def test_hydrogen_gas_leak_and_line_of_fire_escalates(self):
        """Hydrogen gas leak + line-of-fire checklist reports must escalate to HIGH/CRITICAL."""
        reports = [
            {
                "report_reference": "REP-H2-1",
                "user_id": 11,
                "location": "Unit 1",
                "created_at": self.now,
                "checklist": ["Gas Leak"],
                "description": "Minor hydrogen gas leak noticed at compressor flange.",
            },
            {
                "report_reference": "REP-H2-2",
                "user_id": 12,
                "location": "Unit 1",
                "created_at": self.now + timedelta(hours=2),
                "checklist": ["Entering Line of Fire"],
                "description": "Technician entering line of fire near pressurized hydrogen manifold.",
            },
        ]
        res = discover_multi_hazard_combinations(reports)
        self.assertEqual(len(res), 1)
        self.assertIn(res[0]["combined_risk_level"], ("HIGH", "CRITICAL"))

    def test_unrelated_low_risk_combinations_not_escalated(self):
        """Unrelated low-risk checklist pairs must NOT be falsely escalated to HIGH/CRITICAL."""
        low_pairs = [
            (["Poor Lighting"], ["Unsafe Manual Handling"]),
            (["Slip, Trip or Fall Risk"], ["Poor Lighting"]),
        ]
        for idx, (c1, c2) in enumerate(low_pairs, start=1):
            reports = [
                {
                    "report_reference": f"REP-UNREL-{idx}A",
                    "user_id": 21,
                    "location": "Unit 2",
                    "created_at": self.now,
                    "checklist": c1,
                },
                {
                    "report_reference": f"REP-UNREL-{idx}B",
                    "user_id": 22,
                    "location": "Unit 2",
                    "created_at": self.now + timedelta(hours=1),
                    "checklist": c2,
                },
            ]
            res = discover_multi_hazard_combinations(reports)
            self.assertEqual(res, [], f"Unrelated low-risk pair {c1} + {c2} must not escalate")

    def test_checklist_ontology_covers_all_30_factors(self):
        """All 30 SafetyAI checklist factors must be represented in the ontology."""
        self.assertEqual(len(CHECKLIST_FACTOR_ONTOLOGY), 30)

    def test_multiple_different_checklist_combinations_escalate(self):
        """Multiple distinct checklist hazard combinations must dynamically escalate to HIGH/CRITICAL."""
        pairs = [
            (["Gas Leak"], ["Fire Hazard"]),
            (["Blocked Emergency Exit"], ["Fire Hazard"]),
            (["Unprotected Moving Machinery"], ["Removing Machine Guards"]),
            (["Working at Height"], ["Working at Height Without Protection"]),
            (["Near Miss with Vehicle"], ["Poor Lighting"]),
            (["Oil or Chemical Spill"], ["Exposed Electrical Wiring"]),
            (["Gas or Chemical Leak"], ["Entering Line of Fire"]),
        ]
        for idx, (c1, c2) in enumerate(pairs, start=1):
            reports = [
                {
                    "report_reference": f"REP-CHK-{idx}A",
                    "user_id": 101,
                    "location": "Unit 1",
                    "created_at": self.now,
                    "checklist": c1,
                },
                {
                    "report_reference": f"REP-CHK-{idx}B",
                    "user_id": 102,
                    "location": "Unit 1",
                    "created_at": self.now + timedelta(hours=2),
                    "checklist": c2,
                },
            ]
            res = discover_multi_hazard_combinations(reports)
            self.assertGreaterEqual(len(res), 1, f"Expected combination for {c1} + {c2}")
            self.assertIn(res[0]["combined_risk_level"], ("HIGH", "CRITICAL"))
            self.assertLess(res[0]["combined_risk_score"], 100)

    def test_low_medium_individual_reports_become_high_or_critical(self):
        """Individually Low/Medium reports must preserve their scores while escalating when combined."""
        r1 = {
            "report_reference": "REP-LOW-1",
            "user_id": 1,
            "location": "Unit 3",
            "created_at": self.now,
            "checklist": ["Poor Lighting"],
            "description": "Dim lighting along forklift transit aisle.",
        }
        r2 = {
            "report_reference": "REP-MED-2",
            "user_id": 2,
            "location": "Unit 3",
            "created_at": self.now + timedelta(hours=3),
            "checklist": ["Near Miss with Vehicle"],
            "description": "Forklift braked suddenly near pedestrian aisle.",
        }
        f1 = extract_multi_hazard_features(r1)
        f2 = extract_multi_hazard_features(r2)
        self.assertLess(f1["individual_score"], 65)

        res = discover_multi_hazard_combinations([r1, r2])
        self.assertEqual(len(res), 1)
        sig = res[0]
        self.assertIn(sig["combined_risk_level"], ("HIGH", "CRITICAL"))
        self.assertGreater(sig["combined_risk_score"], f1["individual_score"])
        self.assertGreater(sig["combined_risk_score"], f2["individual_score"])
        # Individual scores preserved on related_reports
        scores_by_ref = {r["report_id"]: r["individual_risk_score"] for r in sig["related_reports"]}
        self.assertEqual(scores_by_ref["REP-LOW-1"], f1["individual_score"])
        self.assertEqual(scores_by_ref["REP-MED-2"], f2["individual_score"])

    def test_same_user_reports_not_combined(self):
        """Reports from the same user must NOT be combined when require_different_users=True."""
        reports = [
            {
                "report_reference": "REP-SAME-1",
                "user_id": 5,
                "location": "Unit 1",
                "created_at": self.now,
                "checklist": ["Gas Leak"],
            },
            {
                "report_reference": "REP-SAME-2",
                "user_id": 5,
                "location": "Unit 1",
                "created_at": self.now + timedelta(hours=1),
                "checklist": ["Fire Hazard"],
            },
        ]
        res = discover_multi_hazard_combinations(reports, require_different_users=True)
        self.assertEqual(res, [])

    def test_different_units_not_combined(self):
        """Reports in different units must NOT be combined."""
        reports = [
            {
                "report_reference": "REP-U1",
                "user_id": 1,
                "location": "Unit 1",
                "created_at": self.now,
                "checklist": ["Gas Leak"],
            },
            {
                "report_reference": "REP-U2",
                "user_id": 2,
                "location": "Unit 2",
                "created_at": self.now + timedelta(hours=1),
                "checklist": ["Fire Hazard"],
            },
        ]
        res = discover_multi_hazard_combinations(reports)
        self.assertEqual(res, [])

    def test_normalized_same_unit_combines(self):
        """Unit variants like 'Unit 01' and 'unit-1' must match as the same unit."""
        reports = [
            {
                "report_reference": "REP-N1",
                "user_id": 1,
                "location": "Unit 01",
                "created_at": self.now,
                "checklist": ["Gas Leak"],
            },
            {
                "report_reference": "REP-N2",
                "user_id": 2,
                "location": "unit-1",
                "created_at": self.now + timedelta(hours=2),
                "checklist": ["Exposed Electrical Wiring"],
            },
        ]
        res = discover_multi_hazard_combinations(reports)
        self.assertEqual(len(res), 1)

    def test_outside_24_hours_not_combined(self):
        """Reports more than 24 hours apart must NOT be combined."""
        reports = [
            {
                "report_reference": "REP-OLD",
                "user_id": 1,
                "location": "Unit 1",
                "created_at": self.now - timedelta(hours=25),
                "checklist": ["Gas Leak"],
            },
            {
                "report_reference": "REP-NEW",
                "user_id": 2,
                "location": "Unit 1",
                "created_at": self.now,
                "checklist": ["Fire Hazard"],
            },
        ]
        res = discover_multi_hazard_combinations(reports, window_hours=24)
        self.assertEqual(res, [])

    def test_three_report_combination_and_duplicate_prevention(self):
        """3-report combination must be discovered once and subsume redundant 2-report pairs."""
        reports = [
            {
                "report_reference": "REP-3A",
                "user_id": 1,
                "location": "Unit 4",
                "created_at": self.now,
                "checklist": ["Gas Leak"],
            },
            {
                "report_reference": "REP-3B",
                "user_id": 2,
                "location": "Unit 4",
                "created_at": self.now + timedelta(hours=1),
                "checklist": ["Fire Hazard"],
            },
            {
                "report_reference": "REP-3C",
                "user_id": 3,
                "location": "Unit 4",
                "created_at": self.now + timedelta(hours=2),
                "checklist": ["Blocked Emergency Exit"],
            },
        ]
        res = discover_multi_hazard_combinations(reports)
        self.assertEqual(len(res), 1, "3-report cluster should subsume redundant 2-report subsets")
        self.assertEqual(len(res[0]["related_reports"]), 3)
        self.assertEqual(res[0]["combined_risk_level"], "HIGH")
        self.assertGreater(res[0]["combined_risk_score"], 80)

    def test_weak_signal_service_db_integration(self):
        """End-to-end DB test for get_weak_signals_for_organization returning combined_signals."""
        engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
        Base.metadata.create_all(bind=engine)
        SessionLocal = sessionmaker(bind=engine)
        db = SessionLocal()
        try:
            org = Organization(id="org-test", name="Test Org")
            u1 = User(id=1, email="w1@test.com", password="x", role="NORMAL_USER", organization_id="org-test")
            u2 = User(id=2, email="w2@test.com", password="x", role="NORMAL_USER", organization_id="org-test")
            db.add_all([org, u1, u2])
            db.commit()

            r1 = SafetyReport(
                report_reference="REP-DB-01",
                organization_id="org-test",
                user_id=1,
                report_type="UNSAFE_CONDITION",
                description="Safety Factors: Gas Leak",
                additional_context="Safety Factors: Gas Leak",
                location="Unit 2",
                report_date="2026-12-11",
                created_at=self.now,
            )
            r2 = SafetyReport(
                report_reference="REP-DB-02",
                organization_id="org-test",
                user_id=2,
                report_type="UNSAFE_ACT",
                description="Safety Factors: Entering Line of Fire",
                additional_context="Safety Factors: Entering Line of Fire",
                location="Unit 2",
                report_date="2026-12-11",
                created_at=self.now + timedelta(hours=4),
            )
            db.add_all([r1, r2])
            db.commit()

            out = get_weak_signals_for_organization(db, "org-test")
            self.assertIn("combined_signals", out)
            self.assertEqual(len(out["combined_signals"]), 1)
            cs = out["combined_signals"][0]
            self.assertEqual(cs["unit"], "Unit 2")
            self.assertIn(cs["combined_risk_level"], ("HIGH", "CRITICAL"))
            self.assertEqual(len(cs["related_reports"]), 2)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()

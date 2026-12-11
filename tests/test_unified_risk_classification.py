"""
Unified Risk Classification Boundary & Multi-Hazard Regression Tests
====================================================================
Tests exact thresholds:
- 0-49:   LOW
- 50-80:  MEDIUM
- 81-100: HIGH
"""

import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.ai_services.multi_hazard_engine import discover_multi_hazard_combinations
from app.ai_services.sif_assessment import classify_risk_level, get_risk_tier
from app.ai_services.ai_service import analyze_safety_report


class TestUnifiedRiskClassification(unittest.TestCase):
    def test_exact_boundary_values(self):
        expected = [
            (0, "LOW", "Low"),
            (25, "LOW", "Low"),
            (49, "LOW", "Low"),
            (50, "MEDIUM", "Medium"),
            (65, "MEDIUM", "Medium"),
            (80, "MEDIUM", "Medium"),
            (81, "HIGH", "High"),
            (90, "HIGH", "High"),
            (100, "HIGH", "High"),
        ]
        for score, exp_upper, exp_title in expected:
            self.assertEqual(classify_risk_level(score), exp_upper, f"Score {score} failed classify_risk_level")
            self.assertEqual(get_risk_tier(score), exp_title, f"Score {score} failed get_risk_tier")

    def test_hydrogen_gas_leak_and_fire_exposure(self):
        res = analyze_safety_report(
            report_type="NEAR_MISS",
            description="Hydrogen gas leak near active hot work fire exposure.",
        )
        self.assertGreater(res["ai_sif_score"], 80)
        self.assertEqual(classify_risk_level(res["ai_sif_score"]), "HIGH")

    def test_hydrogen_gas_leak_and_line_of_fire_cross_report(self):
        now = datetime(2026, 12, 11, 12, 0, 0)
        reports = [
            {
                "report_reference": "REP-H2-LOW",
                "user_id": 1,
                "location": "Unit 1",
                "created_at": now,
                "checklist": ["Gas Leak"],
                "description": "Minor hydrogen gas leak at flange.",
            },
            {
                "report_reference": "REP-LOF-LOW",
                "user_id": 2,
                "location": "Unit 1",
                "created_at": now + timedelta(hours=2),
                "checklist": ["Entering Line of Fire"],
                "description": "Worker entering line of fire near manifold.",
            },
        ]
        res = discover_multi_hazard_combinations(reports)
        self.assertEqual(len(res), 1)
        self.assertGreater(res[0]["combined_risk_score"], 80)
        self.assertEqual(res[0]["combined_risk_level"], "HIGH")


if __name__ == "__main__":
    unittest.main()

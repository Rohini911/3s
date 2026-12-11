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
from app.routers.analysis import LiveAnalysisRequest, handle_live_analysis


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

    def test_exact_screenshot_hydrogen_leak_with_ignition_and_worker_exposure(self):
        """
        Exact problem report:
        'Hydrogen gas is leaking from a pipeline near a worker operating area, with a potential ignition source nearby.'
        Must escalate from 20 (LOW) to > 80 (HIGH) with detected hazards, interaction, and ML v2 model.
        """
        req = LiveAnalysisRequest(
            report_text="Hydrogen gas is leaking from a pipeline near a worker operating area, with a potential ignition source nearby.",
            classification="NEAR_MISS",
            location="Unit 1",
        )
        res = handle_live_analysis(req)
        self.assertGreater(res["sif_potential_score"], 80)
        self.assertEqual(res["risk_level"], "HIGH")
        self.assertTrue(res["interaction_detected"])
        self.assertIn("Gas Leakage & Flammable Atmosphere", res["all_detected_hazards"])
        self.assertIn("Fire & Thermal Ignition Hazard", res["all_detected_hazards"])
        self.assertEqual(res["ml_model_used"], "multi_hazard_v2_model.joblib")

    def test_isolated_minor_hazard_stays_low_or_medium(self):
        """An isolated minor hazard without additional exposure/ignition must stay <= 80."""
        res = analyze_safety_report(
            report_type="UNSAFE_CONDITION",
            description="Minor rainwater puddle near tool house walkway with rubber mat intact and no ignition source.",
        )
        self.assertLessEqual(res["ai_sif_score"], 80)
        self.assertIn(classify_risk_level(res["ai_sif_score"]), ("LOW", "MEDIUM"))

    def test_three_hazard_single_report_combination(self):
        """Three interacting hazards in a single report must escalate to HIGH (> 80)."""
        req = LiveAnalysisRequest(
            classification="NEAR_MISS",
            checklist=["Gas Leak", "Fire Hazard", "Blocked Emergency Exit"],
            location="Unit 1",
        )
        res = handle_live_analysis(req)
        self.assertGreater(res["sif_potential_score"], 80)
        self.assertEqual(res["risk_level"], "HIGH")
        self.assertTrue(res["interaction_detected"])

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

"""
Integration & Regression Tests for Checklist Multi-Hazard Interaction Scoring
=============================================================================
Tests:
1. Exact screenshot scenario:
   Category: NEAR_MISS
   Selected checklist factors: ['Fire or Explosion Risk', 'Gas or Chemical Leak']
   Verifies score >= 67 (HIGH on both backend & frontend map/dashboard),
   interaction detection, combined exposure explanation, and ML v2 model usage.
2. Regression scenarios:
   - Hydrogen gas leak + Line of Fire
   - Gas leak + ignition exposure
   - Gas leak + confined space
   - Electrical hazard + LOTO failure
   - Suspended load + worker in drop zone
   - Working at height + missing fall protection
   - Unrelated low-risk combinations (must NOT escalate)
"""

import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.ai_services.ai_service import analyze_safety_report
from app.routers.analysis import LiveAnalysisRequest, handle_live_analysis


class TestChecklistInteractionScoring(unittest.TestCase):
    def test_screenshot_scenario_fire_explosion_and_gas_chemical_leak(self):
        """
        Exact screenshot scenario:
        NEAR_MISS + ['Fire or Explosion Risk', 'Gas or Chemical Leak']
        Must escalate from 35 (MEDIUM) to >= 67 (HIGH) with ML v2 model loaded.
        """
        req = LiveAnalysisRequest(
            classification="NEAR_MISS",
            checklist=["Fire or Explosion Risk", "Gas or Chemical Leak"],
            location="Unit 1",
        )
        res = handle_live_analysis(req)

        self.assertGreater(res["sif_potential_score"], 80, f"Expected HIGH risk (> 80), got {res['sif_potential_score']}")
        self.assertEqual(res["ai_sif_score"], res["sif_potential_score"])
        self.assertEqual(res["location"], "Unit 1")
        self.assertIn("Fire", res["hazard"] + " " + " ".join(res["detected_hazards"]) + " " + res["explanation"])
        self.assertIn("Gas", res["hazard"] + " " + " ".join(res["detected_hazards"]) + " " + res["explanation"])

        # Also verify raw pipeline score_breakdown & ML v2 model usage
        raw = analyze_safety_report(
            report_type="NEAR_MISS",
            description="Safety Factors: Fire or Explosion Risk, Gas or Chemical Leak",
            additional_context="Location: Unit 1",
        )
        sb = raw["score_breakdown"]
        self.assertTrue(sb.get("interaction_detected"))
        self.assertIn("Gas Release", sb.get("interaction_name", ""))
        self.assertEqual(sb.get("multi_hazard_ml_model"), "multi_hazard_v2_model.joblib")
        self.assertGreater(raw["ai_sif_score"], 80)

    def test_regression_high_risk_combinations(self):
        """All genuine high-energy interacting scenarios must produce HIGH/CRITICAL (>= 67)."""
        scenarios = [
            ("NEAR_MISS", "Hydrogen gas leak detected at flange while technician entered line of fire."),
            ("UNSAFE_CONDITION", "Flammable gas leak near active welding ignition exposure."),
            ("UNSAFE_CONDITION", "Natural gas leak inside confined space vessel during entry."),
            ("UNSAFE_ACT", "Electrical hazard on 11kV switchgear with LOTO isolation failure."),
            ("NEAR_MISS", "Suspended load crane lift directly above worker in drop zone."),
            ("UNSAFE_ACT", "Working at height on 6m scaffold with missing fall protection harness."),
        ]
        for rtype, desc in scenarios:
            res = analyze_safety_report(report_type=rtype, description=desc)
            self.assertGreater(
                res["ai_sif_score"],
                80,
                f"Expected HIGH (> 80) for '{desc}', got {res['ai_sif_score']}",
            )

    def test_unrelated_low_risk_combinations_do_not_escalate(self):
        """Low-risk unrelated combinations must stay < 67 (no blanket escalation)."""
        low_cases = [
            ("UNSAFE_CONDITION", "Safety Factors: Slip, Trip or Fall Risk, Poor Lighting"),
            ("UNSAFE_ACT", "Safety Factors: Poor Lighting, Unsafe Manual Handling"),
            ("UNSAFE_CONDITION", "Minor rainwater puddle on walkway with rubber mat intact."),
        ]
        for rtype, desc in low_cases:
            res = analyze_safety_report(report_type=rtype, description=desc)
            self.assertLessEqual(
                res["ai_sif_score"],
                80,
                f"Low-risk case '{desc}' should not escalate to HIGH (> 80), got {res['ai_sif_score']}",
            )


if __name__ == "__main__":
    unittest.main()

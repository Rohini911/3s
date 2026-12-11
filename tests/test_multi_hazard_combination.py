"""
Tests for Multi-Hazard Combination Risk Scoring
=============================================
Verifies that reports containing two or more interacting hazards (e.g.,
line-of-fire + hydrogen gas/chemical release) escalate appropriately compared
to single-hazard observations.
"""

import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.routers.analysis import LiveAnalysisRequest, handle_live_analysis


class TestMultiHazardCombination(unittest.TestCase):
    def test_line_of_fire_plus_hydrogen_release_escalates_above_single_line_of_fire(self):
        single = handle_live_analysis(
            LiveAnalysisRequest(report_text="line of fire is there", classification="NEAR_MISS")
        )
        combined = handle_live_analysis(
            LiveAnalysisRequest(
                report_text="line of fire is there and hydrogen chemical was released",
                classification="NEAR_MISS",
            )
        )
        self.assertLess(single["sif_potential_score"], 60)
        self.assertGreaterEqual(combined["sif_potential_score"], 85)
        self.assertEqual(combined["score_breakdown"]["risk_priority"], "Critical")
        self.assertEqual(combined["sif_precursor"], "YES")
        self.assertIn("Gas Leakage & Flammable Atmosphere", combined["score_breakdown"]["identified_hazards"])
        self.assertIn("Line-of-Fire Hazard", combined["score_breakdown"]["identified_hazards"])

    def test_other_multi_hazard_combinations_escalate(self):
        cases = [
            "Hydrogen gas is leaking from a pipeline near a worker operating area, with a potential ignition source nearby.",
            "Natural gas leak inside confined space vessel during entry.",
            "Fire outbreak near blocked emergency exit in occupied unit.",
            "Dropped object from crane above worker in line of fire drop zone.",
        ]
        for text in cases:
            res = handle_live_analysis(LiveAnalysisRequest(report_text=text, classification="NEAR_MISS"))
            self.assertGreaterEqual(
                res["sif_potential_score"],
                70,
                f"Expected High/Critical (>= 70) for '{text}', got {res['sif_potential_score']}",
            )


if __name__ == "__main__":
    unittest.main()

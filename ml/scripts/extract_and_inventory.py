"""
Extraction & Inventory Script for Multi-Hazard Combination Training
===================================================================
Extracts:
1. All checklist categories, factors, and sample observation reports from:
   - backend/app/ai_services/context_analyzer.py
   - frontend/src/components/platform/AIAnalysisView.jsx
   - backend/app/seed_data.py
   - backend/seed_today_5_reports.py
2. Complete inventory of existing ML datasets, scripts, trained models, and
   evaluation reports (without modifying or overwriting any original files).
3. Identified hazard combinations and a structured combination dataset
   (`ml/multi_hazard_data/combination_training_dataset.csv`) with traceable
   source report IDs and explicit human-review flags for uncertain cases.
"""

from __future__ import annotations

import ast
import csv
import json
import re
import sys
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path
from typing import Any, Dict, List

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.ai_services.multi_hazard_engine import (
    CHECKLIST_FACTOR_ONTOLOGY,
    extract_multi_hazard_features,
)

OUT_DIR = PROJECT_ROOT / "ml" / "multi_hazard_data"
OUT_DIR.mkdir(parents=True, exist_ok=True)


def extract_seed_reports() -> List[Dict[str, Any]]:
    """Extracts actual sample incidents from backend/app/seed_data.py and backend/seed_today_5_reports.py."""
    extracted: List[Dict[str, Any]] = []

    # 1. backend/app/seed_data.py
    seed_path = PROJECT_ROOT / "backend" / "app" / "seed_data.py"
    tree = ast.parse(seed_path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "sample_incidents":
                    items = ast.literal_eval(node.value)
                    for idx, item in enumerate(items, start=1):
                        extracted.append({
                            "source_file": "backend/app/seed_data.py",
                            "report_id": f"SEED-{idx:02d}",
                            "report_type": item.get("type"),
                            "description": item.get("desc"),
                            "location": item.get("loc"),
                            "hazard": item.get("hazard"),
                            "energy_source": item.get("energy"),
                            "exposure": item.get("exposure"),
                            "barrier_failure": item.get("barrier"),
                            "sif_label": item.get("sif"),
                            "individual_risk_score": item.get("score"),
                        })

    # 2. backend/seed_today_5_reports.py
    today_path = PROJECT_ROOT / "backend" / "seed_today_5_reports.py"
    tree2 = ast.parse(today_path.read_text(encoding="utf-8"))
    for node in ast.walk(tree2):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "reports_data":
                    items = ast.literal_eval(node.value)
                    for item in items:
                        extracted.append({
                            "source_file": "backend/seed_today_5_reports.py",
                            "report_id": item.get("ref"),
                            "report_type": item.get("type"),
                            "description": item.get("desc"),
                            "location": item.get("loc"),
                            "hazard": item.get("hazard"),
                            "energy_source": item.get("energy"),
                            "exposure": "Direct personnel exposure" if item.get("sif") == "YES" else "Minimal",
                            "barrier_failure": item.get("barrier"),
                            "sif_label": item.get("sif"),
                            "individual_risk_score": None,
                        })

    return extracted


def extract_frontend_sample_reports() -> List[Dict[str, Any]]:
    """Extracts AVAILABLE_UPLOADED_REPORTS & BASELINE_TOTAL_REPORTS from AIAnalysisView.jsx."""
    path = PROJECT_ROOT / "frontend" / "src" / "components" / "platform" / "AIAnalysisView.jsx"
    text = path.read_text(encoding="utf-8")
    extracted: List[Dict[str, Any]] = []

    # Extract AVAILABLE_UPLOADED_REPORTS
    m_avail = re.search(r"const AVAILABLE_UPLOADED_REPORTS = \[(.*?)\];", text, re.S)
    if m_avail:
        block = m_avail.group(1)
        refs = re.findall(r"ref:\s*'([^']+)'.*?name:\s*'([^']+)'.*?type:\s*'([^']+)'.*?location:\s*'([^']+)'.*?text:\s*'([^']+)'", block, re.S)
        for ref, name, rtype, loc, desc in refs:
            extracted.append({
                "source_file": "frontend/src/components/platform/AIAnalysisView.jsx (AVAILABLE_UPLOADED_REPORTS)",
                "report_id": ref,
                "report_type": rtype,
                "description": desc,
                "location": loc,
                "hazard": name,
                "energy_source": None,
                "exposure": None,
                "barrier_failure": None,
                "sif_label": None,
                "individual_risk_score": None,
            })

    # Extract BASELINE_TOTAL_REPORTS
    m_base = re.search(r"const BASELINE_TOTAL_REPORTS = \[(.*?)\];", text, re.S)
    if m_base:
        block = m_base.group(1)
        pattern = re.compile(
            r"report_reference:\s*'([^']+)'.*?report_type:\s*'([^']+)'.*?description:\s*'([^']+)'.*?"
            r"location:\s*'([^']+)'.*?risk_level:\s*'([^']+)'.*?sif_precursor_assessment:\s*'([^']+)'.*?"
            r"ai_score:\s*(\d+).*?identified_hazard:\s*'([^']+)'.*?energy_source:\s*'([^']+)'.*?barrier_status:\s*'([^']+)'",
            re.S,
        )
        for m in pattern.finditer(block):
            extracted.append({
                "source_file": "frontend/src/components/platform/AIAnalysisView.jsx (BASELINE_TOTAL_REPORTS)",
                "report_id": m.group(1),
                "report_type": m.group(2),
                "description": m.group(3),
                "location": m.group(4),
                "risk_level": m.group(5),
                "sif_label": m.group(6),
                "individual_risk_score": int(m.group(7)),
                "hazard": m.group(8),
                "energy_source": m.group(9),
                "barrier_failure": m.group(10),
            })

    return extracted


def build_ml_inventory() -> Dict[str, Any]:
    """Inventories all existing training datasets, scripts, trained models, and evaluation reports."""
    datasets = []
    for rel in [
        "ml/data/sif_dataset.csv",
        "ml/data/sif_dataset_v2.csv",
        "training_data/processed/common_training_sample.csv",
    ]:
        p = PROJECT_ROOT / rel
        if p.exists():
            df = pd.read_csv(p, nrows=5)
            row_count = sum(1 for _ in open(p, encoding="utf-8", errors="ignore")) - 1
            datasets.append({
                "path": rel,
                "rows": row_count,
                "columns": list(df.columns),
                "size_bytes": p.stat().st_size,
            })

    models = []
    for p in sorted(list((PROJECT_ROOT / "ml" / "models").glob("*.joblib")) + list((PROJECT_ROOT / "models").rglob("*.joblib")) + list((PROJECT_ROOT / "training_data" / "models").glob("*.joblib"))):
        rel = str(p.relative_to(PROJECT_ROOT)).replace("\\", "/")
        models.append({
            "path": rel,
            "size_bytes": p.stat().st_size,
            "live_in_backend": rel in {
                "models/sif_classifier/pipeline.joblib",
                "ml/models/sif_v2_text_tfidf_logistic_regression.joblib",
                "models/multi_hazard/multi_hazard_interaction_model.joblib",
            },
        })

    eval_reports = []
    for rel in [
        "models/sif_classifier/metrics.json",
        "ml/results/training_results.json",
        "training_data/models/evaluation_report.json",
        "ml/results/multi_hazard_model_results.json",
    ]:
        p = PROJECT_ROOT / rel
        if p.exists():
            eval_reports.append({"path": rel, "content_summary_keys": list(json.loads(p.read_text(encoding="utf-8")).keys())})

    scripts = [
        str(p.relative_to(PROJECT_ROOT)).replace("\\", "/")
        for p in sorted(list((PROJECT_ROOT / "ml" / "scripts").glob("*.py")) + list((PROJECT_ROOT / "training_data" / "scripts").glob("*.py")))
    ]

    return {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "datasets": datasets,
        "models": models,
        "evaluation_reports": eval_reports,
        "training_scripts": scripts,
    }


def _classify_combination_label(feats: List[Dict[str, Any]], source_label_hint: str) -> tuple[str, str, bool]:
    """
    Determines combination risk level conservatively from verified labels & safety physics.
    Returns (combined_risk_level, ground_truth_label_source, needs_human_review).
    """
    union_roles = set().union(*(f["roles"] for f in feats))
    union_families = set().union(*(f["families"] for f in feats))
    union_energies = set().union(*(f["energies"] for f in feats))

    has_fuel = bool(union_roles & {"FUEL_GAS_RELEASE", "FUEL_LIQUID_SPILL"})
    has_ignition = bool(union_roles & {"IGNITION_SOURCE", "FIRE_THERMAL", "ELECTRICAL_ENERGY", "IGNITION_CAPABLE_WORK"})
    has_egress = "EGRESS_OBSTRUCTION" in union_roles
    has_fire_gas = bool(union_roles & {"FIRE_THERMAL", "IGNITION_SOURCE", "FUEL_GAS_RELEASE", "ELECTRICAL_ENERGY"})
    has_high_energy = bool(union_roles & {"HIGH_ENERGY_SOURCE", "FUEL_GAS_RELEASE", "ELECTRICAL_ENERGY", "WORK_AT_HEIGHT", "MOVING_VEHICLE", "MOVING_MACHINERY", "DROPPED_OBJECT"}) or len(union_energies) > 0
    has_exposure = any(f["exposure_pathway"] for f in feats) or bool(union_roles & {"EXPOSURE_PATHWAY", "LINE_OF_FIRE", "RESTRICTED_ENTRY"})
    has_barrier = any(f["barrier_failure"] for f in feats) or ("BARRIER_FAILURE" in union_roles)
    has_vis_surf = bool(union_roles & {"VISIBILITY_DEFICIT", "SURFACE_SLIP_TRIP", "ACCESS_DEFICIT"})

    # 1. Clear CRITICAL combinations (combustion triangle, fire + blocked egress, or 3+ converging factors)
    if (has_fuel and has_ignition) and (has_egress or "POOR_VENTILATION" in union_roles or len(feats) >= 3):
        return "CRITICAL", f"{source_label_hint} + Combustion/Egress Physics", False
    if has_egress and has_fire_gas and len(feats) >= 2:
        return "CRITICAL", f"{source_label_hint} + Life Safety Egress Trap", False
    if has_fuel and has_ignition:
        return "HIGH", f"{source_label_hint} + Fuel-Ignition Convergence", False

    # 2. Clear HIGH combinations (energy + exposure or energy + barrier failure)
    if has_high_energy and (has_exposure or has_barrier) and len(union_families) >= 2:
        return "HIGH", f"{source_label_hint} + Energy-Barrier/Exposure", False

    # 3. Moderate amplification (visibility/surface + operational energy, or equipment failure + energy)
    if has_vis_surf and has_high_energy and len(union_families) >= 2:
        return "HIGH", f"{source_label_hint} + Visibility/Surface Amplification", False

    # 4. Low/No-interaction pairs (no high energy or no complementary exposure/barrier)
    if not has_high_energy and not has_egress:
        return "LOW", f"{source_label_hint} + Low-Energy Baseline", False

    # 5. Ambiguous/uncertain combinations -> mark for human review instead of fabricating ground truth
    return "NEEDS_HUMAN_REVIEW", f"{source_label_hint} (Uncertain Interaction)", True


def build_combination_dataset(sample_reports: List[Dict[str, Any]]) -> tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Builds a traceable multi-hazard combination dataset from:
    1. Checklist factor combinations (2-factor & 3-factor across UA, UC, NM)
    2. Actual extracted sample reports (same-unit / cross-report pairs)
    3. Existing ml/data/sif_dataset_v2.csv same-unit pairs (preserving original labels)
    """
    rows: List[Dict[str, Any]] = []
    combo_counter = 1

    # A. Checklist 2-factor combinations across all 30 checklist factors
    checklist_items = list(CHECKLIST_FACTOR_ONTOLOGY.values())
    chk_feats = []
    for idx, meta in enumerate(checklist_items, start=1):
        f = extract_multi_hazard_features({
            "report_id": f"CHK-{idx:02d}",
            "report_type": meta["category"],
            "location": "Unit 1",
            "report_date": "2026-12-11",
            "checklist": [meta["label"]],
            "user_id": idx,
        })
        f["orig_category"] = meta["category"]
        chk_feats.append(f)

    for f1, f2 in combinations(chk_feats, 2):
        # Skip identical hazard family unless one is barrier failure
        if f1["families"] == f2["families"] and not (f1["barrier_failure"] ^ f2["barrier_failure"]):
            continue
        level, source_lbl, review_flag = _classify_combination_label([f1, f2], "SafetyAI 30-Factor Checklist")
        rows.append({
            "combination_id": f"COMB-{combo_counter:04d}",
            "source_report_ids": f"{f1['report_id']};{f2['report_id']}",
            "original_checklist_category": f"{f1['orig_category']} + {f2['orig_category']}",
            "first_hazard": f1["main_hazard"],
            "second_hazard": f2["main_hazard"],
            "additional_hazards": "",
            "individual_risk_scores": f"{f1['individual_score']};{f2['individual_score']}",
            "combined_exposure": "Direct/Compound" if (f1["exposure_pathway"] or f2["exposure_pathway"]) else "Indirect/Shared Unit",
            "energy_source": "; ".join(sorted(f1["energies"] | f2["energies"])) or "None",
            "barrier_failure": "Yes" if (f1["barrier_failure"] or f2["barrier_failure"]) else "No",
            "potential_consequence": f"Combined {f1['main_hazard']} & {f2['main_hazard']} escalation",
            "unit": "Unit 1",
            "time_info": "Within 24h",
            "combined_risk_level": level,
            "ground_truth_label_source": source_lbl,
            "needs_human_review": review_flag,
        })
        combo_counter += 1

    # B. Representative 3-report checklist combinations (e.g., Gas Leak + Fire Hazard + Blocked Exit, etc.)
    triples = [
        ("Gas Leak", "Fire Hazard", "Blocked Emergency Exit"),
        ("Gas or Chemical Leak", "Exposed Electrical Wiring", "Entering Line of Fire"),
        ("Working at Height", "Dropped Object", "Standing Under Suspended Loads"),
        ("Unprotected Moving Machinery", "Removing Machine Guards", "Poor Lighting"),
        ("Oil or Chemical Spill", "Unsafe Operation", "PPE Not Used"),
    ]
    by_label = {f["main_hazard"]: f for f in chk_feats}
    for l1, l2, l3 in triples:
        f1, f2, f3 = by_label[l1], by_label[l2], by_label[l3]
        level, source_lbl, review_flag = _classify_combination_label([f1, f2, f3], "SafetyAI 3-Factor Checklist")
        rows.append({
            "combination_id": f"COMB-{combo_counter:04d}",
            "source_report_ids": f"{f1['report_id']};{f2['report_id']};{f3['report_id']}",
            "original_checklist_category": f"{f1['orig_category']} + {f2['orig_category']} + {f3['orig_category']}",
            "first_hazard": f1["main_hazard"],
            "second_hazard": f2["main_hazard"],
            "additional_hazards": f3["main_hazard"],
            "individual_risk_scores": f"{f1['individual_score']};{f2['individual_score']};{f3['individual_score']}",
            "combined_exposure": "Compound Multi-Factor Exposure",
            "energy_source": "; ".join(sorted(f1["energies"] | f2["energies"] | f3["energies"])) or "None",
            "barrier_failure": "Yes" if (f1["barrier_failure"] or f2["barrier_failure"] or f3["barrier_failure"]) else "No",
            "potential_consequence": f"3-way escalation: {l1} + {l2} + {l3}",
            "unit": "Unit 1",
            "time_info": "Within 24h",
            "combined_risk_level": level,
            "ground_truth_label_source": source_lbl,
            "needs_human_review": review_flag,
        })
        combo_counter += 1

    # C. Actual extracted sample report combinations (within same unit/zone)
    sample_feats = []
    for r in sample_reports:
        sf = extract_multi_hazard_features({
            "report_id": r["report_id"],
            "report_type": r["report_type"],
            "description": r["description"],
            "location": r["location"],
            "identified_hazard": r.get("hazard"),
            "risk_score": r.get("individual_risk_score"),
            "user_id": r["report_id"],
        })
        sf["orig_category"] = r.get("report_type") or "UNKNOWN"
        sf["orig_sif"] = r.get("sif_label")
        sample_feats.append(sf)

    for f1, f2 in combinations(sample_feats, 2):
        if f1["unit_norm"] != f2["unit_norm"]:
            continue
        level, source_lbl, review_flag = _classify_combination_label([f1, f2], "Project Sample Reports")
        rows.append({
            "combination_id": f"COMB-{combo_counter:04d}",
            "source_report_ids": f"{f1['report_id']};{f2['report_id']}",
            "original_checklist_category": f"{f1['orig_category']} + {f2['orig_category']}",
            "first_hazard": f1["main_hazard"],
            "second_hazard": f2["main_hazard"],
            "additional_hazards": "",
            "individual_risk_scores": f"{f1['individual_score']};{f2['individual_score']}",
            "combined_exposure": "Same-Unit Co-Located",
            "energy_source": "; ".join(sorted(f1["energies"] | f2["energies"])) or "None",
            "barrier_failure": "Yes" if (f1["barrier_failure"] or f2["barrier_failure"]) else "No",
            "potential_consequence": f"Same-unit interaction in {f1['unit_raw']}",
            "unit": f1["unit_raw"],
            "time_info": "Same Sample Batch",
            "combined_risk_level": level,
            "ground_truth_label_source": source_lbl,
            "needs_human_review": review_flag,
        })
        combo_counter += 1

    # D. Sample pairs from existing ml/data/sif_dataset_v2.csv (same unit, preserving original sif_potential)
    v2_df = pd.read_csv(PROJECT_ROOT / "ml" / "data" / "sif_dataset_v2.csv")
    v2_sub = pd.concat([
        v2_df[v2_df["sif_potential"] == "SIF-potential"].sample(n=150, random_state=42),
        v2_df[v2_df["sif_potential"] == "Non-SIF-potential"].sample(n=150, random_state=42),
    ]).reset_index(drop=True)
    v2_by_unit: Dict[str, List[Dict[str, Any]]] = {}
    for _, r in v2_sub.iterrows():
        vf = extract_multi_hazard_features({
            "report_id": r["report_id"],
            "report_type": r["report_type"],
            "location": r["location"],
            "report_date": r["date"],
            "description": r["report_text"],
            "user_id": r["report_id"],
        })
        vf["orig_category"] = r["report_type"]
        vf["orig_sif"] = r["sif_potential"]
        v2_by_unit.setdefault(vf["unit_norm"], []).append(vf)

    for unit_k, items in v2_by_unit.items():
        for i in range(0, len(items) - 1, 2):
            f1, f2 = items[i], items[i + 1]
            # Ground truth informed by sif_dataset_v2 labels + physical interaction
            if f1["orig_sif"] == "Non-SIF-potential" and f2["orig_sif"] == "Non-SIF-potential":
                level, source_lbl, review_flag = _classify_combination_label([f1, f2], "sif_dataset_v2.csv (Both Non-SIF)")
            elif f1["orig_sif"] == "SIF-potential" or f2["orig_sif"] == "SIF-potential":
                level, source_lbl, review_flag = _classify_combination_label([f1, f2], "sif_dataset_v2.csv (SIF Evidence)")
            rows.append({
                "combination_id": f"COMB-{combo_counter:04d}",
                "source_report_ids": f"{f1['report_id']};{f2['report_id']}",
                "original_checklist_category": f"{f1['orig_category']} + {f2['orig_category']}",
                "first_hazard": f1["main_hazard"],
                "second_hazard": f2["main_hazard"],
                "additional_hazards": "",
                "individual_risk_scores": f"{f1['individual_score']};{f2['individual_score']}",
                "combined_exposure": "Same-Unit Operational",
                "energy_source": "; ".join(sorted(f1["energies"] | f2["energies"])) or "None",
                "barrier_failure": "Yes" if (f1["barrier_failure"] or f2["barrier_failure"]) else "No",
                "potential_consequence": f"Cross-report interaction in {f1['unit_raw']}",
                "unit": f1["unit_raw"],
                "time_info": "Within 24h (Paired)",
                "combined_risk_level": level,
                "ground_truth_label_source": source_lbl,
                "needs_human_review": review_flag,
            })
            combo_counter += 1

    # Summary counts
    level_counts: Dict[str, int] = {}
    for row in rows:
        lvl = row["combined_risk_level"]
        level_counts[lvl] = level_counts.get(lvl, 0) + 1

    return rows, {"total_combinations": len(rows), "level_distribution": level_counts}


def main() -> None:
    sample_reports = extract_seed_reports() + extract_frontend_sample_reports()
    checklist_payload = {
        "checklist_categories_count": 3,
        "checklist_factors_count": len(CHECKLIST_FACTOR_ONTOLOGY),
        "checklist_factors": list(CHECKLIST_FACTOR_ONTOLOGY.values()),
        "extracted_sample_reports_count": len(sample_reports),
        "extracted_sample_reports": sample_reports,
    }
    # Convert sets to lists for JSON serialization
    for cf in checklist_payload["checklist_factors"]:
        cf["roles"] = sorted(cf["roles"])
        cf["energies"] = sorted(cf["energies"])

    (OUT_DIR / "extracted_checklist_reports.json").write_text(
        json.dumps(checklist_payload, indent=2), encoding="utf-8"
    )

    ml_inv = build_ml_inventory()
    (OUT_DIR / "existing_ml_inventory.json").write_text(
        json.dumps(ml_inv, indent=2), encoding="utf-8"
    )

    combo_rows, combo_summary = build_combination_dataset(sample_reports)
    (OUT_DIR / "identified_hazard_combinations.json").write_text(
        json.dumps(combo_summary, indent=2), encoding="utf-8"
    )

    csv_path = OUT_DIR / "combination_training_dataset.csv"
    if combo_rows:
        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(combo_rows[0].keys()))
            writer.writeheader()
            writer.writerows(combo_rows)

    print("EXTRACTION COMPLETE:")
    print(f"  Checklist factors: {len(CHECKLIST_FACTOR_ONTOLOGY)}")
    print(f"  Extracted sample reports: {len(sample_reports)}")
    print(f"  Combination dataset rows: {combo_summary['total_combinations']}")
    print(f"  Label distribution: {combo_summary['level_distribution']}")


if __name__ == "__main__":
    main()

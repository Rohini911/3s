"""
Thorough Validation of Extracted Combination Dataset & Existing Multi-Hazard Model
==================================================================================
Read-only validation script: does NOT overwrite any existing datasets or models.
Outputs `ml/multi_hazard_data/validation_report.json`.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Set

import joblib
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "ml" / "multi_hazard_data"
COMBO_CSV = DATA_DIR / "combination_training_dataset.csv"
EXTRACTED_JSON = DATA_DIR / "extracted_checklist_reports.json"
V2_CSV = PROJECT_ROOT / "ml" / "data" / "sif_dataset_v2.csv"
MODEL_PATH = PROJECT_ROOT / "models" / "multi_hazard" / "multi_hazard_interaction_model.joblib"
MODEL_RESULTS_PATH = PROJECT_ROOT / "ml" / "results" / "multi_hazard_model_results.json"


def run_validation() -> Dict[str, Any]:
    df = pd.read_csv(COMBO_CSV)
    extracted = json.loads(EXTRACTED_JSON.read_text(encoding="utf-8"))
    v2_df = pd.read_csv(V2_CSV, usecols=["report_id", "date", "location", "sif_potential"])
    v2_map = v2_df.set_index("report_id").to_dict(orient="index")

    sample_ids = {r["report_id"] for r in extracted["extracted_sample_reports"]}
    chk_ids = {f"CHK-{i:02d}" for i in range(1, 31)}

    # 1. Source distinguishability & traceability
    source_counts = Counter()
    untraceable_rows: List[str] = []
    timestamp_issues: List[Dict[str, Any]] = []
    invalid_combinations: List[Dict[str, Any]] = []
    questionable_labels: List[Dict[str, Any]] = []

    seen_report_sets: Dict[tuple, str] = {}
    duplicate_report_sets: List[Dict[str, Any]] = []
    seen_hazard_tuples: Dict[tuple, List[str]] = defaultdict(list)

    report_id_appearances: Counter = Counter()

    for _, row in df.iterrows():
        cid = row["combination_id"]
        src_ids = [s.strip() for s in str(row["source_report_ids"]).split(";") if s.strip()]
        for sid in src_ids:
            report_id_appearances[sid] += 1

        # Source type classification
        if all(s.startswith("CHK-") for s in src_ids):
            src_type = "generated_checklist_permutation"
        elif all(s.startswith("SYN-OIL-") for s in src_ids):
            src_type = "sif_dataset_v2_paired"
        else:
            src_type = "actual_project_sample_reports"
        source_counts[src_type] += 1

        # Traceability check
        for sid in src_ids:
            if sid.startswith("CHK-"):
                if sid not in chk_ids:
                    untraceable_rows.append(f"{cid}:{sid}")
            elif sid.startswith("SYN-OIL-"):
                if sid not in v2_map:
                    untraceable_rows.append(f"{cid}:{sid}")
            else:
                if sid not in sample_ids:
                    untraceable_rows.append(f"{cid}:{sid}")

        # Duplicate report-set check
        canon_set = tuple(sorted(src_ids))
        if canon_set in seen_report_sets:
            duplicate_report_sets.append({
                "combination_id": cid,
                "duplicate_of": seen_report_sets[canon_set],
                "source_report_ids": src_ids,
            })
        else:
            seen_report_sets[canon_set] = cid

        # Duplicate hazard-pair check
        haz_tuple = tuple(sorted([
            str(row["first_hazard"]).strip(),
            str(row["second_hazard"]).strip(),
            str(row["additional_hazards"] if pd.notna(row["additional_hazards"]) else "").strip(),
        ]))
        seen_hazard_tuples[haz_tuple].append(cid)

        # Invalid combination checks
        if str(row["first_hazard"]).strip().lower() == str(row["second_hazard"]).strip().lower():
            invalid_combinations.append({
                "combination_id": cid,
                "reason": "Identical first_hazard and second_hazard",
                "hazards": [row["first_hazard"], row["second_hazard"]],
            })

        energy = str(row["energy_source"]) if pd.notna(row["energy_source"]) else "None"
        barrier = str(row["barrier_failure"])
        lvl = str(row["combined_risk_level"])

        if lvl in ("HIGH", "CRITICAL") and energy == "None" and barrier == "No":
            invalid_combinations.append({
                "combination_id": cid,
                "reason": "HIGH/CRITICAL label without energy source or barrier failure",
                "combined_risk_level": lvl,
            })

        # Check for over-escalated low-energy + PPE/housekeeping pairs
        low_energy_only = {"Slip, Trip or Fall Risk", "Uneven or Slippery Surface", "Poor Lighting", "PPE Not Used", "Incorrect PPE Used", "Unsafe Manual Handling"}
        if lvl == "HIGH" and row["first_hazard"] in low_energy_only and row["second_hazard"] in low_energy_only:
            questionable_labels.append({
                "combination_id": cid,
                "first_hazard": row["first_hazard"],
                "second_hazard": row["second_hazard"],
                "assigned_label": lvl,
                "reason": "Both hazards are low-energy surface/PPE/manual-handling factors; HIGH escalation lacks high-energy vector",
            })

        # 24-hour & timestamp verification for sif_dataset_v2 pairs
        if src_type == "sif_dataset_v2_paired" and len(src_ids) == 2:
            d1 = v2_map.get(src_ids[0], {}).get("date")
            d2 = v2_map.get(src_ids[1], {}).get("date")
            if d1 and d2 and d1 != d2:
                try:
                    dt1 = datetime.strptime(str(d1), "%Y-%m-%d")
                    dt2 = datetime.strptime(str(d2), "%Y-%m-%d")
                    diff_days = abs((dt1 - dt2).days)
                    if diff_days > 1:
                        timestamp_issues.append({
                            "combination_id": cid,
                            "dates": [d1, d2],
                            "diff_days": diff_days,
                        })
                except ValueError:
                    pass

    duplicate_hazard_pairs = [
        {"hazards": list(k), "count": len(v), "combination_ids": v[:5]}
        for k, v in seen_hazard_tuples.items()
        if len(v) > 1
    ]

    # Data leakage analysis: shared source_report_ids across rows
    shared_reports = {k: c for k, c in report_id_appearances.items() if c > 1}

    # Missing values check
    missing_summary = {
        col: int(df[col].isna().sum())
        for col in df.columns
        if df[col].isna().sum() > 0
    }

    # Existing multi_hazard_interaction_model.joblib inspection
    model_info: Dict[str, Any] = {"exists": MODEL_PATH.exists()}
    if MODEL_PATH.exists():
        mdl = joblib.load(MODEL_PATH)
        model_info["estimator_type"] = type(mdl).__name__
        model_info["params"] = {
            k: v for k, v in mdl.get_params().items()
            if k in ("n_estimators", "max_depth", "class_weight", "random_state")
        }
        if hasattr(mdl, "feature_importances_"):
            model_info["feature_importances"] = [round(float(x), 4) for x in mdl.feature_importances_]
    if MODEL_RESULTS_PATH.exists():
        res = json.loads(MODEL_RESULTS_PATH.read_text(encoding="utf-8"))
        model_info["recorded_metrics"] = res.get("models", {}).get(res.get("selected_model"))
        model_info["recorded_dataset_stats"] = res.get("dataset_stats")
        model_info["recorded_feature_names"] = res.get("feature_names")

    label_dist = df["combined_risk_level"].value_counts().to_dict()

    report = {
        "validated_at_utc": datetime.now(timezone.utc).isoformat(),
        "total_records": int(len(df)),
        "source_breakdown": dict(source_counts),
        "untraceable_source_ids": untraceable_rows,
        "label_distribution": label_dist,
        "valid_combinations_count": int(len(df) - len(invalid_combinations) - len(questionable_labels)),
        "invalid_combinations_count": len(invalid_combinations),
        "invalid_combinations": invalid_combinations,
        "questionable_overescalated_count": len(questionable_labels),
        "questionable_overescalated_samples": questionable_labels[:10],
        "duplicate_report_sets_count": len(duplicate_report_sets),
        "duplicate_hazard_pairs_count": len(duplicate_hazard_pairs),
        "duplicate_hazard_pairs_sample": duplicate_hazard_pairs[:10],
        "timestamp_24h_violations_in_v2_pairs": len(timestamp_issues),
        "timestamp_24h_sample": timestamp_issues[:5],
        "data_leakage_findings": {
            "shared_source_report_ids_count": len(shared_reports),
            "max_appearances_per_report_id": max(report_id_appearances.values()) if report_id_appearances else 0,
            "risk": "Random train/test split will leak source reports across splits (e.g. CHK-* factors appear up to 29 times). Must use GroupShuffleSplit / connected-component grouping.",
        },
        "missing_values_by_column": missing_summary,
        "existing_multi_hazard_model": model_info,
        "training_readiness": {
            "ready_as_is": False,
            "blocking_issues": [
                f"{len(questionable_labels)} low-energy checklist pairs (e.g. Slip/Trip + PPE Not Used) were over-labeled HIGH without a high-energy vector.",
                f"{len(timestamp_issues)} sif_dataset_v2.csv pairs violate the 24-hour window (source dates span 2015-2025, >1 day apart).",
                f"{label_dist.get('NEEDS_HUMAN_REVIEW', 0)} uncertain rows are marked NEEDS_HUMAN_REVIEW and must be excluded from supervised training.",
                "Random split leaks shared CHK-* report IDs across train/val/test; grouped splitting is required.",
            ],
        },
    }

    (DATA_DIR / "validation_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return report


if __name__ == "__main__":
    run_validation()

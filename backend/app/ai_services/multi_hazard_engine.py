"""
Data-Driven Multi-Hazard Risk Intelligence Engine
=================================================
Discovers dangerous multi-hazard combinations across safety reports (checklist-based,
narrative-based, or mixed) using:
1. Checklist Factor Ontology derived from the 30 SafetyAI checklist factors
   (NEAR_MISS, UNSAFE_ACT, UNSAFE_CONDITION).
2. General physical/safety interaction mechanisms (Combustion/Ignition, Energy+Exposure,
   Energy+Barrier Failure, Containment/Equipment Degradation, Egress+Fire Trap,
   Visibility/Surface Amplification).
3. Strict operational correlation rules:
   - Evaluates individual reports independently (preserving individual scores)
   - Correlates reports from DIFFERENT reporting users
   - Matches reports belonging to the SAME normalized operating unit
   - Considers only reports within a 24-hour window
   - Prevents duplicate combinations
4. Trained Multi-Hazard Interaction ML Model (`multi_hazard_interaction_model.joblib`)
   integrated with deterministic energy, exposure, severity, and barrier-failure scoring.
"""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from itertools import combinations
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from .barrier_analysis import analyze_barriers
from .energy_exposure_analysis import analyze_energy_and_exposure
from .hazard_detection import HAZARD_SEVERITY_WEIGHTS, detect_all_hazards, detect_hazard
from .sif_assessment import classify_risk_level, compute_maut_risk_score, get_risk_tier
from .sif_ml_inference import predict_sif_potential

logger = logging.getLogger("multi_hazard_engine")

try:
    import joblib
except ImportError:
    joblib = None

# ==============================================================================
# 1. CHECKLIST FACTOR ONTOLOGY (30 FACTORS FROM SAFETYAI CHECKLISTS)
# ==============================================================================
# Derived directly from CLASSIFICATION_CHECKLISTS in AIAnalysisView.jsx and
# SAFETY_FACTOR_CATEGORY_MAP in context_analyzer.py.

CHECKLIST_FACTOR_ONTOLOGY: Dict[str, Dict[str, Any]] = {
    # --- NEAR_MISS (10) ---
    "slip, trip or fall risk": {
        "label": "Slip, Trip or Fall Risk",
        "category": "NEAR_MISS",
        "family": "SLIP_TRIP_SURFACE",
        "roles": {"SURFACE_SLIP_TRIP", "UNSAFE_CONDITION_SURFACE"},
        "energies": {"GRAVITY", "KINETIC"},
        "base_severity": 3,
        "barrier_failure": False,
        "exposure_pathway": False,
    },
    "working at height": {
        "label": "Working at Height",
        "category": "NEAR_MISS",
        "family": "GRAVITY_HEIGHT",
        "roles": {"WORK_AT_HEIGHT", "HIGH_ENERGY_SOURCE"},
        "energies": {"GRAVITY"},
        "base_severity": 7,
        "barrier_failure": False,
        "exposure_pathway": True,
    },
    "dropped object": {
        "label": "Dropped Object",
        "category": "NEAR_MISS",
        "family": "SUSPENDED_LOAD",
        "roles": {"DROPPED_OBJECT", "HIGH_ENERGY_SOURCE"},
        "energies": {"GRAVITY"},
        "base_severity": 7,
        "barrier_failure": False,
        "exposure_pathway": False,
    },
    "near miss with vehicle": {
        "label": "Near Miss with Vehicle",
        "category": "NEAR_MISS",
        "family": "VEHICLE_TRAFFIC",
        "roles": {"MOVING_VEHICLE", "HIGH_ENERGY_SOURCE"},
        "energies": {"KINETIC"},
        "base_severity": 7,
        "barrier_failure": False,
        "exposure_pathway": True,
    },
    "near miss with moving equipment": {
        "label": "Near Miss with Moving Equipment",
        "category": "NEAR_MISS",
        "family": "MOVING_MACHINERY",
        "roles": {"MOVING_MACHINERY", "HIGH_ENERGY_SOURCE"},
        "energies": {"KINETIC"},
        "base_severity": 7,
        "barrier_failure": False,
        "exposure_pathway": True,
    },
    "equipment failure": {
        "label": "Equipment Failure",
        "category": "NEAR_MISS",
        "family": "EQUIPMENT_FAILURE",
        "roles": {"EQUIPMENT_FAILURE", "CONTAINMENT_WEAKNESS"},
        "energies": set(),
        "base_severity": 5,
        "barrier_failure": True,
        "exposure_pathway": False,
    },
    "electrical hazard": {
        "label": "Electrical Hazard",
        "category": "NEAR_MISS",
        "family": "ELECTRICAL",
        "roles": {"ELECTRICAL_ENERGY", "IGNITION_SOURCE", "HIGH_ENERGY_SOURCE"},
        "energies": {"ELECTRICAL"},
        "base_severity": 7,
        "barrier_failure": False,
        "exposure_pathway": False,
    },
    "fire or explosion risk": {
        "label": "Fire or Explosion Risk",
        "category": "NEAR_MISS",
        "family": "IGNITION_FIRE",
        "roles": {"IGNITION_SOURCE", "FIRE_THERMAL", "HIGH_ENERGY_SOURCE"},
        "energies": {"THERMAL"},
        "base_severity": 8,
        "barrier_failure": False,
        "exposure_pathway": False,
    },
    "gas or chemical leak": {
        "label": "Gas or Chemical Leak",
        "category": "NEAR_MISS",
        "family": "GAS_CHEMICAL_LEAK",
        "roles": {"FUEL_GAS_RELEASE", "CHEMICAL_TOXIC", "HIGH_ENERGY_SOURCE"},
        "energies": {"CHEMICAL", "HIGH_PRESSURE / PNEUMATIC / HYDRAULIC"},
        "base_severity": 7,
        "barrier_failure": False,
        "exposure_pathway": False,
    },
    "unsafe work permit / loto issue": {
        "label": "Unsafe Work Permit / LOTO Issue",
        "category": "NEAR_MISS",
        "family": "BARRIER_LOTO_PTW",
        "roles": {"BARRIER_FAILURE", "LOTO_PTW_DEFICIT"},
        "energies": set(),
        "base_severity": 6,
        "barrier_failure": True,
        "exposure_pathway": False,
    },
    # --- UNSAFE_ACT (10) ---
    "ppe not used": {
        "label": "PPE Not Used",
        "category": "UNSAFE_ACT",
        "family": "PPE_DEFICIT",
        "roles": {"BARRIER_FAILURE", "PPE_DEFICIT"},
        "energies": set(),
        "base_severity": 4,
        "barrier_failure": True,
        "exposure_pathway": False,
    },
    "incorrect ppe used": {
        "label": "Incorrect PPE Used",
        "category": "UNSAFE_ACT",
        "family": "PPE_DEFICIT",
        "roles": {"BARRIER_FAILURE", "PPE_DEFICIT"},
        "energies": set(),
        "base_severity": 4,
        "barrier_failure": True,
        "exposure_pathway": False,
    },
    "procedure not followed": {
        "label": "Procedure Not Followed",
        "category": "UNSAFE_ACT",
        "family": "PROCEDURAL_DEFICIT",
        "roles": {"BARRIER_FAILURE", "PROCEDURAL_VIOLATION"},
        "energies": set(),
        "base_severity": 5,
        "barrier_failure": True,
        "exposure_pathway": False,
    },
    "unsafe operation": {
        "label": "Unsafe Operation",
        "category": "UNSAFE_ACT",
        "family": "UNSAFE_OPERATION",
        "roles": {"UNSAFE_ACT_OPERATION", "IGNITION_CAPABLE_WORK"},
        "energies": {"KINETIC"},
        "base_severity": 5,
        "barrier_failure": False,
        "exposure_pathway": True,
    },
    "working at height without protection": {
        "label": "Working at Height Without Protection",
        "category": "UNSAFE_ACT",
        "family": "HEIGHT_BARRIER_DEFICIT",
        "roles": {"WORK_AT_HEIGHT", "BARRIER_FAILURE", "EXPOSURE_PATHWAY", "HIGH_ENERGY_SOURCE"},
        "energies": {"GRAVITY"},
        "base_severity": 8,
        "barrier_failure": True,
        "exposure_pathway": True,
    },
    "unsafe manual handling": {
        "label": "Unsafe Manual Handling",
        "category": "UNSAFE_ACT",
        "family": "MANUAL_HANDLING",
        "roles": {"MANUAL_HANDLING"},
        "energies": {"KINETIC"},
        "base_severity": 3,
        "barrier_failure": False,
        "exposure_pathway": True,
    },
    "entering restricted areas": {
        "label": "Entering Restricted Areas",
        "category": "UNSAFE_ACT",
        "family": "EXPOSURE_RESTRICTED",
        "roles": {"EXPOSURE_PATHWAY", "RESTRICTED_ENTRY"},
        "energies": set(),
        "base_severity": 5,
        "barrier_failure": True,
        "exposure_pathway": True,
    },
    "entering line of fire": {
        "label": "Entering Line of Fire",
        "category": "UNSAFE_ACT",
        "family": "LINE_OF_FIRE",
        "roles": {"EXPOSURE_PATHWAY", "LINE_OF_FIRE"},
        "energies": set(),
        "base_severity": 6,
        "barrier_failure": False,
        "exposure_pathway": True,
    },
    "standing under suspended loads": {
        "label": "Standing Under Suspended Loads",
        "category": "UNSAFE_ACT",
        "family": "SUSPENDED_LOAD",
        "roles": {"EXPOSURE_PATHWAY", "LINE_OF_FIRE", "DROPPED_OBJECT"},
        "energies": {"GRAVITY"},
        "base_severity": 8,
        "barrier_failure": False,
        "exposure_pathway": True,
    },
    "removing machine guards": {
        "label": "Removing Machine Guards",
        "category": "UNSAFE_ACT",
        "family": "MACHINE_GUARDING",
        "roles": {"BARRIER_FAILURE", "GUARD_DEFICIT"},
        "energies": set(),
        "base_severity": 6,
        "barrier_failure": True,
        "exposure_pathway": False,
    },
    # --- UNSAFE_CONDITION (10) ---
    "uneven or slippery surface": {
        "label": "Uneven or Slippery Surface",
        "category": "UNSAFE_CONDITION",
        "family": "SLIP_TRIP_SURFACE",
        "roles": {"SURFACE_SLIP_TRIP", "UNSAFE_CONDITION_SURFACE"},
        "energies": {"GRAVITY"},
        "base_severity": 3,
        "barrier_failure": False,
        "exposure_pathway": False,
    },
    "poor lighting": {
        "label": "Poor Lighting",
        "category": "UNSAFE_CONDITION",
        "family": "VISIBILITY_DEFICIT",
        "roles": {"VISIBILITY_DEFICIT"},
        "energies": set(),
        "base_severity": 3,
        "barrier_failure": False,
        "exposure_pathway": False,
    },
    "unsafe access": {
        "label": "Unsafe Access",
        "category": "UNSAFE_CONDITION",
        "family": "ACCESS_DEFICIT",
        "roles": {"ACCESS_DEFICIT", "EXPOSURE_PATHWAY"},
        "energies": {"GRAVITY"},
        "base_severity": 4,
        "barrier_failure": True,
        "exposure_pathway": True,
    },
    "blocked emergency exit": {
        "label": "Blocked Emergency Exit",
        "category": "UNSAFE_CONDITION",
        "family": "EGRESS_OBSTRUCTION",
        "roles": {"EGRESS_OBSTRUCTION", "BARRIER_FAILURE"},
        "energies": set(),
        "base_severity": 5,
        "barrier_failure": True,
        "exposure_pathway": False,
    },
    "exposed electrical wiring": {
        "label": "Exposed Electrical Wiring",
        "category": "UNSAFE_CONDITION",
        "family": "ELECTRICAL",
        "roles": {"ELECTRICAL_ENERGY", "IGNITION_SOURCE", "BARRIER_FAILURE", "HIGH_ENERGY_SOURCE"},
        "energies": {"ELECTRICAL"},
        "base_severity": 7,
        "barrier_failure": True,
        "exposure_pathway": False,
    },
    "fire hazard": {
        "label": "Fire Hazard",
        "category": "UNSAFE_CONDITION",
        "family": "IGNITION_FIRE",
        "roles": {"IGNITION_SOURCE", "FIRE_THERMAL", "HIGH_ENERGY_SOURCE"},
        "energies": {"THERMAL"},
        "base_severity": 7,
        "barrier_failure": False,
        "exposure_pathway": False,
    },
    "gas leak": {
        "label": "Gas Leak",
        "category": "UNSAFE_CONDITION",
        "family": "GAS_CHEMICAL_LEAK",
        "roles": {"FUEL_GAS_RELEASE", "HIGH_ENERGY_SOURCE"},
        "energies": {"CHEMICAL", "HIGH_PRESSURE / PNEUMATIC / HYDRAULIC"},
        "base_severity": 7,
        "barrier_failure": False,
        "exposure_pathway": False,
    },
    "oil or chemical spill": {
        "label": "Oil or Chemical Spill",
        "category": "UNSAFE_CONDITION",
        "family": "CHEMICAL_SPILL",
        "roles": {"FUEL_LIQUID_SPILL", "CHEMICAL_TOXIC", "SURFACE_SLIP_TRIP"},
        "energies": {"CHEMICAL"},
        "base_severity": 5,
        "barrier_failure": False,
        "exposure_pathway": False,
    },
    "unprotected moving machinery": {
        "label": "Unprotected Moving Machinery",
        "category": "UNSAFE_CONDITION",
        "family": "MOVING_MACHINERY",
        "roles": {"MOVING_MACHINERY", "BARRIER_FAILURE", "HIGH_ENERGY_SOURCE"},
        "energies": {"KINETIC"},
        "base_severity": 7,
        "barrier_failure": True,
        "exposure_pathway": False,
    },
    "missing barricades or warning signs": {
        "label": "Missing Barricades or Warning Signs",
        "category": "UNSAFE_CONDITION",
        "family": "BARRICADE_DEFICIT",
        "roles": {"BARRIER_FAILURE", "BARRICADE_DEFICIT"},
        "energies": set(),
        "base_severity": 4,
        "barrier_failure": True,
        "exposure_pathway": False,
    },
}

# ==============================================================================
# 2. TRAINED MULTI-HAZARD INTERACTION MODEL LOADER
# ==============================================================================

_MH_MODEL = None
_MH_MODEL_LOAD_ATTEMPTED = False
_MH_MODEL_PATH: Optional[Path] = None


def _resolve_multi_hazard_model_path() -> Optional[Path]:
    current = Path(__file__).resolve()
    try:
        project_root = current.parents[3]
    except IndexError:
        project_root = current.parent
    candidates = [
        project_root / "models" / "multi_hazard_v2" / "multi_hazard_v2_model.joblib",
        Path.cwd() / "models" / "multi_hazard_v2" / "multi_hazard_v2_model.joblib",
        project_root / "models" / "multi_hazard" / "multi_hazard_interaction_model.joblib",
        project_root / "ml" / "models" / "multi_hazard_interaction_model.joblib",
        Path.cwd() / "models" / "multi_hazard" / "multi_hazard_interaction_model.joblib",
        Path.cwd() / "ml" / "models" / "multi_hazard_interaction_model.joblib",
    ]
    for p in candidates:
        if p.is_file():
            return p
    return None


def get_multi_hazard_model():
    """Loads the trained multi-hazard interaction classifier singleton if present."""
    global _MH_MODEL, _MH_MODEL_LOAD_ATTEMPTED, _MH_MODEL_PATH
    if _MH_MODEL is not None:
        return _MH_MODEL
    if _MH_MODEL_LOAD_ATTEMPTED:
        return None
    _MH_MODEL_LOAD_ATTEMPTED = True
    if joblib is None:
        return None
    path = _resolve_multi_hazard_model_path()
    if not path:
        logger.warning("Multi-hazard ML model not found; using physics/checklist scoring only.")
        return None
    try:
        _MH_MODEL = joblib.load(path)
        _MH_MODEL_PATH = path
        logger.info(f"Loaded multi-hazard ML model from {path}")
        return _MH_MODEL
    except Exception as exc:
        logger.warning(f"Failed to load multi-hazard ML model: {exc}")
        return None


# ==============================================================================
# 3. REPORT FEATURE EXTRACTION & NORMALIZATION
# ==============================================================================

def normalize_unit_name(loc: Optional[str]) -> str:
    """Normalizes operating unit/location names for exact unit matching."""
    if not loc:
        return "unknown-unit"
    s = str(loc).strip().lower()
    m = re.search(r'unit\s*[-_#]?\s*0*(\d+)', s, re.IGNORECASE)
    if m:
        return f"unit-{int(m.group(1))}"
    s = re.sub(r'[-_]+', ' ', s)
    return re.sub(r'\s+', ' ', s).strip()


def parse_report_timestamp(report: Dict[str, Any]) -> Optional[datetime]:
    """Parses report timestamp from created_at, timestamp, or report_date."""
    for key in ("created_at", "timestamp", "submitted_at", "report_date", "date"):
        val = report.get(key)
        if not val:
            continue
        if isinstance(val, datetime):
            return val
        if isinstance(val, date):
            return datetime(val.year, val.month, val.day)
        s = str(val).strip()
        if not s:
            continue
        for fmt in ("%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                return datetime.strptime(s[:26], fmt)
            except ValueError:
                continue
        try:
            return datetime.fromisoformat(s.replace("Z", "+00:00")).replace(tzinfo=None)
        except ValueError:
            continue
    return None


def extract_checklist_factors_from_report(report: Dict[str, Any]) -> List[str]:
    """Extracts structured checklist safety factors from report fields."""
    factors: List[str] = []
    if isinstance(report.get("safety_factors"), list):
        factors.extend(str(f).strip() for f in report["safety_factors"] if str(f).strip())
    if isinstance(report.get("checklist"), list):
        factors.extend(str(f).strip() for f in report["checklist"] if str(f).strip())

    for field in ("additional_context", "description", "report_text"):
        txt = report.get(field) or ""
        if "Safety Factors:" in txt:
            part = txt.split("Safety Factors:", 1)[1].split("\n\n", 1)[0]
            protected = re.sub(r'(?i)slip,\s*trip or fall risk', '__SLIP_TRIP__', part)
            for item in re.split(r'[,;\n]\s*', protected):
                clean = item.strip(" -\t\r")
                if clean:
                    factors.append("Slip, Trip or Fall Risk" if clean == "__SLIP_TRIP__" else clean)
        if "Selected Safety Factors:" in txt:
            part = txt.split("Selected Safety Factors:", 1)[1].split("\n\n", 1)[0]
            for line in part.splitlines():
                clean = line.strip(" -\t\r")
                if clean:
                    factors.append(clean)

    # Deduplicate preserving order
    seen: Set[str] = set()
    unique: List[str] = []
    for f in factors:
        low = f.lower()
        if low not in seen:
            seen.add(low)
            unique.append(f)
    return unique


def _roles_from_text(text: str) -> Tuple[Set[str], Set[str], Set[str], bool, bool]:
    """Extracts semantic roles, hazard families, energies, barrier failure, and exposure from text."""
    t_low = (text or "").lower()
    roles: Set[str] = set()
    families: Set[str] = set()
    energies: Set[str] = set()
    barrier_failure = False
    exposure_pathway = False

    # Check ontology labels mentioned directly in text
    for key, meta in CHECKLIST_FACTOR_ONTOLOGY.items():
        if key in t_low:
            roles.update(meta["roles"])
            families.add(meta["family"])
            energies.update(meta["energies"])
            barrier_failure = barrier_failure or meta["barrier_failure"]
            exposure_pathway = exposure_pathway or meta["exposure_pathway"]

    # Supplement with deterministic NLP analyzers
    energy_res = analyze_energy_and_exposure(text)
    for e in energy_res.get("all_energy_sources", []):
        energies.add(e)
        roles.add("HIGH_ENERGY_SOURCE")
    if energy_res.get("energy_source") not in (None, "UNKNOWN", "MULTIPLE"):
        energies.add(energy_res["energy_source"])

    exp_str = (energy_res.get("exposure") or "").lower()
    if any(k in exp_str for k in ["line-of-fire", "confined", "live", "fall edge", "trajectory", "restricted"]):
        exposure_pathway = True
        roles.add("EXPOSURE_PATHWAY")
    if "line-of-fire" in exp_str or "line of fire" in t_low or "line-of-fire" in t_low:
        roles.add("LINE_OF_FIRE")

    barrier_res = analyze_barriers(text)
    if barrier_res.get("status") in {"BARRIER_MISSING", "BARRIER_FAILED", "BARRIER_BYPASSED", "BARRIER_COMPROMISED"}:
        barrier_failure = True
        roles.add("BARRIER_FAILURE")

    # Specific hazard role detectors (covering hydrogen/flammable gas, ignition, electrical, pressure, egress, etc.)
    if re.search(r'\b(hydrogen|h2|gas\s*leak|flange\s*hiss|methane|propane|lpg|hydrocarbon|lel|flammable\s+gas)\b', t_low):
        roles.add("FUEL_GAS_RELEASE")
        roles.add("HIGH_ENERGY_SOURCE")
        families.add("GAS_CHEMICAL_LEAK")
    if re.search(r'\b(welding|hot\s*work|spark\w*|open\s*flame|torch|grinding|ignition|fire|burner|furnace)\b', re.sub(r'\bline[- ]of[- ]fire\b', '', t_low)):
        roles.add("IGNITION_SOURCE")
        roles.add("FIRE_THERMAL")
        families.add("IGNITION_FIRE")
    if re.search(r'\b(electrical|exposed\s+wiring|arc\s*flash|short\s+circuit|live\s+wire|switchgear|11kv|415v|breaker)\b', t_low):
        roles.add("ELECTRICAL_ENERGY")
        roles.add("IGNITION_SOURCE")
        families.add("ELECTRICAL")
    if re.search(r'\b(high[- ]pressure|pressurized|hydraulic|pneumatic|overpressure|blowout|relief\s+valve|\d+\s*bar|\d+\s*psi)\b', t_low):
        roles.add("HIGH_ENERGY_SOURCE")
        roles.add("PRESSURE_SYSTEM")
        families.add("PRESSURE_SYSTEM")
    if re.search(r'\b(oil\s+spill|fuel\s+leak|chemical\s+spill|acid|caustic|solvent)\b', t_low):
        roles.add("FUEL_LIQUID_SPILL")
        roles.add("CHEMICAL_TOXIC")
        families.add("CHEMICAL_SPILL")
    if re.search(r'\b(blocked\s+(?:emergency\s+)?exit|obstructed\s+exit|egress|fire\s+door\s+blocked)\b', t_low):
        roles.add("EGRESS_OBSTRUCTION")
        roles.add("BARRIER_FAILURE")
        families.add("EGRESS_OBSTRUCTION")
    if re.search(r'\b(poor\s+lighting|dim\s+light|dark\s+area|visibility)\b', t_low):
        roles.add("VISIBILITY_DEFICIT")
        families.add("VISIBILITY_DEFICIT")
    if re.search(r'\b(slippery|wet\s+floor|puddle|uneven\s+surface|trip\s+hazard)\b', t_low):
        roles.add("SURFACE_SLIP_TRIP")
        families.add("SLIP_TRIP_SURFACE")
    if re.search(r'\b(loto|lockout|tagout|permit|ptw|without\s+isolation)\b', t_low):
        roles.add("BARRIER_FAILURE")
        roles.add("LOTO_PTW_DEFICIT")
        families.add("BARRIER_LOTO_PTW")
        barrier_failure = True
    if re.search(r'\b(missing\s+guard|guard\s+removed|unguarded|unprotected\s+moving|interlock\s+bypassed)\b', t_low):
        roles.add("BARRIER_FAILURE")
        roles.add("GUARD_DEFICIT")
        families.add("MACHINE_GUARDING")
        barrier_failure = True
    if re.search(r'\b(poor\s+ventilation|unventilated|confined\s+space|enclosed\s+area)\b', t_low):
        roles.add("POOR_VENTILATION")
        families.add("CONFINED_ATMOSPHERE")
    if re.search(r'\b(working\s+at\s+height|work\s+at\s+height|scaffold|ladder|fall\s+from\s+height|roof\s+edge)\b', t_low):
        roles.add("WORK_AT_HEIGHT")
        roles.add("HIGH_ENERGY_SOURCE")
        families.add("GRAVITY_HEIGHT")
    if re.search(r'\b(missing\s+fall\s+protection|no\s+harness|without\s+harness|not\s+tied\s+off)\b', t_low):
        roles.add("BARRIER_FAILURE")
        families.add("HEIGHT_BARRIER_DEFICIT")
        barrier_failure = True
    if re.search(r'\b(forklift|truck|vehicle|crane|suspended\s+load|moving\s+equipment|rotating)\b', t_low):
        roles.add("HIGH_ENERGY_SOURCE")
        if "forklift" in t_low or "vehicle" in t_low or "truck" in t_low:
            roles.add("MOVING_VEHICLE")
            families.add("VEHICLE_TRAFFIC")
        if "suspended" in t_low or "crane" in t_low:
            roles.add("DROPPED_OBJECT")
            families.add("SUSPENDED_LOAD")
        if "moving equipment" in t_low or "rotating" in t_low:
            roles.add("MOVING_MACHINERY")
            families.add("MOVING_MACHINERY")

    return roles, families, energies, barrier_failure, exposure_pathway


def extract_multi_hazard_features(report: Dict[str, Any]) -> Dict[str, Any]:
    """
    Extracts independent risk score, main hazard, checklist factors, semantic roles,
    energy vectors, barrier state, user_id, unit, and timestamp for a single report.
    """
    ref = report.get("report_reference") or report.get("report_id") or f"REP-{report.get('id', '000')}"
    desc = (report.get("description") or report.get("report_text") or "").strip()
    add_ctx = (report.get("additional_context") or "").strip()
    checklist = extract_checklist_factors_from_report(report)
    full_text = f"{desc} {add_ctx} {' '.join(checklist)}".strip()

    roles, families, energies, barrier_failure, exposure_pathway = _roles_from_text(full_text)

    # Enrich from explicit checklist factors
    for factor in checklist:
        meta = CHECKLIST_FACTOR_ONTOLOGY.get(factor.lower())
        if meta:
            roles.update(meta["roles"])
            families.add(meta["family"])
            energies.update(meta["energies"])
            barrier_failure = barrier_failure or meta["barrier_failure"]
            exposure_pathway = exposure_pathway or meta["exposure_pathway"]

    # Determine main hazard label cleanly
    detected_hazards = detect_all_hazards(full_text)
    explicit_hazard = report.get("identified_hazard") or report.get("hazard")
    if checklist:
        main_hazard = ", ".join(checklist[:2])
    elif explicit_hazard and explicit_hazard not in ("UNKNOWN", "Insufficient Information"):
        main_hazard = explicit_hazard
    elif detected_hazards:
        main_hazard = detect_hazard(full_text) or detected_hazards[0]
    else:
        main_hazard = "Operational Safety Observation"

    # Preserve existing individual score if supplied, else compute independently
    indiv_score = report.get("risk_score") or report.get("ai_sif_score")
    if indiv_score is None:
        energy_res = analyze_energy_and_exposure(full_text)
        barrier_res = analyze_barriers(full_text)
        indiv_score = compute_maut_risk_score(
            hazard=main_hazard,
            energy_source=energy_res.get("energy_source"),
            exposure=energy_res.get("exposure"),
            barrier_status=barrier_res.get("status", "BARRIER_INSUFFICIENT_INFO"),
            text=full_text,
            all_hazards=detected_hazards,
            all_energy_sources=energy_res.get("all_energy_sources", []),
        )
    indiv_score = int(indiv_score)
    indiv_level = (report.get("risk_level") or get_risk_tier(indiv_score)).upper()

    # Individual ML probability (reuse existing trained SIF TF-IDF model)
    ml_prob = 0.5
    if predict_sif_potential is not None and full_text:
        try:
            ml_res = predict_sif_potential(full_text)
            if isinstance(ml_res, dict) and ml_res.get("status") == "SUCCESS":
                ml_prob = float(ml_res.get("sif_probability", 0.5))
        except Exception:
            pass

    unit_raw = report.get("location") or report.get("unit") or report.get("site") or "Unknown Unit"
    user_id = report.get("user_id")
    if user_id is None:
        user_id = report.get("reported_by") or report.get("reporter_id")

    return {
        "report_id": ref,
        "db_id": report.get("id"),
        "user_id": user_id,
        "unit_raw": unit_raw,
        "unit_norm": normalize_unit_name(unit_raw),
        "timestamp": parse_report_timestamp(report),
        "report_type": (report.get("report_type") or "NEAR_MISS").upper(),
        "description": desc,
        "checklist": checklist,
        "main_hazard": main_hazard,
        "roles": roles,
        "families": families,
        "energies": energies,
        "barrier_failure": barrier_failure,
        "exposure_pathway": exposure_pathway,
        "individual_score": indiv_score,
        "individual_level": indiv_level,
        "ml_prob": ml_prob,
    }


# ==============================================================================
# 4. DATA-DRIVEN HAZARD INTERACTION DISCOVERY & COMBINED RISK SCORING
# ==============================================================================

def _evaluate_interaction_mechanisms(group_features: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """
    Evaluates whether 2+ reports in the same unit & 24h window exhibit a genuine
    multi-hazard interaction across physical energy, exposure, barrier, or egress dimensions.
    Requires hazards to span across reports (not just one report repeating itself).
    """
    union_roles: Set[str] = set()
    union_families: Set[str] = set()
    union_energies: Set[str] = set()
    barrier_fail_count = 0
    exposure_count = 0

    for f in group_features:
        union_roles.update(f["roles"])
        union_families.update(f["families"])
        union_energies.update(f["energies"])
        if f["barrier_failure"]:
            barrier_fail_count += 1
        if f["exposure_pathway"]:
            exposure_count += 1

    # Ensure reports contribute complementary (cross-report) hazards or compounding factors
    if len(group_features) < 2:
        return None

    has_fuel = bool(union_roles & {"FUEL_GAS_RELEASE", "FUEL_LIQUID_SPILL"})
    has_ignition = bool(union_roles & {"IGNITION_SOURCE", "FIRE_THERMAL", "ELECTRICAL_ENERGY", "IGNITION_CAPABLE_WORK"})
    has_high_energy = bool(union_roles & {"HIGH_ENERGY_SOURCE", "FUEL_GAS_RELEASE", "ELECTRICAL_ENERGY", "WORK_AT_HEIGHT", "MOVING_VEHICLE", "MOVING_MACHINERY", "DROPPED_OBJECT"}) or bool(union_energies & {"ELECTRICAL", "THERMAL", "HIGH_PRESSURE / PNEUMATIC / HYDRAULIC", "TOXIC / ATMOSPHERIC", "CHEMICAL"})
    has_exposure = exposure_count > 0 or bool(union_roles & {"EXPOSURE_PATHWAY", "LINE_OF_FIRE", "RESTRICTED_ENTRY"})
    has_barrier_gap = barrier_fail_count > 0 or ("BARRIER_FAILURE" in union_roles)
    has_egress = "EGRESS_OBSTRUCTION" in union_roles
    has_fire_or_gas = bool(union_roles & {"FIRE_THERMAL", "IGNITION_SOURCE", "FUEL_GAS_RELEASE", "ELECTRICAL_ENERGY"})
    has_visibility_or_surface = bool(union_roles & {"VISIBILITY_DEFICIT", "SURFACE_SLIP_TRIP", "ACCESS_DEFICIT"})
    has_equip_failure = "EQUIPMENT_FAILURE" in union_roles

    # Ensure the interacting roles are NOT all inside a single report while the other report is unrelated
    per_report_relevant = [
        bool(f["roles"] & {
            "FUEL_GAS_RELEASE", "FUEL_LIQUID_SPILL", "IGNITION_SOURCE", "FIRE_THERMAL",
            "ELECTRICAL_ENERGY", "HIGH_ENERGY_SOURCE", "EXPOSURE_PATHWAY", "LINE_OF_FIRE",
            "BARRIER_FAILURE", "EGRESS_OBSTRUCTION", "VISIBILITY_DEFICIT", "SURFACE_SLIP_TRIP",
            "EQUIPMENT_FAILURE", "POOR_VENTILATION", "ACCESS_DEFICIT", "MOVING_VEHICLE",
            "MOVING_MACHINERY", "DROPPED_OBJECT", "WORK_AT_HEIGHT"
        })
        for f in group_features
    ]
    if not all(per_report_relevant):
        return None

    # Check that at least two reports contribute distinct hazard families or complementary roles
    distinct_report_signatures = {frozenset(f["families"]) or frozenset(f["roles"]) for f in group_features}
    if len(distinct_report_signatures) < 2 and len(union_families) < 2:
        # Same single minor hazard repeated is handled by recurring weak-signal logic, not cross-hazard interaction
        return None

    mechanisms: List[Tuple[str, float]] = []

    if has_fuel and has_ignition:
        mechanisms.append(("Combustion / Ignition Convergence", 0.95 if "POOR_VENTILATION" in union_roles or has_egress else 0.88))
    if has_egress and has_fire_or_gas:
        mechanisms.append(("Egress Obstruction + Thermal/Gas Hazard", 0.92))
    if has_high_energy and has_exposure:
        mechanisms.append(("Hazardous Energy + Direct Exposure Pathway", 0.82))
    if has_high_energy and has_barrier_gap:
        mechanisms.append(("Hazardous Energy + Failed/Missing Safety Barrier", 0.78))
    if has_equip_failure and (has_fuel or has_high_energy):
        mechanisms.append(("Equipment Degradation + Active Energy Vector", 0.74))
    if has_visibility_or_surface and (has_high_energy or has_egress):
        mechanisms.append(("Environmental/Visibility Deficit + Operational Energy", 0.68))

    if not mechanisms:
        return None

    mechanisms.sort(key=lambda x: x[1], reverse=True)
    synergy_strength = mechanisms[0][1]
    if len(mechanisms) >= 2:
        synergy_strength = min(0.98, synergy_strength + 0.06 * (len(mechanisms) - 1))

    # Build concise, dynamic combined hazard name from each report's main hazard
    unique_hazards: List[str] = []
    for f in group_features:
        h = f["main_hazard"]
        if h not in unique_hazards:
            unique_hazards.append(h)
    combined_hazard_name = " + ".join(unique_hazards[:3])

    # Build feature vector for the trained Multi-Hazard Interaction ML Model
    max_indiv = max(f["individual_score"] for f in group_features)
    mean_indiv = sum(f["individual_score"] for f in group_features) / len(group_features)
    mean_ml_prob = sum(f["ml_prob"] for f in group_features) / len(group_features)

    ml_feature_vector = [[
        float(len(union_energies)),
        float(len(union_families)),
        1.0 if (has_fuel and has_ignition) else 0.0,
        1.0 if (has_high_energy and has_exposure) else 0.0,
        1.0 if (has_high_energy and has_barrier_gap) else 0.0,
        1.0 if (has_egress and has_fire_or_gas) else 0.0,
        float(barrier_fail_count),
        float(exposure_count),
        mean_ml_prob,
        max_indiv / 100.0,
        mean_indiv / 100.0,
        float(len(group_features)),
    ]]

    ml_interaction_prob = synergy_strength
    ml_predicted_class = None
    mh_model = get_multi_hazard_model()
    if mh_model is not None:
        try:
            probs = mh_model.predict_proba(ml_feature_vector)[0]
            classes = list(getattr(mh_model, "classes_", []))
            if "HIGH" in classes or "CRITICAL" in classes:
                prob_map = dict(zip(classes, probs))
                ml_interaction_prob = float(prob_map.get("HIGH", 0.0) + prob_map.get("CRITICAL", 0.0))
                ml_predicted_class = str(classes[int(max(range(len(probs)), key=lambda i: probs[i]))])
            else:
                ml_interaction_prob = float(probs[1]) if len(probs) > 1 else float(probs[0])
                ml_predicted_class = "HIGH" if ml_interaction_prob >= 0.5 else "LOW"
        except Exception as exc:
            logger.debug(f"Multi-hazard ML inference fallback: {exc}")

    # Calibrated Combined Risk Score (0 - 99, NOT simple sum, NOT fixed 100)
    energy_diversity_factor = min(1.0, 0.35 + 0.25 * len(union_energies))
    barrier_factor = min(1.0, 0.25 + 0.35 * barrier_fail_count)
    exposure_factor = 0.90 if has_exposure else 0.45
    severity_factor = min(1.0, (0.6 * max_indiv + 0.4 * mean_indiv) / 100.0)

    physics_score = (
        0.34 * synergy_strength +
        0.24 * energy_diversity_factor +
        0.18 * barrier_factor +
        0.14 * exposure_factor +
        0.10 * severity_factor
    )
    multi_report_bonus = 0.06 if (len(group_features) >= 3 and len(mechanisms) >= 2) else 0.0
    blended_likelihood = min(0.99, 0.72 * physics_score + 0.28 * ml_interaction_prob + multi_report_bonus)

    # Ensure genuine multi-hazard interactions escalate to HIGH (> 80) when evidence supports it
    base_escalated = max(max_indiv + 18, int(round(blended_likelihood * 98)))
    if synergy_strength >= 0.68:
        base_escalated = max(base_escalated, 82)
    combined_score = max(0, min(99, base_escalated))
    combined_level = classify_risk_level(combined_score)

    # Only surface combinations that genuinely escalate to HIGH (> 80)
    if combined_level != "HIGH":
        return None

    return {
        "combined_hazard_name": combined_hazard_name,
        "interaction_mechanism": mechanisms[0][0],
        "combined_risk_score": combined_score,
        "combined_risk_level": combined_level,
        "ml_interaction_probability": round(ml_interaction_prob, 4),
        "ml_predicted_class": ml_predicted_class,
        "ml_model_path": str(_MH_MODEL_PATH.name) if _MH_MODEL_PATH else None,
        "synergy_strength": round(synergy_strength, 4),
        "union_energies": sorted(union_energies),
        "union_families": sorted(union_families),
    }


def discover_multi_hazard_combinations(
    reports: List[Dict[str, Any]],
    window_hours: int = 24,
    require_different_users: bool = True,
) -> List[Dict[str, Any]]:
    """
    Dynamically discovers multi-hazard combinations across safety reports:
    - Evaluates each report independently (preserving individual scores)
    - Groups by normalized operating unit
    - Checks 24-hour time window and different reporting users
    - Evaluates 2-report and 3+-report combinations without duplicates
    """
    if not reports or len(reports) < 2:
        return []

    features = [extract_multi_hazard_features(r) for r in reports]

    # Group by normalized unit
    unit_groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for f in features:
        if f["unit_norm"] != "unknown-unit":
            unit_groups[f["unit_norm"]].append(f)

    discovered: List[Dict[str, Any]] = []
    seen_report_sets: Set[frozenset] = set()
    signal_idx = 1

    def _valid_group_constraints(group: List[Dict[str, Any]]) -> bool:
        # 1. Different reporting users
        if require_different_users:
            users = [g["user_id"] for g in group]
            # Must have at least 2 distinct non-None users (and no two reports from the exact same user unless >=2 distinct users exist? Strict: all reports in pair must be from distinct users, or at least distinct user per report)
            if any(u is None for u in users):
                return False
            if len(set(users)) < len(users):
                return False
        else:
            users = [g["user_id"] for g in group if g["user_id"] is not None]
            if len(users) == len(group) and len(set(users)) < 2:
                return False

        # 2. Within 24-hour window
        timestamps = [g["timestamp"] for g in group]
        if any(t is None for t in timestamps):
            return False
        span_seconds = (max(timestamps) - min(timestamps)).total_seconds()
        if span_seconds > window_hours * 3600:
            return False

        return True

    for unit_key, unit_items in unit_groups.items():
        if len(unit_items) < 2:
            continue

        # Check 3-report combinations first (up to 4 reports) so larger clusters subsume redundant pairs
        max_k = min(4, len(unit_items))
        for k in range(max_k, 1, -1):
            for combo in combinations(unit_items, k):
                combo_list = list(combo)
                ref_set = frozenset(c["report_id"] for c in combo_list)
                if len(ref_set) < 2:
                    continue

                # Duplicate & subset prevention
                if any(ref_set.issubset(existing) for existing in seen_report_sets):
                    continue

                if not _valid_group_constraints(combo_list):
                    continue

                eval_res = _evaluate_interaction_mechanisms(combo_list)
                if not eval_res:
                    continue

                seen_report_sets.add(ref_set)
                discovered.append({
                    "id": signal_idx,
                    "signal_id": f"MH-{signal_idx:02d}",
                    "combined_hazard_name": eval_res["combined_hazard_name"],
                    "unit": combo_list[0]["unit_raw"],
                    "normalized_unit": unit_key,
                    "combined_risk_score": eval_res["combined_risk_score"],
                    "combined_risk_level": eval_res["combined_risk_level"],
                    "interaction_mechanism": eval_res["interaction_mechanism"],
                    "ml_interaction_probability": eval_res["ml_interaction_probability"],
                    "related_reports": [
                        {
                            "report_id": c["report_id"],
                            "main_hazard": c["main_hazard"],
                            "individual_risk_score": c["individual_score"],
                            "individual_risk_level": c["individual_level"],
                            "user_id": c["user_id"],
                            "unit": c["unit_raw"],
                        }
                        for c in combo_list
                    ],
                })
                signal_idx += 1

    # Sort highest risk first
    discovered.sort(key=lambda x: x["combined_risk_score"], reverse=True)
    return discovered


def evaluate_intra_report_multi_hazard(
    text: str,
    all_hazards: Optional[List[str]] = None,
    energy_source: Optional[str] = None,
    all_energy_sources: Optional[List[str]] = None,
    exposure: Optional[str] = None,
    barrier_status: Optional[str] = None,
    base_score: int = 35,
    ml_probability: float = 0.5,
) -> Dict[str, Any]:
    """
    Evaluates intra-report multi-hazard interactions (e.g., when a single report
    selects multiple checklist factors such as 'Fire or Explosion Risk' + 'Gas or Chemical Leak',
    or describes interacting hazards in free text).

    Uses evidence-based physical interaction rules + the trained multi_hazard_v2
    ML model (`models/multi_hazard_v2/multi_hazard_v2_model.joblib`).
    ML predictions cannot suppress mandatory evidence-based safety escalations.
    """
    roles, families, energies, barrier_failure, exposure_pathway = _roles_from_text(text or "")
    for hz in (all_hazards or []):
        hz_roles, hz_fam, hz_en, hz_bf, hz_ep = _roles_from_text(hz)
        roles.update(hz_roles)
        families.update(hz_fam)
        energies.update(hz_en)
        barrier_failure = barrier_failure or hz_bf
        exposure_pathway = exposure_pathway or hz_ep

    for es in (all_energy_sources or []):
        if es and es not in ("UNKNOWN", "MULTIPLE"):
            energies.add(es)
    if energy_source and energy_source not in ("UNKNOWN", "MULTIPLE"):
        energies.add(energy_source)

    b_norm = (barrier_status or "").upper()
    if any(k in b_norm for k in ("FAILED", "MISSING", "BYPASSED", "COMPROMISED")):
        barrier_failure = True

    exp_low = (exposure or "").lower()
    if any(k in exp_low for k in ("line-of-fire", "line of fire", "confined", "live", "drop zone", "fall edge")):
        exposure_pathway = True
    if "line-of-fire" in exp_low or "line of fire" in exp_low:
        roles.add("LINE_OF_FIRE")
    if "confined" in exp_low:
        roles.add("POOR_VENTILATION")

    has_gas_leak = "FUEL_GAS_RELEASE" in roles
    has_chemical_spill = "FUEL_LIQUID_SPILL" in roles or "CHEMICAL_TOXIC" in roles
    has_ignition = bool(roles & {"IGNITION_SOURCE", "FIRE_THERMAL", "ELECTRICAL_ENERGY", "IGNITION_CAPABLE_WORK"})
    has_confined = "POOR_VENTILATION" in roles or "confined space" in (text or "").lower()
    has_line_of_fire = "LINE_OF_FIRE" in roles
    has_loto = "LOTO_PTW_DEFICIT" in roles or "loto" in (text or "").lower() or "lockout" in (text or "").lower()
    has_electrical = "ELECTRICAL_ENERGY" in roles
    has_suspended = "DROPPED_OBJECT" in roles
    has_height = "WORK_AT_HEIGHT" in roles
    has_egress = "EGRESS_OBSTRUCTION" in roles

    # Only escalate when at least 2 distinct hazard families or explicit interacting roles co-occur
    if len(families) < 2 and not (has_gas_leak and has_ignition) and not (has_gas_leak and has_line_of_fire):
        return {"interaction_detected": False, "escalated_score": base_score}

    interaction_name: Optional[str] = None
    floor_score = 0

    # 1. Combustible gas leak + credible ignition/fire exposure -> HIGH (> 80)
    if has_gas_leak and has_ignition:
        if has_confined or has_egress or any(k in b_norm for k in ("FAILED", "BYPASSED")):
            interaction_name = "Combustible Gas Release + Ignition Source + Confined/Barrier Deficit"
            floor_score = 88
        else:
            interaction_name = "Combustible Gas Release + Fire / Ignition Exposure"
            floor_score = 82
    # 2. Gas leak + confined space exposure -> HIGH (> 80)
    elif has_gas_leak and has_confined:
        interaction_name = "Gas Leak + Confined Space Atmospheric Exposure"
        floor_score = 84
    # 3. Gas leak + line-of-fire -> HIGH (> 80)
    elif has_gas_leak and has_line_of_fire:
        interaction_name = "Gas Leak + Line-of-Fire Exposure"
        floor_score = 84
    # 4. Gas leak + failed/missing safety barrier -> HIGH (> 80)
    elif has_gas_leak and barrier_failure:
        interaction_name = "Gas Leak + Safety Barrier Failure"
        floor_score = 82
    # 5. Chemical release + incompatible ignition exposure (only when fire/thermal/electrical ignition is present)
    elif has_chemical_spill and has_ignition and ("FLAMMABLE" in " ".join(energies).upper() or "THERMAL" in energies or "FIRE_THERMAL" in roles):
        interaction_name = "Flammable Chemical Release + Ignition Exposure"
        floor_score = 82
    # 6. Electrical hazard + LOTO / isolation failure -> HIGH (> 80)
    elif has_electrical and has_loto:
        interaction_name = "Electrical Hazard + LOTO / Isolation Failure"
        floor_score = 84
    # 7. Suspended load + worker in drop zone / line-of-fire -> HIGH (> 80)
    elif has_suspended and (has_line_of_fire or exposure_pathway):
        interaction_name = "Suspended Load + Drop Zone / Line-of-Fire Exposure"
        floor_score = 84
    # 8. Working at height + missing fall protection -> HIGH (> 80)
    elif has_height and barrier_failure:
        interaction_name = "Working at Height + Missing Fall Protection"
        floor_score = 84
    # 9. Blocked emergency exit + fire/gas -> HIGH (> 80)
    elif has_egress and (has_ignition or has_gas_leak):
        interaction_name = "Blocked Emergency Exit + Fire/Gas Hazard"
        floor_score = 88

    if not interaction_name:
        return {"interaction_detected": False, "escalated_score": base_score}

    # Query trained multi_hazard_v2_model.joblib
    ml_feature_vector = [[
        float(len(energies)),
        float(len(families)),
        1.0 if ((has_gas_leak or has_chemical_spill) and has_ignition) else 0.0,
        1.0 if ((has_gas_leak or has_electrical or has_suspended or has_height) and exposure_pathway) else 0.0,
        1.0 if ((has_gas_leak or has_electrical or has_suspended or has_height) and barrier_failure) else 0.0,
        1.0 if (has_egress and (has_ignition or has_gas_leak)) else 0.0,
        1.0 if barrier_failure else 0.0,
        1.0 if exposure_pathway else 0.0,
        float(ml_probability),
        float(base_score) / 100.0,
        float(base_score) / 100.0,
        float(max(2, len(families))),
    ]]

    ml_interaction_prob = 0.0
    ml_predicted_class = None
    mh_model = get_multi_hazard_model()
    if mh_model is not None:
        try:
            probs = mh_model.predict_proba(ml_feature_vector)[0]
            classes = list(getattr(mh_model, "classes_", []))
            if "HIGH" in classes or "CRITICAL" in classes:
                prob_map = dict(zip(classes, probs))
                ml_interaction_prob = float(prob_map.get("HIGH", 0.0) + prob_map.get("CRITICAL", 0.0))
                ml_predicted_class = str(classes[int(max(range(len(probs)), key=lambda i: probs[i]))])
            else:
                ml_interaction_prob = float(probs[1]) if len(probs) > 1 else float(probs[0])
                ml_predicted_class = "HIGH" if ml_interaction_prob >= 0.5 else "LOW"
        except Exception as exc:
            logger.debug(f"Intra-report multi-hazard ML fallback: {exc}")

    # Evidence-based floor is mandatory: ML cannot suppress it, only reinforce up to +6 pts
    ml_boost = int(round(6 * ml_interaction_prob)) if ml_interaction_prob >= 0.6 else 0
    escalated_score = min(98, max(base_score, floor_score + ml_boost))
    escalated_tier = get_risk_tier(escalated_score)

    return {
        "interaction_detected": True,
        "interaction_name": interaction_name,
        "escalated_score": escalated_score,
        "escalated_tier": escalated_tier,
        "ml_interaction_probability": round(ml_interaction_prob, 4),
        "ml_predicted_class": ml_predicted_class,
        "ml_model_path": str(_MH_MODEL_PATH.name) if _MH_MODEL_PATH else None,
        "detected_families": sorted(families),
        "detected_energies": sorted(energies),
        "explanation": f"Multi-hazard interaction detected ({interaction_name}); risk escalated from {base_score} to {escalated_score}/100 ({escalated_tier}).",
    }

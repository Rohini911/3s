"""
Centralized Hybrid AI + Rule-Based Risk Assessment Service
==========================================================
Architecture:
1. Step 1 (AI/NLP Hazard Extraction): Extracts structured facts from the report
   without inventing missing details (hazard category, severity/likelihood indicators,
   worker exposure, equipment condition, control failures, escalation, evidence,
   and explicit unknown/missing fields).
2. Step 2 (Separate Emergency-Priority Mechanism): Flags actual fires, explosions,
   uncontrolled chemical/flammable releases, and immediate life-safety threats
   immediately without waiting for a numerical score.
3. Step 3 (Deterministic Matrix + Rule-Based Scoring): Computes the 0-100 risk
   score strictly from a configurable 5x5 Severity x Likelihood matrix plus
   validated deterministic adjustments for exposure, failed controls, escalation,
   and hazard interactions. No LLM or black-box regressor picks the final number.
"""

import json
import math
import os
import re
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
from ..ai_services.hazard_detection import detect_all_hazards, detect_hazard
from ..ai_services.energy_exposure_analysis import analyze_energy_and_exposure
from ..ai_services.barrier_analysis import analyze_barriers
from ..ai_services.risk_scoring import _strip_negated_hazards, get_risk_priority

# Configurable Risk Priority Bands
RISK_BANDS: List[Tuple[int, int, str]] = [
    (85, 100, "Critical"),
    (60, 84, "High"),
    (30, 59, "Medium"),
    (0, 29, "Low"),
]

# Configurable 5x5 Severity (rows 1..5) x Likelihood (cols 1..5) Base Matrix (0-75)
# Deterministic adjustments for exposure, failed controls, escalation, and synergy
# bring the total score up to 100.
SEVERITY_LIKELIHOOD_MATRIX: Dict[Tuple[int, int], int] = {
    (1, 1): 8,  (1, 2): 12, (1, 3): 18, (1, 4): 24, (1, 5): 30,
    (2, 1): 14, (2, 2): 20, (2, 3): 28, (2, 4): 36, (2, 5): 44,
    (3, 1): 22, (3, 2): 32, (3, 3): 44, (3, 4): 54, (3, 5): 62,
    (4, 1): 34, (4, 2): 46, (4, 3): 58, (4, 4): 66, (4, 5): 72,
    (5, 1): 45, (5, 2): 58, (5, 3): 68, (5, 4): 74, (5, 5): 75,
}


_REAL_WORLD_NLP_CACHE: Optional[Dict[str, Any]] = None


def predict_real_world_hazard_category(text: str) -> Dict[str, Any]:
    """
    Loads the trained real-world TF-IDF + Logistic Regression hazard classifier
    (trained on OSHA Severe Injury Enriched + CSB + FireLifeSafety records)
    to provide an assistive hazard category & probability signal.
    Never sets the numerical risk score directly.
    """
    global _REAL_WORLD_NLP_CACHE
    if _REAL_WORLD_NLP_CACHE is None:
        models_dir = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", "..", "..", "training_data", "models")
        )
        multi_path = os.path.join(models_dir, "multi_source_hazard_classifier.json")
        legacy_path = os.path.join(models_dir, "real_world_hazard_lr.json")
        model_path = multi_path if os.path.exists(multi_path) else legacy_path
        if os.path.exists(model_path):
            try:
                with open(model_path, "r", encoding="utf-8") as f:
                    _REAL_WORLD_NLP_CACHE = json.load(f)
            except Exception:
                _REAL_WORLD_NLP_CACHE = {}
        else:
            _REAL_WORLD_NLP_CACHE = {}

    model = _REAL_WORLD_NLP_CACHE
    if not model or "vocab" not in model:
        return {"predicted_category": None, "confidence": 0.0}

    try:
        vocab: Dict[str, int] = model["vocab"]
        idf: List[float] = model["idf"]
        classes: List[str] = model["classes"]
        coef = np.array(model["coef"], dtype=np.float64)
        intercept = np.array(model["intercept"], dtype=np.float64)

        tokens = re.findall(r"(?u)\b\w\w+\b", (text or "").lower())
        bigrams = [f"{tokens[i]} {tokens[i+1]}" for i in range(len(tokens) - 1)]
        tf = Counter(tokens + bigrams)

        vec = np.zeros(len(idf), dtype=np.float64)
        for tok, cnt in tf.items():
            idx = vocab.get(tok)
            if idx is not None:
                vec[idx] = (1.0 + math.log(cnt)) * idf[idx]
        norm = np.linalg.norm(vec)
        if norm > 0:
            vec /= norm

        logits = coef @ vec + intercept
        logits -= np.max(logits)
        probs = np.exp(logits)
        probs /= np.sum(probs)
        best_idx = int(np.argmax(probs))
        return {
            "predicted_category": classes[best_idx],
            "confidence": round(float(probs[best_idx]), 4),
        }
    except Exception:
        return {"predicted_category": None, "confidence": 0.0}


def detect_emergency_priority(text: str, extraction: Dict[str, Any]) -> Dict[str, Any]:
    """
    Separate emergency-priority mechanism that evaluates immediate threats
    independently of the numerical risk score.
    """
    t_raw = (text or "").lower()
    t = _strip_negated_hazards(t_raw)

    is_controlled_fire = (
        bool(re.search(r"\b(small|minor|trash bin)\b", t_raw))
        and bool(re.search(r"\b(immediately extinguished|extinguished)\b", t_raw))
    ) or (
        bool(re.search(r"\b(immediately extinguished|fire watch extinguished)\b", t_raw))
        and bool(re.search(r"\b(verified zero gas|zero gas|zero worker exposure|no exposure)\b", t_raw))
    )

    is_explosion_fire = bool(re.search(r"\bexplosion\b", t)) and bool(re.search(r"\b(fire|flames|structural damage)\b", t))
    is_uncontrolled_fire = (
        not is_controlled_fire
        and (
            is_explosion_fire
            or bool(re.search(r"\b(heavy fire|major fire|fire erupted|has erupted|fire outbreak|uncontrolled flames|spreading rapidly|flames erupting)\b", t))
            or (bool(re.search(r"\bfire\b", t)) and bool(re.search(r"\b(lift|elevator|occupied|trapped|sprinklers?\s+offline|suppression.*not\s+(?:yet\s+)?activated|warehouse)\b", t)))
        )
    )
    is_uncontrolled_gas_fire_risk = (
        bool(re.search(r"\b(hydrocarbon|lpg|propane|butane|lng|cng|flammable gas|gas smell|gas odor|gas leak|vapour accumulation|vapor accumulation|fuel vapour)\b", t))
        and (
            bool(re.search(r"\b(welding|hot work|sparks|fire and explosion|explosion hazard)\b", t))
            or bool(re.search(r"\b(continuous.*leak|activated an alarm|gas.*alarm)\b", t))
            or len(extraction.get("safety_control_failures", [])) >= 2
        )
    )
    is_active_high_pressure_steam_escalation = (
        bool(re.search(r"\b(steam escaping|high[- ]pressure.*steam|steam.*high[- ]pressure)\b", t))
        and bool(re.search(r"\b(damaged insulation|insulation was damaged|abnormal fluctuations|increased|remained operational)\b", t))
    )
    is_uncontrolled_chemical_release = (
        bool(re.search(r"\b(chemical|acid|caustic|toxic|corrosive)\b", t))
        and bool(re.search(r"\b(vapour|vapor|mist|fumes|leak|leakage)\b", t))
        and bool(re.search(r"\b(without.*isolation|no isolation|temporarily covered|without.*ppe|no scba)\b", t))
    )

    reasons: List[str] = []
    if is_explosion_fire:
        reasons.append("Actual explosion followed by active fire.")
    elif is_uncontrolled_fire:
        reasons.append("Actual uncontrolled fire incident requiring immediate emergency response.")
    if is_uncontrolled_gas_fire_risk:
        reasons.append("Credible flammable gas/vapour fire & explosion precursor with ignition or safeguard failures.")
    if is_active_high_pressure_steam_escalation:
        reasons.append("Escalating high-pressure steam release while equipment remains operational.")
    if is_uncontrolled_chemical_release:
        reasons.append("Uncontrolled hazardous chemical/vapour release without positive isolation.")

    is_emergency = len(reasons) > 0
    actions = [
        "Activate site emergency response procedures immediately.",
        "Evacuate occupied and adjacent hazard zones (prohibit lift/elevator use during fire).",
        "Escalate to emergency fire/rescue and on-duty safety officer per site protocol.",
    ] if is_emergency else []

    return {
        "emergency_priority": is_emergency,
        "emergency_review_required": is_emergency,
        "emergency_classification": "IMMEDIATE_EMERGENCY_RESPONSE" if is_emergency else "STANDARD_SAFETY_WORKFLOW",
        "critical_hazard_notification": is_emergency,
        "emergency_reasons": reasons,
        "emergency_escalation_actions": actions,
    }


def extract_structured_hazard_profile(
    text: str,
    report_type: str = "NEAR_MISS",
    hazard: Optional[str] = None,
    energy_source: Optional[str] = None,
    exposure: Optional[str] = None,
    barrier_status: Optional[str] = None,
    all_hazards: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Step 1: Structured AI/NLP Hazard Extraction.
    Extracts factual evidence from the report without fabricating missing facts.
    """
    t_raw = (text or "").lower()
    t = _strip_negated_hazards(t_raw)

    detected_hazards = list(dict.fromkeys(
        (all_hazards if all_hazards is not None else detect_all_hazards(text))
        + ([hazard] if hazard else [])
    ))
    primary_hazard = hazard or (detected_hazards[0] if detected_hazards else detect_hazard(text))
    energy_info = analyze_energy_and_exposure(text) if (energy_source is None or exposure is None) else {
        "energy_source": energy_source,
        "exposure": exposure,
        "all_energy_sources": [energy_source] if energy_source and energy_source != "UNKNOWN" else [],
    }
    barrier_info = analyze_barriers(text) if barrier_status is None else {"status": barrier_status, "description": barrier_status}
    b_status = barrier_info.get("status", "BARRIER_INSUFFICIENT_INFO")

    # Classify minor non-electrical / controlled drip / contained fire contexts
    is_minor_cover_or_hinge = (
        bool(re.search(r"\b(cable cover|protective cover|office corridor|slightly loose|door hinge|storage room cabinet)\b", t_raw))
        and bool(re.search(r"\bno\s+(?:exposed\s+wiring|electrical\s+malfunction|fire\s+or\s+electrical|malfunction)\b", t_raw))
    )
    is_minor_controlled_drip = (
        bool(re.search(r"\b(small\s+(?:oil|caustic|water)?\s*drip|minor\s+(?:fitting\s+)?weep)\b", t_raw))
        and bool(re.search(r"\b(intact\s+drip\s+tray|absorbent\s+pad|work\s+order\s+logged)\b", t_raw))
    )
    is_fire_contained = (
        bool(re.search(r"\b(immediately extinguished|fire watch extinguished)\b", t_raw))
        and bool(re.search(r"\b(verified zero gas|zero gas)\b", t_raw))
    )
    is_small_controlled_fire = (
        not is_fire_contained
        and bool(re.search(r"\b(small|minor|trash bin)\b", t_raw))
        and bool(re.search(r"\bfire\b", t))
        and bool(re.search(r"\b(immediately extinguished|extinguished)\b", t_raw))
    )
    is_explosion_fire = bool(re.search(r"\bexplosion\b", t)) and bool(re.search(r"\b(fire|flames|structural damage)\b", t))
    is_actual_uncontrolled_fire = (
        not is_fire_contained
        and not is_small_controlled_fire
        and (
            is_explosion_fire
            or bool(re.search(r"\b(heavy fire|major fire|fire erupted|has erupted|fire outbreak|uncontrolled flames|spreading rapidly|flames erupting)\b", t))
            or (bool(re.search(r"\bfire\b", t)) and bool(re.search(r"\b(lift|elevator|occupied|trapped|sprinklers?\s+offline|suppression.*not\s+(?:yet\s+)?activated|warehouse)\b", t)))
        )
    )
    is_smoke_uncertain = not is_actual_uncontrolled_fire and not is_small_controlled_fire and bool(re.search(r"\bsmoke\b", t))

    has_gas = bool(re.search(r"\b(hydrocarbon|hydrogen|lpg|propane|butane|lng|cng|natural gas|gas smell|gas odor|gas leak|gas leakage|gas or chemical leak|flammable gas|methane|h2s|vapour|vapor|fuel vapour|fuel vapor)\b", t))
    has_continuous_gas_alarm = has_gas and bool(re.search(r"\b(continuous|activated an alarm|gas.*alarm|across the surrounding area)\b", t))
    has_chemical = bool(re.search(r"\b(chemical|acid|caustic|corrosive|toxic|solvent|outlet valve)\b", t))
    has_ignition = (not is_fire_contained) and bool(re.search(r"\b(welding|hot work|sparks|ignition|fire|flame|flames|burning smell|burning odor|arc flash|explosion)\b", re.sub(r"\bline[- ]of[- ]fire\b", "", t)))
    has_overheat = bool(re.search(r"\b(overheating|overheat|burning smell|burning odor|unusual vibration|grinding|motor assembly)\b", t))
    has_electrical = (not is_minor_cover_or_hinge) and bool(re.search(r"\b(11kv|415v|high voltage|switchgear|live wire|exposed wiring|energized|arc flash|loto|lockout)\b", t))
    has_pressure = (not is_minor_controlled_drip) and bool(re.search(r"\b(high[- ]pressure|pressurized|steam|steam escaping|hydraulic|pneumatic|mawp|blowout)\b", t))
    has_height_load = bool(re.search(r"\b(work at height|working at height|missing grating|open void|suspended load|dropped object|crane|rigging|fall from height)\b", t))
    has_line_of_fire = bool(re.search(r"\b(line[- ]of[- ]fire|drop\s*zone|under\s+(?:suspended\s+)?load|fall\s+path|struck[- ]by|pinch\s+point)\b", t))
    has_confined = bool(re.search(r"\b(confined\s+space|tank\s+entry|vessel\s+entry|manhole|enclosed\s+space)\b", t))
    has_blocked_exit = bool(re.search(r"\b(blocked\s+(?:emergency\s+)?exit|obstructed\s+exit|fire\s+door\s+blocked|egress\s+blocked)\b", t))
    active_hazard_dimensions = sum([
        has_gas,
        has_chemical and not has_gas,
        has_ignition,
        has_overheat and not has_ignition,
        has_electrical,
        has_pressure,
        has_height_load,
        has_line_of_fire,
        has_confined,
        has_blocked_exit,
    ])

    # Evidence extraction (only factual indicators present in text)
    evidence: List[str] = []
    if is_actual_uncontrolled_fire:
        evidence.append("Active uncontrolled fire or explosion reported")
    elif is_small_controlled_fire:
        evidence.append("Small fire occurred and was extinguished")
    elif is_smoke_uncertain:
        evidence.append("Smoke observed with unconfirmed source/severity")
    if has_gas:
        evidence.append("Flammable gas or hydrocarbon vapour release detected")
    if has_continuous_gas_alarm:
        evidence.append("Continuous gas release / area-wide gas odor or gas detector alarm activated")
    if has_chemical:
        evidence.append("Hazardous chemical/corrosive containment issue")
    if has_ignition and not is_actual_uncontrolled_fire:
        evidence.append("Active ignition or thermal energy source present")
    if has_overheat:
        evidence.append("Equipment overheating / burning odor / abnormal vibration")
    if has_pressure:
        evidence.append("High-pressure or steam system energy involved")
    if has_electrical:
        evidence.append("Live electrical or LOTO isolation hazard")
    if has_height_load:
        evidence.append("Work at height or suspended/dropped load hazard")

    # Control failures (factual)
    control_failures: List[str] = []
    if re.search(r"\b(ventilation.*not functioning|ventilation.*offline|exhaust.*failed)\b", t):
        control_failures.append("Ventilation / vapour extraction system failed or offline")
    if re.search(r"\b(detector.*fluctuating|detector.*erratic|detector.*failed|detector.*malfunctioning)\b", t):
        control_failures.append("Gas / hazard detector malfunctioning or erratic")
    if re.search(r"\b(sprinklers?\s+offline|suppression.*not\s+(?:yet\s+)?activated|suppression.*failed)\b", t):
        control_failures.append("Fire suppression system offline or not activated")
    if re.search(r"\b(not responding(?:\s+properly)?|unresponsive|isolation valve.*not responding)\b", t):
        control_failures.append("Isolation valve not responding properly / failed to isolate release")
    if re.search(r"\b(without.*isolation|no isolation|not locked out|without.*loto|loto not followed)\b", t):
        control_failures.append("Positive energy / process isolation (LOTO) missing")
    if re.search(r"\b(temporarily covered|temporary cover|without proper maintenance)\b", t):
        control_failures.append("Temporary cover applied instead of engineered repair")
    if re.search(r"\b(not been inspected|not inspected|overdue inspection|unverified)\b", t):
        control_failures.append("Emergency shutdown / safety device uninspected")
    if re.search(r"\b(damaged insulation|insulation was damaged)\b", t):
        control_failures.append("Protective thermal insulation damaged")
    if re.search(r"\b(leaking flange seal|damaged valve seal)\b", t):
        control_failures.append("Pipeline flange/valve containment seal failure")
    if not is_minor_cover_or_hinge and not is_minor_controlled_drip and not is_fire_contained and not is_small_controlled_fire:
        if not control_failures and b_status in ["BARRIER_FAILED", "BARRIER_MISSING", "BARRIER_BYPASSED", "BARRIER_COMPROMISED"]:
            control_failures.append(f"Safety barrier deficiency ({b_status.replace('BARRIER_', '').lower()})")

    # Escalation indicators
    escalation_indicators: List[str] = []
    if re.search(r"\b(continuous|increasing|increased|getting worse|spreading rapidly|accumulating|accumulation|across the surrounding area)\b", t):
        escalation_indicators.append("Continuous or spreading hazard accumulation")
    if re.search(r"\b(activated an alarm|gas.*alarm)\b", t):
        escalation_indicators.append("Gas detection alarm actively triggered")
    if re.search(r"\b(production continued|remained operational|kept unit running|continued operating)\b", t):
        escalation_indicators.append("Equipment/production continued operating despite warning signs")
    if re.search(r"\b(abnormal fluctuations|fluctuating|erratic)\b", t):
        escalation_indicators.append("Abnormal pressure or instrumentation fluctuations")

    # Equipment condition
    if re.search(r"\b(structural damage|damaged|corroded|corrosion|overheating|vibration|leaking|escaping|malfunctioning)\b", t):
        equipment_condition = "Degraded / abnormal operating condition"
    elif is_minor_cover_or_hinge or is_minor_controlled_drip:
        equipment_condition = "Minor wear; core equipment intact"
    else:
        equipment_condition = "Not specified"

    # Worker exposure (do not invent headcount if not stated)
    if re.search(r"\b(zero worker exposure|zero exposure|no exposure|caught pre-use)\b", t_raw):
        exposed_workers = "Zero / none reported"
        exposure_level = "NONE"
    elif has_line_of_fire or re.search(r"\b(trapped|workers|crew|operators|technicians|maintenance|riggers|people|occupied|lift|elevator)\b", t):
        exposed_workers = (
            "Worker positioned in direct line-of-fire / danger zone"
            if has_line_of_fire
            else "Personnel/occupants present in or near hazard zone (exact headcount not specified)"
        )
        exposure_level = "HIGH"
    else:
        exposed_workers = "Unknown (not specified in report)"
        exposure_level = "UNKNOWN"

    # Missing / unknown information
    missing_or_unknown: List[str] = []
    if exposure_level == "UNKNOWN":
        missing_or_unknown.append("Number and proximity of exposed workers not specified.")
    if has_gas and not has_ignition and not re.search(r"\bno\s+(?:hot\s+work|ignition)\b", t_raw):
        missing_or_unknown.append("Ignition-source presence not specified (not assumed present).")
    if has_gas and not re.search(r"\b(\d+\s*%?\s*lel|\d+\s*ppm)\b", t_raw):
        missing_or_unknown.append("Exact gas concentration (% LEL / ppm) not provided.")
    if has_gas and not re.search(r"\b(ventilation|exhaust|blower)\b", t_raw):
        missing_or_unknown.append("Ventilation condition not specified.")
    if not re.search(r"\b(sprinkler|suppression|extinguisher|gas detector|gas detection|ventilation|loto|isolation|drip tray|guard|harness|shutdown)\b", t_raw):
        missing_or_unknown.append("Status of protective or emergency suppression controls not specified.")
    if not re.search(r"\b(injury|injured|zero injury|burn|hospitalized)\b", t_raw):
        missing_or_unknown.append("Injury outcome not stated; assessed strictly on potential consequence severity.")

    # Deterministic Severity (1..5) and Likelihood (1..5)
    if is_minor_cover_or_hinge:
        severity_level, likelihood_level = 1, 2
    elif is_minor_controlled_drip:
        severity_level, likelihood_level = 2, 2
    elif is_fire_contained:
        severity_level, likelihood_level = 3, 2
    elif is_small_controlled_fire:
        severity_level, likelihood_level = 4, 3
    elif is_smoke_uncertain:
        severity_level, likelihood_level = 3, 3
    elif is_actual_uncontrolled_fire:
        severity_level, likelihood_level = 5, 5
    else:
        # Severity 1..5 from hazard nature & multi-hazard interactions
        if (has_gas and (has_ignition or has_line_of_fire or has_confined)) or (has_ignition and has_blocked_exit) or has_continuous_gas_alarm or ("explosion" in t) or (has_pressure and "steam" in t):
            severity_level = 5
        elif active_hazard_dimensions >= 2 or has_gas or has_pressure or has_electrical or has_height_load or (has_chemical and ("vapour" in t or "vapor" in t or "corrosion" in t)):
            severity_level = 4
        elif has_overheat and ("burning" in t or "vibration" in t):
            severity_level = 4
        elif has_chemical or has_overheat:
            severity_level = 3
        else:
            severity_level = 2

        # Likelihood 1..5 from control failures, escalation, and active release
        if b_status == "BARRIER_PRESENT":
            likelihood_level = 2
        elif len(control_failures) >= 2 or (len(control_failures) >= 1 and len(escalation_indicators) >= 1) or (has_gas and has_line_of_fire):
            likelihood_level = 5
        elif len(control_failures) == 1 or len(escalation_indicators) >= 1 or has_gas or has_overheat or active_hazard_dimensions >= 2:
            likelihood_level = 4
        else:
            likelihood_level = 3

    sif_potential = "YES" if (severity_level >= 4 or is_actual_uncontrolled_fire or is_small_controlled_fire) and not (is_minor_cover_or_hinge or is_minor_controlled_drip) else "NO"

    return {
        "hazard_category": primary_hazard or "General Operational Observation",
        "all_detected_hazards": detected_hazards,
        "energy_source": energy_info.get("energy_source", "UNKNOWN"),
        "energy_vectors": energy_info.get("all_energy_sources", []),
        "barrier_status": b_status,
        "severity_level": severity_level,
        "likelihood_level": likelihood_level,
        "exposed_workers": exposed_workers,
        "exposure_level": exposure_level,
        "equipment_condition": equipment_condition,
        "safety_control_failures": control_failures,
        "escalation_indicators": escalation_indicators,
        "sif_potential": sif_potential,
        "evidence": evidence,
        "missing_or_unknown": missing_or_unknown,
        "flags": {
            "is_minor_cover_or_hinge": is_minor_cover_or_hinge,
            "is_minor_controlled_drip": is_minor_controlled_drip,
            "is_fire_contained": is_fire_contained,
            "is_small_controlled_fire": is_small_controlled_fire,
            "is_explosion_fire": is_explosion_fire,
            "is_actual_uncontrolled_fire": is_actual_uncontrolled_fire,
            "is_smoke_uncertain": is_smoke_uncertain,
            "has_gas": has_gas,
            "has_continuous_gas_alarm": has_continuous_gas_alarm,
            "has_chemical": has_chemical,
            "has_ignition": has_ignition,
            "has_overheat": has_overheat,
            "has_pressure": has_pressure,
            "has_electrical": has_electrical,
            "has_height_load": has_height_load,
            "has_line_of_fire": has_line_of_fire,
            "has_confined": has_confined,
            "has_blocked_exit": has_blocked_exit,
            "active_hazard_dimensions": active_hazard_dimensions,
        },
    }


def compute_deterministic_score(extraction: Dict[str, Any], emergency: Dict[str, Any], text: str) -> Dict[str, Any]:
    """
    Step 2: Deterministic Matrix + Rule-Based Risk Scoring (0-100).
    """
    t = _strip_negated_hazards(text)
    sev = extraction["severity_level"]
    lik = extraction["likelihood_level"]
    flags = extraction["flags"]

    base_matrix_score = SEVERITY_LIKELIHOOD_MATRIX.get((sev, lik), 32)

    # Deterministic adjustments (capped at 25 total)
    exposure_adj = 0
    if extraction["exposure_level"] == "HIGH" and not flags["is_minor_cover_or_hinge"] and not flags["is_minor_controlled_drip"]:
        exposure_adj = 6 if (flags.get("has_line_of_fire") or re.search(r"\b(lift|elevator|occupied|trapped|welding|workers)\b", t)) else 4

    control_adj = min(10, len(extraction["safety_control_failures"]) * 4)
    escalation_adj = min(8, len(extraction["escalation_indicators"]) * 4)

    synergy_adj = 0
    synergy_reasons: List[str] = []
    if flags["is_explosion_fire"]:
        synergy_adj = 16
        control_adj = max(control_adj, 8)
        synergy_reasons.append("Explosion followed by active fire with structural damage")
    elif flags["is_actual_uncontrolled_fire"]:
        if re.search(r"\b(spreading rapidly|trapped|sprinklers?\s+offline)\b", t):
            synergy_adj = 12
            synergy_reasons.append("Spreading fire with exposed occupants and unavailable suppression")
        else:
            synergy_adj = 8
            synergy_reasons.append("Active uncontrolled fire near occupied/egress zone")
    elif flags["is_small_controlled_fire"]:
        synergy_adj = 4
        synergy_reasons.append("Actual fire occurred, mitigated by immediate extinguishment")
    elif flags["has_gas"] and flags["has_line_of_fire"]:
        synergy_adj = 20 if flags["has_ignition"] else 18
        synergy_reasons.append("Flammable/hydrogen gas release combined with direct line-of-fire exposure (high fatality potential)")
    elif flags["has_gas"] and flags["has_ignition"]:
        synergy_adj = 10
        synergy_reasons.append("Flammable gas/vapour release combined with active ignition source")
    elif flags.get("has_confined") and flags["has_gas"]:
        synergy_adj = 16
        synergy_reasons.append("Flammable/toxic gas release inside confined space")
    elif flags.get("has_blocked_exit") and (flags["has_ignition"] or flags["has_gas"]):
        synergy_adj = 18
        synergy_reasons.append("Fire or gas hazard with blocked emergency egress")
    elif flags.get("has_height_load") and flags.get("has_line_of_fire"):
        synergy_adj = 14
        synergy_reasons.append("Dropped/suspended load or height hazard combined with line-of-fire exposure")
    elif flags["has_chemical"] and flags.get("has_line_of_fire"):
        synergy_adj = 14
        synergy_reasons.append("Hazardous chemical release combined with line-of-fire exposure")
    elif flags.get("has_continuous_gas_alarm") and len(extraction["safety_control_failures"]) >= 1:
        synergy_adj = 10
        synergy_reasons.append("Continuous flammable gas release with alarm activation, failed isolation, and fire/explosion accumulation risk")
    elif flags["has_gas"] and extraction["barrier_status"] != "BARRIER_PRESENT":
        synergy_adj = 6 if flags["has_chemical"] else 10
        synergy_reasons.append("Uncontrolled flammable gas/vapour release")
    elif flags["has_electrical"] and (flags["has_ignition"] or "spark" in t) and len(extraction["safety_control_failures"]) >= 1:
        synergy_adj = 10
        synergy_reasons.append("Exposed live electrical hazard with sparking and missing LOTO isolation")
    elif flags["has_pressure"] and len(extraction["escalation_indicators"]) >= 1:
        synergy_adj = 10
        synergy_reasons.append("Escalating high-pressure steam/line failure while operational")
    elif flags.get("active_hazard_dimensions", 1) >= 2:
        synergy_adj = min(14, 6 + 3 * (flags["active_hazard_dimensions"] - 1))
        synergy_reasons.append(f"{flags['active_hazard_dimensions']} interacting hazard factors detected")

    # Total deterministic score (0-100)
    raw_total = base_matrix_score + exposure_adj + control_adj + escalation_adj + synergy_adj
    if flags["is_minor_cover_or_hinge"]:
        raw_total = min(raw_total, 20)
    elif flags["is_minor_controlled_drip"]:
        raw_total = min(raw_total, 28)
    elif flags["is_small_controlled_fire"]:
        raw_total = max(62, min(raw_total, 72))
    elif flags["is_smoke_uncertain"]:
        raw_total = max(48, min(raw_total, 65))
    elif not flags["is_explosion_fire"] and not re.search(r"\b(spreading rapidly|trapped)\b", t):
        raw_total = min(raw_total, 98)

    final_score = max(0, min(100, int(round(raw_total))))
    risk_priority = get_risk_priority(final_score)

    score_reasons = list(synergy_reasons)
    if extraction["safety_control_failures"]:
        score_reasons.append(f"{len(extraction['safety_control_failures'])} safety control failure(s) identified")
    if extraction["escalation_indicators"]:
        score_reasons.append(f"{len(extraction['escalation_indicators'])} escalation indicator(s) present")
    if emergency["emergency_priority"]:
        score_reasons.extend(emergency["emergency_reasons"])
    if not score_reasons:
        score_reasons.append(f"Severity {sev}/5 x Likelihood {lik}/5 matrix base ({base_matrix_score}/75)")

    return {
        "risk_score": final_score,
        "risk_priority": risk_priority,
        "risk_classification": risk_priority,
        "risk_level": risk_priority.upper(),
        "matrix_base_score": base_matrix_score,
        "adjustments": {
            "exposure_adjustment": exposure_adj,
            "control_failure_adjustment": control_adj,
            "escalation_adjustment": escalation_adj,
            "synergy_adjustment": synergy_adj,
        },
        "score_reasons": list(dict.fromkeys(score_reasons)),
    }


def assess_safety_report_hybrid(
    text: str,
    report_type: str = "NEAR_MISS",
    hazard: Optional[str] = None,
    energy_source: Optional[str] = None,
    exposure: Optional[str] = None,
    barrier_status: Optional[str] = None,
    all_hazards: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Centralized Hybrid AI + Rule-Based Risk Assessment Entry Point.
    Used identically across individual submission, bulk upload, admin dashboard, and weak signals.
    """
    extraction = extract_structured_hazard_profile(
        text=text,
        report_type=report_type,
        hazard=hazard,
        energy_source=energy_source,
        exposure=exposure,
        barrier_status=barrier_status,
        all_hazards=all_hazards,
    )
    emergency = detect_emergency_priority(text, extraction)
    scoring = compute_deterministic_score(extraction, emergency, text)

    nlp_pred = predict_real_world_hazard_category(text)
    return {
        **scoring,
        **emergency,
        "nlp_hazard_category": nlp_pred.get("predicted_category"),
        "nlp_hazard_confidence": nlp_pred.get("confidence", 0.0),
        "severity_level": extraction["severity_level"],
        "likelihood_level": extraction["likelihood_level"],
        "severity": round(extraction["severity_level"] / 5.0, 2),
        "likelihood": round(extraction["likelihood_level"] / 5.0, 2),
        "hazard_category": extraction["hazard_category"],
        "identified_hazards": extraction["all_detected_hazards"],
        "energy_source": extraction["energy_source"],
        "energy_vectors": extraction["energy_vectors"],
        "exposed_workers": extraction["exposed_workers"],
        "equipment_condition": extraction["equipment_condition"],
        "missing_or_failed_controls": extraction["safety_control_failures"],
        "escalation_indicators": extraction["escalation_indicators"],
        "sif_potential": extraction["sif_potential"],
        "extracted_evidence": extraction["evidence"],
        "missing_information_and_uncertainty": extraction["missing_or_unknown"],
        "requires_immediate_human_review": emergency["emergency_priority"] or scoring["risk_score"] >= 60,
        "scoring_model": "hybrid_ai_matrix_v3",
    }

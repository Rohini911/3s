"""
Deterministic Energy Vector and Worker Exposure Analysis
---------------------------------------------------------
Classifies physical energy vectors into standardized categories:
- GRAVITY
- KINETIC
- ELECTRICAL
- THERMAL
- CHEMICAL
- HIGH_PRESSURE / PNEUMATIC / HYDRAULIC
- TOXIC / ATMOSPHERIC
- MULTIPLE
- UNKNOWN

Evaluates worker exposure pathways with high-risk line-of-fire / confined space
prioritized over secondary generic observations.
"""

import re
from typing import Dict, Optional, List, Any

def analyze_energy_and_exposure(text: str) -> Dict[str, Any]:
    """
    Deterministically evaluates energy vector and worker exposure pathways.
    Returns 'UNKNOWN' if no recognizable physical energy vector is detected.
    """
    if not text or not isinstance(text, str):
        return {
            "energy_source": "UNKNOWN",
            "exposure": "Insufficient Information",
            "all_energy_sources": []
        }

    lower_text = text.lower()
    check_text = re.sub(
        r'\bno\s+(?:exposed\s+wiring|electrical\s+malfunction|fire\s+or\s+electrical(?:\s+hazard)?|fire|smoke|flames|malfunction|leaks?|structural\s+stress|hot\s+work(?:\s+or\s+ignition\s+source)?|ignition\s+source|sparks)\b',
        ' ',
        lower_text
    )
    detected_sources: List[str] = []

    # 1. HIGH_PRESSURE / PNEUMATIC / HYDRAULIC (exclude minor contained fitting drip into drip tray)
    is_minor_drip = bool(re.search(r'\b(small\s+(?:oil|caustic|water)?\s*drip|minor\s+(?:fitting\s+)?weep)\b', lower_text)) and bool(re.search(r'\b(intact\s+drip\s+tray|absorbent\s+pad)\b', lower_text))
    if not is_minor_drip and re.search(r'\b(pressurized|pressure|hydraulic|pneumatic|high[- ]pressure|high pressure|blowout|hydrotest|wellhead|choke manifold|bop|steam line|steam escaping|gas line|pipe burst|ruptured hose|psi|bar|stored pressure)\b', check_text):
        detected_sources.append("HIGH_PRESSURE / PNEUMATIC / HYDRAULIC")

    # 2. ELECTRICAL (ignore protective cable cover when no exposed wiring or malfunction)
    is_minor_cable_cover = bool(re.search(r'\bcable\s+cover\b', lower_text)) and bool(re.search(r'\bno\s+exposed\s+wiring\b', lower_text))
    if not is_minor_cable_cover and re.search(r'\b(electrical|voltage|11kv|415v|440v|33kv|230v|switchgear|transformer|live cable|circuit breaker|arc flash|electric shock|de-energiz|loto|lockout|live panel|loose cable|exposed wire|exposed wiring)\b', check_text):
        detected_sources.append("ELECTRICAL")

    # 3. TOXIC / ATMOSPHERIC
    if re.search(r'\b(toxic gas|h2s|hydrogen sulfide|oxygen deficiency|nitrogen|toxic atmosphere|confined space|vessel entry|entering the vessel|entered the vessel|inside the vessel|inside the tank|tank entry|gas test|gas testing|atmospheric monitoring|air monitoring)\b', lower_text):
        detected_sources.append("TOXIC / ATMOSPHERIC")

    # 4. GRAVITY (Explicit elevation or falling heavy mass)
    if re.search(r'\b(suspended loads?|overhead load|dropped object|crane lift|hoist|scaffold|work at height|fall from height|ladder|roof edge|derrick|falling pipe|falling tool|falling object|standing under suspended loads?)\b', lower_text):
        detected_sources.append("GRAVITY")

    # 5. KINETIC (Moving equipment, line-of-fire trajectory, heavy machinery)
    if re.search(r'\b(line of fire|line-of-fire|in the line of fire|stood in the line of fire|standing in line of fire|forklift|(?<!hand )truck|vehicle|reversing|moving equipment|rotating machinery|conveyor|motor assembly|vibration|crush|pinch point|nip point|flywheel|winch|unsafe operation|struck-by|struck by)\b', lower_text):
        detected_sources.append("KINETIC")

    # 6. THERMAL (exclude 'line of fire' and negated fire)
    thermal_text = re.sub(r'\bline[- ]of[- ]fire\b', '', check_text)
    if re.search(r'\b(thermal|fire|flame|flames|erupted|smoke|smoldering|hot work|welding|cutting torch|furnace|boiler|hot surface|molten|flash fire|steam burn|steam escaping|damaged insulation|heat|burn|burning smell|burning odor|overheating|overheat|heat exposure|explosion|ignition|fire / explosion risk|fire or explosion risk)\b', thermal_text):
        detected_sources.append("THERMAL")

    # 7. CHEMICAL (Corrosive / Hazardous liquid or chemical/vapour exposure)
    if re.search(r'\b(chemical|acid|caustic|corrosive|corrosion|vapour|vapor|chemical spill|toxic spill|chemical drum|solvent|hydrocarbon|hydrogen|gas smell|gas odor|gas leak|outlet valve|oil or chemical spill)\b', lower_text) and "TOXIC / ATMOSPHERIC" not in detected_sources:
        detected_sources.append("CHEMICAL")

    # Category determination
    unique_sources = list(dict.fromkeys(detected_sources))
    if len(unique_sources) == 0:
        energy_source = "UNKNOWN"
    elif len(unique_sources) == 1:
        energy_source = unique_sources[0]
    else:
        energy_source = "MULTIPLE"

    # Worker Exposure pathways: prioritize direct line-of-fire and high-energy exposure
    if re.search(r'\b(standing under|beneath suspended load|under load|under suspended load|drop zone|line of fire|line-of-fire|in the line of fire|stood in (?:the )?line of fire|standing in line of fire|entering line of fire|struck-by|struck by)\b', lower_text):
        exposure = "Worker positioned in direct line-of-fire of dynamic trajectory or falling object"
    elif re.search(r'\b(inside vessel|confined space|tank entry|inside pit|manhole|entering the vessel|entered the vessel|vessel entry)\b', lower_text):
        exposure = "Worker occupied within enclosed/confined space atmospheric hazard zone"
    elif re.search(r'\b(touching live|live panel|contact with conductor|bare hands|uninsulated)\b', lower_text) or (
        re.search(r'\b(switchgear|11kv|415v|440v|high[- ]pressure|steam)\b', lower_text) and
        re.search(r'\b(without loto|without.*isolation|no loto|not locked out)\b', lower_text) and
        re.search(r'\b(worker|workers|technician|technicians|operator|crew)\b', lower_text)
    ):
        exposure = "Worker in direct physical proximity to live electrical conductors"
    elif re.search(r'\b(work at height|on scaffold|on roof|ladder without tie-off|near open edge|at elevation|working at height)\b', lower_text):
        exposure = "Worker exposed to unprotected fall edge at elevation"
    elif re.search(r'\b(near forklift|vehicle path|almost hit a pedestrian|pedestrian in roadway|crossing blind spot)\b', lower_text):
        exposure = "Pedestrian situated in immediate trajectory of mobile industrial equipment"
    elif re.search(r'\b(restricted area|entering restricted area|exclusion zone|unsafe proximity|unauthorized entry)\b', lower_text):
        exposure = "Worker situated within restricted or exclusion hazard zone without authorization"
    elif re.search(r'\b(near rotating shaft|reaching into nip|unguarded gear|entanglement|unsafe operation|operating machinery|near moving equipment)\b', lower_text):
        exposure = "Personnel directly engaged in or adjacent to active machinery operation"
    elif re.search(r'\b(water leaking near|water is leaking near).*?(panel|electrical|switch)', lower_text):
        exposure = "Water ingress in immediate proximity to energized electrical equipment"
    elif re.search(r'\b(without ppe|without_ppe|no ppe|without proper ppe|ppe not used|incorrect ppe|not wearing ppe|without helmet|without_helmet|no helmet)\b', lower_text):
        exposure = "Worker exposed to operational hazard without mandatory personal protective equipment"
    elif re.search(r'\b(not_exposed|not in line of fire|zero exposure)\b', lower_text):
        exposure = "Personnel confirmed not exposed to hazardous energy trajectory"
    elif re.search(r'\b(heavy fire|fire erupted|has erupted|uncontrolled flames|fire outbreak|spreading rapidly|explosion)\b', check_text) and re.search(r'\b(lift|elevator|occupied|hall|warehouse|exit|trapped|people|workers|station)\b', lower_text):
        exposure = "Occupants and personnel exposed to active fire/explosion near occupied zone or vertical egress shaft"
    elif re.search(r'\b(heat|burn|burning smell|overheating|heat exposure)\b', lower_text):
        exposure = "Worker exposed to intense thermal energy / overheating equipment hazard"
    elif re.search(r'\b(vapour|vapor|gas smell|gas detector|chemical.*leak|outlet valve)\b', lower_text) and re.search(r'\b(worker|workers|maintenance|operator|crew|technician)\b', lower_text):
        exposure = "Workers exposed to active hazardous gas/chemical release in operational zone"
    elif re.search(r'\b(slip\w*|slippery|trip|walkway|entrance|door|floor)\b', lower_text):
        exposure = "Possible pedestrian worker exposure to surface slip/trip"
    elif re.search(r'\b(worker|workers|man|person|employee|technician|operator|operators|crew|maintenance)\b', lower_text):
        exposure = "Workers present in active operational hazard zone"
    else:
        exposure = "Possible"

    return {
        "energy_source": energy_source,
        "exposure": exposure,
        "all_energy_sources": unique_sources
    }

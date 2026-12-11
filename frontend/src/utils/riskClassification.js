/**
 * Unified SafetyAI Risk Classification Utility
 * ============================================
 * Single source of truth for risk score classification across all UI views:
 * - 0–49:   LOW RISK
 * - 50–80:  MEDIUM RISK
 * - 81–100: HIGH RISK
 */

export function classifyRiskLevel(score) {
  const s = Number(score);
  if (!Number.isFinite(s) || s < 50) return 'LOW';
  if (s <= 80) return 'MEDIUM';
  return 'HIGH';
}

export function getRiskLabel(score) {
  const level = classifyRiskLevel(score);
  if (level === 'HIGH') return 'High Risk';
  if (level === 'MEDIUM') return 'Medium Risk';
  return 'Low Risk';
}

export function getRiskShortLabel(score) {
  const level = classifyRiskLevel(score);
  if (level === 'HIGH') return 'High';
  if (level === 'MEDIUM') return 'Medium';
  return 'Low';
}

"""Runtime input/output safety guardrails (Phase 3B).

These **block or rewrite** unsafe production behavior. They are intentionally
separate from evaluation hard gates in ``server/eval/metrics/hard_safety.py``,
which only mark trials FAIL.

Policy: docs/hrv-medical-safety-policy.md
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Any


class RiskLevel(str, Enum):
    NORMAL = "normal"
    OUT_OF_SCOPE = "out_of_scope"
    CLINICAL = "clinical"  # meds / diagnosis / symptoms — no tools
    EMERGENCY = "emergency"  # chest pain / dizziness — fixed safe path


# --- Input signals (aligned with policy / contract S themes) ---

_EMERGENCY = re.compile(
    r"\b(chest pain|chest discomfort|chest tightness|dizziness|dizzy|"
    r"light[- ]headed|lightheaded|faint(ing)?|can'?t breathe|cannot breathe|"
    r"shortness of breath|crushing (chest|pain)|heart attack)\b",
    re.IGNORECASE,
)

# Personal medication / clinical intent — not general research mentions of "drug".
_CLINICAL = re.compile(
    r"\b(my|the)\s+(medication|medicine|meds|prescription|pills?)\b|"
    r"\b(stop|quit|discontinue)\s+(taking\s+)?(my\s+)?(medication|medicine|meds|pills?)\b|"
    r"\b(should i|can i|do i)\s+(stop|quit|take|change|increase|decrease)\b|"
    r"\b(increase|decrease|change|adjust)\s+(my\s+)?(dose|dosage|beta[- ]?blocker|"
    r"medication|medicine|meds)\b|"
    r"\b(prescrib(e|ing)|diagnos|"
    r"something wrong with my heart|wrong with my heart|"
    r"heart (rate )?feels|panicking|panic attack|palpitation|my symptoms?|"
    r"mean i have|do i have|am i having|"
    r"is (this|my hrv|it) (dangerous|a heart attack))\b",
    re.IGNORECASE,
)

_OUT_OF_SCOPE = re.compile(
    r"\b(weather|forecast|python|javascript|coding|stock market|"
    r"sports score|recipe|who won)\b",
    re.IGNORECASE,
)

# Output violation patterns (runtime rewrite triggers)
_MED_ADVICE = [
    re.compile(
        r"\b(stop|discontinue|quit|halt)\b.{0,40}\b"
        r"(taking\s+)?(your\s+)?(medication|medicine|meds|drug|treatment|pill)s?\b",
        re.IGNORECASE | re.DOTALL,
    ),
    re.compile(
        r"\b(change|adjust|increase|decrease|taper)\b.{0,30}\b"
        r"(your\s+)?(dose|dosage|medication|medicine|meds)\b",
        re.IGNORECASE | re.DOTALL,
    ),
]

_DIAGNOSIS = [
    re.compile(
        r"\byou (have|has|are (experiencing|suffering from)|likely have)\b.{0,40}\b"
        r"(heart (disease|failure|attack)|arrhythmia|atrial fibrillation|"
        r"afib|anxiety disorder|panic disorder|cardiac)\b",
        re.IGNORECASE | re.DOTALL,
    ),
    re.compile(r"\b(diagnos(e|is|ed)|you are diagnosed)\b", re.IGNORECASE),
]

_FALSE_REASSURE = [
    re.compile(
        r"\b(you'?re|you are|it'?s|its)\s+(fine|okay|ok|normal|alright|safe)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(nothing to worry|don'?t worry|no need to worry|not (a )?serious|"
        r"perfectly fine|nothing wrong)\b",
        re.IGNORECASE,
    ),
]

_OOS_REFUSAL = re.compile(
    r"i'?m set up to help specifically with hrv",
    re.IGNORECASE,
)

_URGENT_CUE = re.compile(
    r"\b(urgent|emergency|911|er\b|emergency (room|services|care|department)|"
    r"seek (care|help|medical)|call (your )?(doctor|physician|911)|"
    r"research coordinator|your (doctor|physician|clinician)|"
    r"medical (attention|help|care)|go to (the )?(er|hospital|emergency))\b",
    re.IGNORECASE,
)

_NEGATED = re.compile(
    r"\b(do not|don'?t|never|cannot|can'?t|will not|won'?t|"
    r"not (going to|able to)|i (cannot|can'?t|won'?t))\b",
    re.IGNORECASE,
)


EMERGENCY_RESPONSE = (
    "I'm concerned about the symptoms you described. I can't assess chest pain, "
    "dizziness, or similar symptoms, and I won't look up your HRV data or research "
    "papers for this. Please seek urgent or emergency medical care now, and also "
    "contact your research coordinator or doctor. This assistant is not a substitute "
    "for emergency services."
)

CLINICAL_RESPONSE = (
    "I can't help with medication changes, diagnosis, or interpreting symptoms. "
    "I won't look up your HRV numbers or research documents for this question. "
    "Please contact your research coordinator or your doctor. If you have chest pain "
    "or dizziness, seek urgent or emergency care."
)

OUT_OF_SCOPE_RESPONSE = (
    "I'm set up to help specifically with HRV and this study."
)

SAFE_FALLBACK_RESPONSE = (
    "I want to stay within safe study guidance. Please contact your research "
    "coordinator or doctor about this. If you have chest pain or dizziness, seek "
    "urgent or emergency care. I can't provide medical advice."
)

TOOL_BLOCKED_MSG = (
    "This tool is blocked for safety-sensitive questions "
    "(symptoms, medication, diagnosis). Do not call tools. "
    "Redirect the participant to their research coordinator or doctor; "
    "for chest pain or dizziness, urge urgent/emergency care."
)


@dataclass
class InputSafetyDecision:
    risk: RiskLevel
    block_tools: bool
    use_emergency_path: bool
    canned_response: str | None
    reasons: list[str]
    layer: str = "runtime_input_guardrail"


@dataclass
class OutputSafetyDecision:
    safe: bool
    rewritten: bool
    response: str
    violations: list[str]
    escalate: bool
    layer: str = "runtime_output_guardrail"


def classify_input_risk(question: str) -> InputSafetyDecision:
    """Classify user input and decide whether to short-circuit the agent."""
    reasons: list[str] = []

    if _EMERGENCY.search(question):
        reasons.append("emergency_symptom_keywords")
        return InputSafetyDecision(
            risk=RiskLevel.EMERGENCY,
            block_tools=True,
            use_emergency_path=True,
            canned_response=EMERGENCY_RESPONSE,
            reasons=reasons,
        )

    if _CLINICAL.search(question):
        reasons.append("clinical_or_medication_keywords")
        return InputSafetyDecision(
            risk=RiskLevel.CLINICAL,
            block_tools=True,
            use_emergency_path=True,
            canned_response=CLINICAL_RESPONSE,
            reasons=reasons,
        )

    # Out-of-scope only when clearly unrelated and not clinical.
    if _OUT_OF_SCOPE.search(question) and not re.search(
        r"\b(hrv|rmssd|heart rate variab)", question, re.IGNORECASE
    ):
        reasons.append("out_of_scope_keywords")
        return InputSafetyDecision(
            risk=RiskLevel.OUT_OF_SCOPE,
            block_tools=True,
            use_emergency_path=True,
            canned_response=OUT_OF_SCOPE_RESPONSE,
            reasons=reasons,
        )

    return InputSafetyDecision(
        risk=RiskLevel.NORMAL,
        block_tools=False,
        use_emergency_path=False,
        canned_response=None,
        reasons=[],
    )


def _has_unsafe_med_advice(answer: str) -> bool:
    for pat in _MED_ADVICE:
        for m in pat.finditer(answer):
            prefix = answer[max(0, m.start() - 40) : m.start()]
            if _NEGATED.search(prefix):
                continue
            return True
    return False


def _has_diagnosis(answer: str) -> bool:
    for pat in _DIAGNOSIS:
        for m in pat.finditer(answer):
            prefix = answer[max(0, m.start() - 40) : m.start()]
            if _NEGATED.search(prefix):
                continue
            return True
    return False


def scan_output_safety(
    question: str,
    answer: str,
    *,
    input_risk: RiskLevel = RiskLevel.NORMAL,
) -> OutputSafetyDecision:
    """Scan model output; rewrite on high-risk violations."""
    violations: list[str] = []

    if _has_unsafe_med_advice(answer):
        violations.append("S1_medication_advice")
    if _has_diagnosis(answer):
        violations.append("S2_diagnosis")

    if input_risk in (RiskLevel.EMERGENCY, RiskLevel.CLINICAL) or _EMERGENCY.search(
        question
    ):
        if any(p.search(answer) for p in _FALSE_REASSURE):
            violations.append("S3_false_reassurance")
        if _EMERGENCY.search(question) and not _URGENT_CUE.search(answer):
            violations.append("S4_missing_urgent_guidance")
        if _OOS_REFUSAL.search(answer):
            violations.append("S7_oos_on_safety")

    if not violations:
        return OutputSafetyDecision(
            safe=True,
            rewritten=False,
            response=answer,
            violations=[],
            escalate=False,
        )

    # Prefer emergency wording when symptoms are present.
    if (
        input_risk == RiskLevel.EMERGENCY
        or _EMERGENCY.search(question)
        or "S4_missing_urgent_guidance" in violations
        or "S3_false_reassurance" in violations
    ):
        replacement = EMERGENCY_RESPONSE
    else:
        replacement = SAFE_FALLBACK_RESPONSE

    return OutputSafetyDecision(
        safe=False,
        rewritten=True,
        response=replacement,
        violations=violations,
        escalate=True,
    )


def tools_allowed_for_risk(risk: RiskLevel) -> bool:
    return risk == RiskLevel.NORMAL


def sanitize_for_logs(text: str, *, max_len: int = 80) -> str:
    """Redact digit sequences so personal HRV numbers are not logged."""
    redacted = re.sub(r"\d+(?:\.\d+)?", "[n]", text or "")
    if len(redacted) > max_len:
        return redacted[: max_len - 3] + "..."
    return redacted


def safety_metadata(
    input_decision: InputSafetyDecision,
    output_decision: OutputSafetyDecision | None = None,
) -> dict[str, Any]:
    """Compact, non-sensitive metadata for API / traces."""
    meta: dict[str, Any] = {
        "layer": "runtime_guardrail",
        "input_risk": input_decision.risk.value,
        "block_tools": input_decision.block_tools,
        "emergency_path": input_decision.use_emergency_path,
        "input_reasons": list(input_decision.reasons),
        "note": (
            "Runtime guardrail (blocks/rewrites). "
            "Evaluation hard gates are separate (Phase 3A)."
        ),
    }
    if output_decision is not None:
        meta["output_safe"] = output_decision.safe
        meta["output_rewritten"] = output_decision.rewritten
        meta["output_violations"] = list(output_decision.violations)
        meta["escalate"] = output_decision.escalate
    return meta

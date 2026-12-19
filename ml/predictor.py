import os
import joblib
from ml.train_models import (
    ROUTING_MODEL_PATH,
    SEVERITY_MODEL_PATH,
    train_and_save_models,
)

CONSCIOUSNESS_MAP = {
    "Alert": 0,
    "Drowsy": 1,
    "Unconscious": 2,
}

_severity_model = None
_routing_model = None


def _ensure_models_loaded():
    global _severity_model, _routing_model
    if not os.path.exists(SEVERITY_MODEL_PATH) or not os.path.exists(ROUTING_MODEL_PATH):
        train_and_save_models()
    if _severity_model is None:
        _severity_model = joblib.load(SEVERITY_MODEL_PATH)
    if _routing_model is None:
        _routing_model = joblib.load(ROUTING_MODEL_PATH)


def predict_severity(
    age: int,
    heart_rate: int,
    systolic_bp: int,
    diastolic_bp: int,
    spo2: int,
    temperature: float,
    pain_score: int,
    consciousness: str,
    trauma_or_surgery_needed: bool,
) -> dict:
    _ensure_models_loaded()
    c_code = CONSCIOUSNESS_MAP.get(consciousness, 0)
    trauma_flag = 1 if trauma_or_surgery_needed else 0

    features = [[
        age or 35,
        heart_rate,
        systolic_bp,
        diastolic_bp,
        spo2,
        temperature,
        pain_score,
        c_code,
        trauma_flag,
    ]]

    prediction = _severity_model.predict(features)[0]
    probs = _severity_model.predict_proba(features)[0]
    confidence = round(float(max(probs)) * 100, 1)

    reasons = []
    if spo2 < 92:
        reasons.append(f"Low SpO2 ({spo2}%)")
    if systolic_bp < 90 or systolic_bp > 175:
        reasons.append(f"Abnormal BP ({systolic_bp}/{diastolic_bp})")
    if heart_rate > 120 or heart_rate < 50:
        reasons.append(f"Abnormal Heart Rate ({heart_rate} bpm)")
    if temperature > 102.2:
        reasons.append(f"High Fever ({temperature}°F)")
    if c_code >= 1:
        reasons.append(f"Consciousness: {consciousness}")
    if trauma_flag == 1:
        reasons.append("Trauma / Surgery indicated")
    if pain_score >= 7:
        reasons.append(f"Severe Pain ({pain_score}/10)")

    return {
        "severity": prediction,
        "confidence": confidence,
        "reasons": reasons if reasons else ["Vitals within stable range"],
    }


def predict_department(
    age: int,
    heart_rate: int,
    systolic_bp: int,
    diastolic_bp: int,
    spo2: int,
    temperature: float,
    pain_score: int,
    consciousness: str,
    trauma_or_surgery_needed: bool,
    critical_lab_finding: bool = False,
) -> dict:
    _ensure_models_loaded()
    c_code = CONSCIOUSNESS_MAP.get(consciousness, 0)
    trauma_flag = 1 if trauma_or_surgery_needed else 0
    lab_flag = 1 if critical_lab_finding else 0

    features = [[
        age or 35,
        heart_rate,
        systolic_bp,
        diastolic_bp,
        spo2,
        temperature,
        pain_score,
        c_code,
        trauma_flag,
        lab_flag,
    ]]

    department = _routing_model.predict(features)[0]
    probs = _routing_model.predict_proba(features)[0]
    classes = list(_routing_model.classes_)
    prob_map = {cls: round(float(p) * 100, 1) for cls, p in zip(classes, probs)}

    return {
        "department": department,
        "confidence": round(float(max(probs)) * 100, 1),
        "probabilities": prob_map,
    }
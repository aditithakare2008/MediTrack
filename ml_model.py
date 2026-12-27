import os
import json
from pathlib import Path
from datetime import datetime, date, timedelta
import joblib
import pandas as pd
from models import db, User, ReminderEvent, Prediction, Medicine
from reminders import send_proactive_risk_alert

ARTIFACTS_DIR = Path(__file__).resolve().parent / 'ml_artifacts'
MODEL_FILE = ARTIFACTS_DIR / 'model.joblib'
METRICS_FILE = ARTIFACTS_DIR / 'metrics.json'

FEATURE_COLUMNS = ['adherence_7d', 'missed_7d', 'avg_delay_min', 'meds_per_day', 'age', 'time_of_day', 'day_of_week']

_model_cache = None

def get_trained_model():
    """Loads and caches the trained scikit-learn model pipeline."""
    global _model_cache
    if _model_cache is not None:
        return _model_cache
        
    if MODEL_FILE.exists():
        try:
            _model_cache = joblib.load(MODEL_FILE)
            return _model_cache
        except Exception as e:
            print(f"Error loading model artifact: {e}")
            return None
    return None

def get_model_metrics():
    """Reads model evaluation metrics and training details."""
    if METRICS_FILE.exists():
        try:
            with open(METRICS_FILE, 'r') as f:
                return json.load(f)
        except Exception:
            return None
    return None

def classify_time_of_day(hour):
    """Categorizes an hour into morning, afternoon, or evening."""
    if 5 <= hour < 12:
        return 'morning'
    elif 12 <= hour < 17:
        return 'afternoon'
    else:
        return 'evening'

def extract_patient_features(patient_id, target_datetime=None):
    """
    Extracts behavioral and schedule features for a patient over the past 7 days.
    Returns (DataFrame, explanation_data_dict) or (None, reason_str).
    """
    if target_datetime is None:
        target_datetime = datetime.now()
        
    patient = db.session.get(User, patient_id)
    if not patient:
        return None, "Patient not found."
        
    seven_days_ago = target_datetime - timedelta(days=7)
    
    # Query past 7-day dose events (completed doses: TAKEN, SKIPPED, MISSED)
    past_events = ReminderEvent.query.filter(
        ReminderEvent.patient_id == patient_id,
        ReminderEvent.scheduled_datetime >= seven_days_ago,
        ReminderEvent.scheduled_datetime < target_datetime,
        ReminderEvent.status.in_(['TAKEN', 'SKIPPED', 'MISSED'])
    ).all()
    
    # Require at least 3 historical records to form an explainable prediction
    if len(past_events) < 3:
        return None, "Insufficient data for prediction (at least 3 completed dose records required)."
        
    taken_count = sum(1 for e in past_events if e.status == 'TAKEN')
    missed_count = sum(1 for e in past_events if e.status == 'MISSED')
    total_eligible = len(past_events)
    
    adherence_7d = round((taken_count / total_eligible) * 100.0, 1) if total_eligible > 0 else 0.0
    
    # Average response delay in minutes for responded events
    delays = [e.response_delay_minutes for e in past_events if e.response_delay_minutes is not None]
    avg_delay_min = round(float(sum(delays) / len(delays)), 1) if delays else 5.0
    
    # Medicines count
    meds_count = Medicine.query.filter_by(patient_id=patient_id, is_active=True).count()
    if meds_count == 0:
        meds_count = 1
        
    # Patient age (default to 60 if not specified)
    patient_age = patient.age if patient.age is not None else 60
    
    # Time of day and weekday of upcoming dose
    time_of_day = classify_time_of_day(target_datetime.hour)
    day_of_week = target_datetime.weekday()
    
    features_dict = {
        'adherence_7d': adherence_7d,
        'missed_7d': missed_count,
        'avg_delay_min': avg_delay_min,
        'meds_per_day': meds_count,
        'age': patient_age,
        'time_of_day': time_of_day,
        'day_of_week': day_of_week
    }
    
    df = pd.DataFrame([features_dict], columns=FEATURE_COLUMNS)
    return df, features_dict

def predict_missed_risk(patient_id, reminder_event=None, target_datetime=None):
    """
    Estimates probability that a patient will fail to respond within 30 min.
    Risk categories:
    - LOW: prob < 0.40
    - MEDIUM: 0.40 <= prob <= 0.70
    - HIGH: prob > 0.70
    """
    model = get_trained_model()
    if model is None:
        return {
            'status': 'error',
            'risk_level': 'UNKNOWN',
            'probability': None,
            'probability_pct': None,
            'message': 'ML Model not trained or loaded.',
            'explanation': 'Machine learning model artifact is not available.'
        }
        
    dt = target_datetime
    if dt is None and reminder_event is not None:
        dt = reminder_event.scheduled_datetime
    if dt is None:
        dt = datetime.now()
        
    df, features = extract_patient_features(patient_id, target_datetime=dt)
    if df is None:
        return {
            'status': 'insufficient_data',
            'risk_level': 'INSUFFICIENT_DATA',
            'probability': None,
            'probability_pct': None,
            'message': features,  # Contains the insufficient data reason
            'explanation': 'Insufficient historical dose data to compute an explainable prediction.'
        }
        
    try:
        # Logistic Regression predicted probability of positive class (MISSED = 1)
        prob = float(model.predict_proba(df)[0][1])
        prob_pct = round(prob * 100.0, 1)
        
        if prob < 0.40:
            risk_level = 'LOW'
        elif prob <= 0.70:
            risk_level = 'MEDIUM'
        else:
            risk_level = 'HIGH'
            
        # Build explainable human-readable rationale
        reasons = []
        if features['adherence_7d'] < 60:
            reasons.append(f"low 7-day adherence ({features['adherence_7d']}%)")
        elif features['adherence_7d'] > 85:
            reasons.append(f"strong 7-day adherence ({features['adherence_7d']}%)")
            
        if features['missed_7d'] > 0:
            reasons.append(f"{features['missed_7d']} missed response(s) in past week")
            
        if features['avg_delay_min'] > 15:
            reasons.append(f"slower average response delay ({features['avg_delay_min']} min)")
            
        if features['time_of_day'] == 'evening':
            reasons.append("evening reminder slot (historically lower response rates)")
            
        if features['meds_per_day'] >= 4:
            reasons.append(f"higher pill regimen burden ({features['meds_per_day']} meds/day)")
            
        if reasons:
            explanation = f"Risk driven by {', '.join(reasons)}."
        else:
            explanation = "Patient exhibits consistent response patterns with low historical variance."
            
        # Read previous prediction before saving new one to detect unchanged risk state
        prev_pred = Prediction.query.filter_by(patient_id=patient_id).order_by(
            Prediction.created_at.desc()
        ).first()

        # Store in database
        pred_record = Prediction(
            patient_id=patient_id,
            reminder_event_id=reminder_event.id if reminder_event else None,
            probability=round(prob, 4),
            risk_level=risk_level,
            explanation=explanation,
            features_used=json.dumps(features),
            model_version='logreg_v1.0'
        )
        db.session.add(pred_record)
        db.session.commit()
        
        # If HIGH risk, notify caregivers — skip spam if previous risk state was already HIGH and unchanged
        if risk_level == 'HIGH':
            state_changed_to_high = (prev_pred is None or prev_pred.risk_level != 'HIGH')
            event_id = reminder_event.id if reminder_event else None
            if state_changed_to_high or event_id is not None:
                send_proactive_risk_alert(patient_id, event_id, prob, explanation)
            
        return {
            'status': 'success',
            'risk_level': risk_level,
            'probability': prob,
            'probability_pct': prob_pct,
            'explanation': explanation,
            'features': features,
            'prediction_id': pred_record.id
        }
        
    except Exception as e:
        return {
            'status': 'error',
            'risk_level': 'UNKNOWN',
            'probability': None,
            'probability_pct': None,
            'message': str(e),
            'explanation': 'Error occurred during risk calculation.'
        }


def get_patient_risk_trend(patient_id, limit=10):
    """
    Returns prediction history and trend direction comparing latest vs previous prediction.
    Does not fabricate confidence or claim disease prediction.
    """
    history = Prediction.query.filter_by(patient_id=patient_id).order_by(
        Prediction.created_at.desc()
    ).limit(limit).all()

    if not history:
        return {
            'current': None,
            'previous': None,
            'delta_pct': None,
            'direction': 'NO_DATA',
            'history': [],
        }

    current = history[0]
    previous = history[1] if len(history) >= 2 else None

    if previous is None:
        return {
            'current': current,
            'previous': None,
            'delta_pct': None,
            'direction': 'INSUFFICIENT_HISTORY',
            'history': history,
        }

    delta_pct = round((current.probability - previous.probability) * 100.0, 1)
    if delta_pct > 2.0:
        direction = 'INCREASING'
    elif delta_pct < -2.0:
        direction = 'DECREASING'
    else:
        direction = 'STABLE'

    return {
        'current': current,
        'previous': previous,
        'delta_pct': delta_pct,
        'direction': direction,
        'history': history,
    }

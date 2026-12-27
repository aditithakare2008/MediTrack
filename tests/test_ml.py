from datetime import datetime, date, timedelta
from models import db, User, Medicine, ReminderEvent, Alert, Prediction
from ml_model import extract_patient_features, predict_missed_risk

def test_ml_insufficient_data(app, sample_users):
    with app.app_context():
        p1_id = sample_users['p1']
        
        # Only 1 dose record exists (less than minimum 3 required)
        event = ReminderEvent(
            patient_id=p1_id, medicine_name="Med Solo", dosage="10mg",
            scheduled_date=date.today() - timedelta(days=1), scheduled_time="08:00",
            scheduled_datetime=datetime.now() - timedelta(days=1),
            next_reminder_datetime=datetime.now() - timedelta(days=1),
            status='TAKEN', response_delay_minutes=4
        )
        db.session.add(event)
        db.session.commit()
        
        res = predict_missed_risk(p1_id)
        assert res['status'] == 'insufficient_data'
        assert res['risk_level'] == 'INSUFFICIENT_DATA'
        assert "at least 3 completed dose records required" in res['message']

def test_ml_prediction_with_sufficient_history(app, sample_users):
    with app.app_context():
        p1_id = sample_users['p1']
        cg1_id = sample_users['cg1']
        
        # Add medicine
        med = Medicine(patient_id=p1_id, name="CardioMed", dosage="20mg")
        db.session.add(med)
        db.session.commit()
        
        # Create 5 historical events with low adherence (frequent misses)
        now = datetime.now()
        for i in range(1, 6):
            dt = now - timedelta(days=i)
            status = 'MISSED' if i in [1, 2, 3] else 'TAKEN'
            event = ReminderEvent(
                patient_id=p1_id, medicine_name="CardioMed", dosage="20mg",
                scheduled_date=dt.date(), scheduled_time="20:00",
                scheduled_datetime=dt, next_reminder_datetime=dt,
                status=status, response_delay_minutes=25 if status == 'TAKEN' else None
            )
            db.session.add(event)
        db.session.commit()
        
        # Run ML risk prediction
        res = predict_missed_risk(p1_id)
        assert res['status'] == 'success'
        assert res['probability'] is not None
        assert 0.0 <= res['probability'] <= 1.0
        assert res['risk_level'] in ['LOW', 'MEDIUM', 'HIGH']
        assert 'Risk driven by' in res['explanation'] or 'Patient exhibits' in res['explanation']
        
        # Verify prediction recorded in database
        pred_record = Prediction.query.filter_by(patient_id=p1_id).first()
        assert pred_record is not None
        assert pred_record.risk_level == res['risk_level']
        
        # If risk was HIGH, verify proactive caregiver alert was triggered
        if res['risk_level'] == 'HIGH':
            alert = Alert.query.filter_by(
                caregiver_id=cg1_id, patient_id=p1_id, alert_type='PROACTIVE_RISK'
            ).first()
            assert alert is not None
            assert "High Risk Alert" in alert.title

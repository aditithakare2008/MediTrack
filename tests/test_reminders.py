from datetime import datetime, date, timedelta
from models import db, User, Medicine, Schedule, ReminderEvent, Alert, CaregiverPatient
from reminders import (
    generate_daily_reminder_events, process_escalations_and_missed,
    record_dose_response, calculate_patient_adherence
)

def test_generate_daily_reminders(app, sample_users):
    with app.app_context():
        p1_id = sample_users['p1']
        cg1_id = sample_users['cg1']
        
        # Create medicine and schedule
        med = Medicine(patient_id=p1_id, created_by_id=cg1_id, name="Metformin", dosage="500 mg")
        db.session.add(med)
        db.session.commit()
        
        sched = Schedule(
            medicine_id=med.id, patient_id=p1_id, scheduled_time="09:00",
            frequency_type="daily"
        )
        db.session.add(sched)
        db.session.commit()
        
        today = date.today()
        count = generate_daily_reminder_events(target_date=today, patient_id=p1_id)
        assert count == 1
        
        # Verify event created
        event = ReminderEvent.query.filter_by(patient_id=p1_id, scheduled_date=today).first()
        assert event is not None
        assert event.medicine_name == "Metformin"
        assert event.dosage == "500 mg"
        assert event.status == "PENDING"
        
        # Ensure duplicate generation is prevented
        count2 = generate_daily_reminder_events(target_date=today, patient_id=p1_id)
        assert count2 == 0

def test_snooze_and_max_snoozes(app, sample_users):
    with app.app_context():
        p1_id = sample_users['p1']
        today = date.today()
        dt = datetime.combine(today, datetime.min.time().replace(hour=8, minute=0))
        
        event = ReminderEvent(
            patient_id=p1_id, medicine_name="Aspirin", dosage="75 mg",
            scheduled_date=today, scheduled_time="08:00", scheduled_datetime=dt,
            next_reminder_datetime=dt, status='PENDING', snooze_count=0, max_snoozes=2
        )
        db.session.add(event)
        db.session.commit()
        
        # First snooze
        ok, msg = record_dose_response(event.id, p1_id, 'SNOOZE')
        assert ok is True
        assert event.snooze_count == 1
        
        # Second snooze
        ok2, msg2 = record_dose_response(event.id, p1_id, 'SNOOZE')
        assert ok2 is True
        assert event.snooze_count == 2
        
        # Third snooze should be rejected (max 2 reached)
        ok3, msg3 = record_dose_response(event.id, p1_id, 'SNOOZE')
        assert ok3 is False
        assert "Maximum of 2 snoozes reached" in msg3
        assert event.snooze_count == 2

def test_dose_taken_and_skipped(app, sample_users):
    with app.app_context():
        p1_id = sample_users['p1']
        today = date.today()
        dt = datetime.now()
        
        event1 = ReminderEvent(
            patient_id=p1_id, medicine_name="Med A", dosage="1 tab",
            scheduled_date=today, scheduled_time="10:00", scheduled_datetime=dt,
            next_reminder_datetime=dt, status='PENDING'
        )
        event2 = ReminderEvent(
            patient_id=p1_id, medicine_name="Med B", dosage="2 tab",
            scheduled_date=today, scheduled_time="12:00", scheduled_datetime=dt,
            next_reminder_datetime=dt, status='PENDING'
        )
        db.session.add_all([event1, event2])
        db.session.commit()
        
        # Mark event 1 TAKEN
        ok1, _ = record_dose_response(event1.id, p1_id, 'TAKEN')
        assert ok1 is True
        assert event1.status == 'TAKEN'
        assert event1.response_time is not None
        
        # Mark event 2 SKIPPED
        ok2, _ = record_dose_response(event2.id, p1_id, 'SKIPPED', notes="Fasting")
        assert ok2 is True
        assert event2.status == 'SKIPPED'
        assert event2.notes == "Fasting"

def test_escalation_and_missed_dose_alert(app, sample_users):
    with app.app_context():
        p1_id = sample_users['p1']
        cg1_id = sample_users['cg1']
        
        # Create an event scheduled 35 minutes ago
        now = datetime.now()
        past_35m = now - timedelta(minutes=35)
        
        event = ReminderEvent(
            patient_id=p1_id, medicine_name="Insulin", dosage="10 units",
            scheduled_date=past_35m.date(), scheduled_time=past_35m.strftime('%H:%M'),
            scheduled_datetime=past_35m, next_reminder_datetime=past_35m,
            status='PENDING', escalation_level=0
        )
        db.session.add(event)
        db.session.commit()
        
        # Process escalations
        result = process_escalations_and_missed(current_time=now)
        assert result['missed'] == 1
        
        # Verify event marked MISSED
        db.session.refresh(event)
        assert event.status == 'MISSED'
        
        # Verify alert sent to linked caregiver cg1
        alert = Alert.query.filter_by(caregiver_id=cg1_id, patient_id=p1_id, alert_type='MISSED_DOSE').first()
        assert alert is not None
        assert "Missed Dose: Insulin" in alert.title
        assert alert.severity == 'danger'

def test_adherence_calculation(app, sample_users):
    with app.app_context():
        p1_id = sample_users['p1']
        today = date.today()
        
        # 6 TAKEN, 2 SKIPPED, 2 MISSED -> total eligible = 10, adherence = 60.0%
        events = []
        for i in range(6):
            events.append(ReminderEvent(
                patient_id=p1_id, medicine_name=f"Med T{i}", dosage="1 tab",
                scheduled_date=today, scheduled_time=f"0{i}:00",
                scheduled_datetime=datetime.now(), next_reminder_datetime=datetime.now(),
                status='TAKEN'
            ))
        for i in range(2):
            events.append(ReminderEvent(
                patient_id=p1_id, medicine_name=f"Med S{i}", dosage="1 tab",
                scheduled_date=today, scheduled_time=f"1{i}:00",
                scheduled_datetime=datetime.now(), next_reminder_datetime=datetime.now(),
                status='SKIPPED'
            ))
        for i in range(2):
            events.append(ReminderEvent(
                patient_id=p1_id, medicine_name=f"Med M{i}", dosage="1 tab",
                scheduled_date=today, scheduled_time=f"2{i}:00",
                scheduled_datetime=datetime.now(), next_reminder_datetime=datetime.now(),
                status='MISSED'
            ))
            
        db.session.add_all(events)
        db.session.commit()
        
        stats = calculate_patient_adherence(p1_id)
        assert stats['taken'] == 6
        assert stats['skipped'] == 2
        assert stats['missed'] == 2
        assert stats['total_eligible'] == 10
        assert stats['adherence_pct'] == 60.0

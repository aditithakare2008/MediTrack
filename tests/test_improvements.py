import re
import sqlite3
from collections import Counter
from datetime import datetime, date, timedelta
from unittest.mock import patch

from models import (
    db, User, Medicine, Schedule, ReminderEvent, Alert,
    Prediction, StockLog, ReminderJobLog, AuditLog, CaregiverPatient
)
from reminders import (
    generate_daily_reminder_events, process_escalations_and_missed,
    record_dose_response, record_dose_delivery_status,
    record_missed_dose_reason, record_caregiver_observation,
    calculate_missed_reason_stats, calculate_patient_adherence,
    calculate_adherence_trend, update_alert_lifecycle,
    escalate_unacknowledged_alerts, send_proactive_risk_alert,
    calculate_medicine_stock_status, record_stock_change,
    build_adherence_calendar, build_caregiver_patient_summary,
)
from ml_model import get_patient_risk_trend
from security import is_safe_redirect
from migrate_db import migrate_sqlite_db


def test_reminder_preferences_persistence_and_delivery_status(client, sample_users, app):
    client.post('/auth/login', data={'email': 'p1@test.com', 'password': 'Patient@123'})
    resp = client.post('/patient/preferences', json={'sound_enabled': True, 'voice_enabled': True})
    assert resp.status_code == 200
    data = resp.get_json()
    assert data['sound_enabled'] is True
    assert data['voice_enabled'] is True

    with app.app_context():
        p1 = db.session.get(User, sample_users['p1'])
        assert p1.reminder_sound_enabled is True
        assert p1.reminder_voice_enabled is True

        dt = datetime.now()
        ev = ReminderEvent(
            patient_id=p1.id, medicine_name='TestMed', dosage='10 mg',
            scheduled_date=date.today(), scheduled_time=dt.strftime('%H:%M'),
            scheduled_datetime=dt, next_reminder_datetime=dt, status='PENDING'
        )
        db.session.add(ev)
        db.session.commit()
        ev_id = ev.id

    r_del = client.post('/patient/reminders/delivery-status', json={
        'event_id': ev_id, 'status': 'AUDIO_ATTEMPTED'
    })
    assert r_del.status_code == 200

    with app.app_context():
        ev = db.session.get(ReminderEvent, ev_id)
        assert ev.delivery_status == 'AUDIO_ATTEMPTED'
        assert ReminderJobLog.query.filter_by(reminder_event_id=ev_id, job_type='AUDIO_ATTEMPTED').count() == 1


def test_invalid_schedule_logged_as_failed_job(app, sample_users):
    with app.app_context():
        med = Medicine(patient_id=sample_users['p1'], name='BadTimeMed', dosage='5 mg')
        db.session.add(med)
        db.session.commit()
        sched = Schedule(medicine_id=med.id, patient_id=sample_users['p1'], scheduled_time='99:99', frequency_type='daily')
        db.session.add(sched)
        db.session.commit()

        created = generate_daily_reminder_events(target_date=date.today(), patient_id=sample_users['p1'])
        assert created == 0
        fail_log = ReminderJobLog.query.filter_by(job_type='DAILY_GENERATE', status='FAILED').first()
        assert fail_log is not None


def test_alert_lifecycle_and_escalation(app, sample_users, client):
    with app.app_context():
        p1_id = sample_users['p1']
        cg1_id = sample_users['cg1']
        cg2_id = sample_users['cg2']
        old_time = datetime.utcnow() - timedelta(hours=5)

        alert = Alert(
            caregiver_id=cg1_id, patient_id=p1_id, alert_type='MISSED_DOSE',
            title='Missed Dose: Test', message='Missed test', severity='high',
            lifecycle_status='NEW', created_at=old_time
        )
        db.session.add(alert)
        db.session.commit()
        alert_id = alert.id

        # Escalate unacknowledged alert (> 4h old)
        esc = escalate_unacknowledged_alerts(hours_threshold=4, max_escalations=2)
        assert esc == 1
        db.session.refresh(alert)
        assert alert.escalation_count == 1
        assert alert.severity == 'danger'

        # Running immediately again must NOT spam another escalation
        esc2 = escalate_unacknowledged_alerts(hours_threshold=4, max_escalations=2)
        assert esc2 == 0

        # Unauthorized caregiver cannot update alert
        ok_unauth, _ = update_alert_lifecycle(alert_id, cg2_id, 'ACKNOWLEDGED')
        assert ok_unauth is False

        # Authorized caregiver acknowledges, flags follow-up, then resolves
        ok1, _ = update_alert_lifecycle(alert_id, cg1_id, 'ACKNOWLEDGED', follow_up_note='Called patient')
        assert ok1 is True
        db.session.refresh(alert)
        assert alert.lifecycle_status == 'ACKNOWLEDGED'
        assert alert.acknowledged_at is not None
        assert alert.follow_up_note == 'Called patient'

        ok2, _ = update_alert_lifecycle(alert_id, cg1_id, 'FOLLOW_UP_REQUIRED', follow_up_note='Will visit tonight')
        assert ok2 is True
        assert alert.lifecycle_status == 'FOLLOW_UP_REQUIRED'

        ok3, _ = update_alert_lifecycle(alert_id, cg1_id, 'RESOLVED', follow_up_note='Dose confirmed later')
        assert ok3 is True
        assert alert.lifecycle_status == 'RESOLVED'
        assert alert.resolved_at is not None

        # Also test proactive alert deduplication for unchanged unresolved HIGH state
        first = send_proactive_risk_alert(p1_id, None, 0.85, 'High risk')
        second = send_proactive_risk_alert(p1_id, None, 0.86, 'Still high risk')
        assert first == 1
        assert second == 0


def test_missed_dose_reasons_and_caregiver_observation(app, sample_users):
    with app.app_context():
        p1_id = sample_users['p1']
        p2_id = sample_users['p2']
        cg1_id = sample_users['cg1']
        today = date.today()
        dt = datetime.now()

        ev1 = ReminderEvent(
            patient_id=p1_id, medicine_name='Med1', dosage='1 tab',
            scheduled_date=today, scheduled_time='09:00', scheduled_datetime=dt,
            next_reminder_datetime=dt, status='PENDING'
        )
        ev2 = ReminderEvent(
            patient_id=p1_id, medicine_name='Med2', dosage='1 tab',
            scheduled_date=today, scheduled_time='10:00', scheduled_datetime=dt,
            next_reminder_datetime=dt, status='MISSED'
        )
        db.session.add_all([ev1, ev2])
        db.session.commit()

        # Skip with structured reason
        ok, _ = record_dose_response(ev1.id, p1_id, 'SKIPPED', missed_reason='AWAY_FROM_HOME')
        assert ok is True
        assert ev1.missed_reason == 'AWAY_FROM_HOME'

        # Unauthorized patient cannot edit another patient's missed dose reason
        ok_bad, _ = record_missed_dose_reason(ev2.id, p2_id, 'FORGOT')
        assert ok_bad is False

        # Authorized patient records missed-dose reason
        ok_good, _ = record_missed_dose_reason(ev2.id, p1_id, 'FORGOT', notes='Busy morning')
        assert ok_good is True
        assert ev2.missed_reason == 'FORGOT'

        # Caregiver observation saved separately from patient's notes
        ok_obs, _ = record_caregiver_observation(ev2.id, cg1_id, 'Reminded over phone')
        assert ok_obs is True
        assert ev2.caregiver_observation == 'Reminded over phone'
        assert ev2.notes == 'Busy morning'

        stats = calculate_missed_reason_stats(p1_id, days=30)
        assert stats['total_non_taken'] == 2
        assert stats['reported_count'] == 2
        assert stats['unreported_count'] == 0


def test_risk_history_trend_and_adherence_trend(app, sample_users):
    with app.app_context():
        p1_id = sample_users['p1']
        now = datetime.utcnow()

        # Increasing risk: 0.30 (LOW) -> 0.55 (MEDIUM) -> 0.75 (HIGH)
        db.session.add_all([
            Prediction(patient_id=p1_id, probability=0.30, risk_level='LOW', created_at=now - timedelta(days=2)),
            Prediction(patient_id=p1_id, probability=0.55, risk_level='MEDIUM', created_at=now - timedelta(days=1)),
            Prediction(patient_id=p1_id, probability=0.75, risk_level='HIGH', created_at=now),
        ])
        db.session.commit()

        trend = get_patient_risk_trend(p1_id)
        assert trend['current'].risk_level == 'HIGH'
        assert trend['previous'].risk_level == 'MEDIUM'
        assert trend['direction'] == 'INCREASING'
        assert trend['delta_pct'] == 20.0

        # Adherence trend: prior 7d = 50% (1/2 taken), recent 7d = 100% (2/2 taken) -> IMPROVING (+50%)
        today = date.today()
        for d_off, st in [(1, 'TAKEN'), (2, 'TAKEN'), (9, 'TAKEN'), (10, 'MISSED')]:
            d = today - timedelta(days=d_off)
            dt = datetime.combine(d, datetime.min.time().replace(hour=8, minute=0))
            db.session.add(ReminderEvent(
                patient_id=p1_id, medicine_name=f'TMed{d_off}', dosage='1 tab',
                scheduled_date=d, scheduled_time='08:00', scheduled_datetime=dt,
                next_reminder_datetime=dt, status=st
            ))
        db.session.commit()

        adh_trend = calculate_adherence_trend(p1_id, window_days=7)
        assert adh_trend['recent_pct'] == 100.0
        assert adh_trend['previous_pct'] == 50.0
        assert adh_trend['direction'] == 'IMPROVING'
        assert adh_trend['delta_pct'] == 50.0


def test_medicine_stock_tracking_and_separate_adherence(app, sample_users):
    with app.app_context():
        p1_id = sample_users['p1']
        med = Medicine(patient_id=p1_id, name='StockMed', dosage='1 tab', units_per_dose=1, low_stock_threshold=5)
        db.session.add(med)
        db.session.commit()

        # Daily schedule => 1 unit/day
        sched = Schedule(medicine_id=med.id, patient_id=p1_id, scheduled_time='08:00', frequency_type='daily')
        db.session.add(sched)
        db.session.commit()

        # Set initial 4 units => LOW stock (~4 days <= 5d threshold)
        record_stock_change(med, 'INITIAL', 4, actor_id=p1_id, note='Opening count')
        st = calculate_medicine_stock_status(med)
        assert st['status'] == 'LOW'
        assert st['days_remaining'] == 4

        # Take 1 dose => decrements to 3
        dt = datetime.now()
        ev = ReminderEvent(
            patient_id=p1_id, medicine_id=med.id, medicine_name='StockMed', dosage='1 tab',
            scheduled_date=date.today(), scheduled_time='08:00', scheduled_datetime=dt,
            next_reminder_datetime=dt, status='PENDING'
        )
        db.session.add(ev)
        db.session.commit()
        record_dose_response(ev.id, p1_id, 'TAKEN')
        db.session.refresh(med)
        assert med.stock_quantity == 3
        assert StockLog.query.filter_by(medicine_id=med.id, change_type='DOSE_TAKEN').count() == 1

        # Refill +30 => 33 units => OK
        record_stock_change(med, 'REFILL', 30, actor_id=p1_id, note='Pharmacy refill')
        st2 = calculate_medicine_stock_status(med)
        assert st2['status'] == 'OK'
        assert st2['stock_quantity'] == 33
        assert st2['days_remaining'] == 33


def test_adherence_calendar_and_caregiver_summary(app, sample_users):
    with app.app_context():
        p1_id = sample_users['p1']
        cg1_id = sample_users['cg1']
        today = date.today()
        dt = datetime.combine(today, datetime.min.time().replace(hour=9, minute=0))
        db.session.add(ReminderEvent(
            patient_id=p1_id, medicine_name='CalMed', dosage='5 mg',
            scheduled_date=today, scheduled_time='09:00', scheduled_datetime=dt,
            next_reminder_datetime=dt, status='TAKEN'
        ))
        db.session.commit()

        cal = build_adherence_calendar(p1_id, year=today.year, month=today.month)
        assert cal['totals']['taken'] == 1
        assert cal['adherence_pct'] == 100.0
        assert today.isoformat() in cal['by_date']

        summary = build_caregiver_patient_summary(p1_id, cg1_id, target_date=today)
        assert summary['daily']['taken'] == 1
        assert summary['daily']['adherence_pct'] == 100.0
        assert summary['monthly']['taken'] == 1


def test_unauthorized_access_and_admin_controls(client, sample_users, app):
    p2_id = sample_users['p2']
    cg1_id = sample_users['cg1']

    # Caregiver 1 cannot access unlinked Patient 2 calendar or summary
    client.post('/auth/login', data={'email': 'cg1@test.com', 'password': 'Caregiver@123'})
    r_cal = client.get(f'/caregiver/patient/{p2_id}/calendar', follow_redirects=True)
    assert b'Unauthorized' in r_cal.data
    r_sum = client.get(f'/caregiver/patient/{p2_id}/summary', follow_redirects=True)
    assert b'Unauthorized' in r_sum.data

    # Admin can toggle user active & view audit logs
    client.get('/auth/logout')
    client.post('/auth/login', data={'email': 'admin@test.com', 'password': 'Admin@123'})
    assert client.get('/admin/audit-logs').status_code == 200
    resp_toggle = client.post(f'/admin/user/{cg1_id}/toggle-active', follow_redirects=True)
    assert resp_toggle.status_code == 200
    with app.app_context():
        assert db.session.get(User, cg1_id).is_active is False
        assert AuditLog.query.filter_by(action='ADMIN_USER_STATUS_CHANGED').count() == 1


def test_csrf_protection_and_safe_redirect(app):
    assert is_safe_redirect('/patient/dashboard') is True
    assert is_safe_redirect('//evil.example.com') is False
    assert is_safe_redirect('https://evil.example.com') is False

    app.config['WTF_CSRF_ENABLED'] = True
    c = app.test_client()
    # Missing CSRF token on POST must return 400
    r_bad = c.post('/auth/login', data={'email': 'a@b.com', 'password': 'pw'})
    assert r_bad.status_code == 400


def test_patient_dashboard_has_no_duplicate_reminder_controls(client, sample_users, app):
    with app.app_context():
        p1_id = sample_users['p1']
        today = date.today()
        for idx in range(3):
            dt = datetime.combine(today, datetime.min.time().replace(hour=20 + idx, minute=0))
            db.session.add(ReminderEvent(
                patient_id=p1_id, medicine_name=f'Med{idx}', dosage='10 mg',
                scheduled_date=today, scheduled_time=f'{20+idx}:00',
                scheduled_datetime=dt, next_reminder_datetime=dt, status='PENDING'
            ))
        db.session.commit()

    client.post('/auth/login', data={'email': 'p1@test.com', 'password': 'Patient@123'})
    resp = client.get('/patient/dashboard')
    assert resp.status_code == 200
    html = resp.data.decode('utf-8')

    for forbidden in ['enable-sound-btn', 'enable-voice-btn', 'reminder-audio', 'Enable Reminder Sound', 'Enable Voice Reminders']:
        assert html.count(forbidden) == 0
    for single in ['id="sound-toggle"', 'id="voice-toggle"', 'id="test-sound-btn"', 'id="test-voice-btn"']:
        assert html.count(single) == 1

    ids = re.findall(r'\bid="([^"]+)"', html)
    assert not {k: v for k, v in Counter(ids).items() if v > 1}


def test_database_migration_safety_and_idempotency(tmp_path):
    db_file = tmp_path / 'legacy.db'
    conn = sqlite3.connect(db_file)
    cur = conn.cursor()
    cur.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, email VARCHAR(120))")
    cur.execute("CREATE TABLE caregiver_patient (id INTEGER PRIMARY KEY, caregiver_id INTEGER, patient_id INTEGER)")
    cur.execute("CREATE TABLE medicines (id INTEGER PRIMARY KEY, patient_id INTEGER, name VARCHAR(120))")
    cur.execute("CREATE TABLE reminder_events (id INTEGER PRIMARY KEY, patient_id INTEGER, status VARCHAR(20))")
    cur.execute("CREATE TABLE alerts (id INTEGER PRIMARY KEY, is_read BOOLEAN DEFAULT 0, read_at DATETIME)")
    cur.execute("INSERT INTO users (id, email) VALUES (1, 'keepme@test.com')")
    cur.execute("INSERT INTO alerts (id, is_read) VALUES (1, 1)")
    conn.commit()
    conn.close()

    # Run migration twice — must preserve data and succeed cleanly both times
    assert migrate_sqlite_db(db_file, create_backup=False) is True
    assert migrate_sqlite_db(db_file, create_backup=False) is True

    conn = sqlite3.connect(db_file)
    assert conn.execute("SELECT email FROM users WHERE id=1").fetchone()[0] == 'keepme@test.com'
    assert conn.execute("SELECT lifecycle_status FROM alerts WHERE id=1").fetchone()[0] == 'ACKNOWLEDGED'
    conn.close()

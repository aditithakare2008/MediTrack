import calendar as py_calendar
from datetime import datetime, date, time, timedelta
import logging
from models import (
    db, User, Schedule, ReminderEvent, Alert, CaregiverPatient,
    Medicine, StockLog, ReminderJobLog, Prediction
)

logger = logging.getLogger(__name__)

# Optional missed/skip reason codes (preserved across UI, reports & stats)
MISSED_REASONS = [
    ('FORGOT', 'Forgot'),
    ('AWAY_FROM_HOME', 'Away from home'),
    ('MEDICINE_UNAVAILABLE', 'Medicine unavailable / out of stock'),
    ('REMINDER_NOT_NOTICED', 'Reminder not noticed'),
    ('FELT_UNWELL', 'Felt unwell'),
    ('OTHER', 'Other'),
]
MISSED_REASON_LABELS = dict(MISSED_REASONS)
VALID_MISSED_REASONS = set(MISSED_REASON_LABELS.keys())

# Alert lifecycle statuses
ALERT_STATUS_NEW = 'NEW'
ALERT_STATUS_ACKNOWLEDGED = 'ACKNOWLEDGED'
ALERT_STATUS_FOLLOW_UP = 'FOLLOW_UP_REQUIRED'
ALERT_STATUS_RESOLVED = 'RESOLVED'
VALID_ALERT_STATUSES = {
    ALERT_STATUS_NEW,
    ALERT_STATUS_ACKNOWLEDGED,
    ALERT_STATUS_FOLLOW_UP,
    ALERT_STATUS_RESOLVED,
}


def log_reminder_job(job_type, status, reminder_event_id=None, details=None):
    """Persists a reminder job/delivery event without crashing the main flow."""
    try:
        entry = ReminderJobLog(
            reminder_event_id=reminder_event_id,
            job_type=str(job_type)[:30],
            status=str(status)[:20],
            details=str(details)[:250] if details else None,
        )
        db.session.add(entry)
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.warning(f"Failed to record ReminderJobLog: {exc}")


def generate_daily_reminder_events(target_date=None, patient_id=None):
    """
    Generates ReminderEvent records from active schedules for target_date.
    Prevents duplicate dose events and logs scheduling errors safely.
    """
    if target_date is None:
        target_date = date.today()

    weekday_int = target_date.weekday()  # 0=Mon ... 6=Sun

    query = Schedule.query.filter_by(is_active=True)
    if patient_id:
        query = query.filter_by(patient_id=patient_id)

    schedules = query.all()
    created_count = 0
    failed_count = 0

    for sched in schedules:
        if sched.start_date and sched.start_date > target_date:
            continue
        if sched.end_date and sched.end_date < target_date:
            continue
        if not sched.is_scheduled_on_day(weekday_int):
            continue

        medicine = db.session.get(Medicine, sched.medicine_id)
        if not medicine or not medicine.is_active:
            continue

        try:
            hour, minute = [int(p) for p in sched.scheduled_time.split(':')]
            dose_time = time(hour=hour, minute=minute)
        except Exception as e:
            failed_count += 1
            logger.error(f"Invalid scheduled_time format '{sched.scheduled_time}' on schedule #{sched.id}: {e}")
            log_reminder_job('DAILY_GENERATE', 'FAILED', details=f"Schedule #{sched.id}: invalid time '{sched.scheduled_time}'")
            continue

        scheduled_dt = datetime.combine(target_date, dose_time)

        # Prevent duplicate dose slots
        existing = ReminderEvent.query.filter_by(
            patient_id=sched.patient_id,
            medicine_name=medicine.name,
            scheduled_date=target_date,
            scheduled_time=sched.scheduled_time
        ).first()
        if existing:
            continue

        event = ReminderEvent(
            schedule_id=sched.id,
            medicine_id=medicine.id,
            patient_id=sched.patient_id,
            medicine_name=medicine.name,
            dosage=medicine.dosage,
            scheduled_date=target_date,
            scheduled_time=sched.scheduled_time,
            scheduled_datetime=scheduled_dt,
            next_reminder_datetime=scheduled_dt,
            status='PENDING',
            snooze_count=0,
            max_snoozes=2,
            escalation_level=0,
            delivery_status='SCHEDULED',
        )
        db.session.add(event)
        created_count += 1

    if created_count > 0:
        try:
            db.session.commit()
            log_reminder_job('DAILY_GENERATE', 'SUCCESS', details=f"Generated {created_count} event(s) for {target_date}")
        except Exception as exc:
            db.session.rollback()
            logger.error(f"Failed committing daily reminder events: {exc}")
            log_reminder_job('DAILY_GENERATE', 'FAILED', details=str(exc)[:200])
            return 0

    return created_count


def process_escalations_and_missed(current_time=None):
    """
    Scans pending reminders:
    - Records job_triggered_at and delivery_status ('JOB_TRIGGERED') without marking TAKEN
    - Escalates at 10, 20 minutes past scheduled time
    - Marks dose as MISSED after 30 minutes without response
    - Generates caregiver MISSED_DOSE alerts once marked MISSED
    - Records failures safely and allows retrying failed events up to 3 times
    """
    if current_time is None:
        current_time = datetime.now()

    pending_events = ReminderEvent.query.filter(
        ReminderEvent.status == 'PENDING',
        ReminderEvent.scheduled_datetime <= current_time
    ).all()

    missed_count = 0
    escalated_count = 0
    failed_count = 0

    for event in pending_events:
        try:
            elapsed_minutes = (current_time - event.scheduled_datetime).total_seconds() / 60.0

            # Respect active snooze window
            if event.snooze_count > 0 and current_time < event.next_reminder_datetime:
                continue

            if event.job_triggered_at is None:
                event.job_triggered_at = current_time
                if event.delivery_status in (None, 'SCHEDULED', 'FAILED'):
                    event.delivery_status = 'JOB_TRIGGERED'

            if elapsed_minutes >= 30.0:
                event.status = 'MISSED'
                event.escalation_level = 3
                event.job_triggered_at = current_time
                event.last_error = None
                missed_count += 1
                db.session.commit()
                send_missed_dose_alerts(event)
                log_reminder_job('ESCALATION', 'SUCCESS', reminder_event_id=event.id, details='Marked MISSED after 30m window')

            elif elapsed_minutes >= 20.0 and event.escalation_level < 2:
                event.escalation_level = 2
                event.next_reminder_datetime = event.scheduled_datetime + timedelta(minutes=20)
                event.job_triggered_at = current_time
                escalated_count += 1
                log_reminder_job('ESCALATION', 'SUCCESS', reminder_event_id=event.id, details='Escalated to level 2 (20m)')

            elif elapsed_minutes >= 10.0 and event.escalation_level < 1:
                event.escalation_level = 1
                event.next_reminder_datetime = event.scheduled_datetime + timedelta(minutes=10)
                event.job_triggered_at = current_time
                escalated_count += 1
                log_reminder_job('ESCALATION', 'SUCCESS', reminder_event_id=event.id, details='Escalated to level 1 (10m)')

        except Exception as exc:
            db.session.rollback()
            failed_count += 1
            try:
                ev = db.session.get(ReminderEvent, event.id)
                if ev and ev.retry_count < 3:
                    ev.retry_count += 1
                    ev.delivery_status = 'FAILED'
                    ev.last_error = str(exc)[:250]
                    db.session.commit()
            except Exception:
                db.session.rollback()
            log_reminder_job('ESCALATION', 'FAILED', reminder_event_id=event.id, details=str(exc)[:200])

    if missed_count > 0 or escalated_count > 0:
        try:
            db.session.commit()
        except Exception as exc:
            db.session.rollback()
            logger.error(f"Error committing reminder escalations: {exc}")

    return {'missed': missed_count, 'escalated': escalated_count, 'failed': failed_count}


def record_dose_delivery_status(event_id, patient_id, status, error_message=None):
    """
    Records verifiable client-side notification/audio attempt status for a dose.
    Never claims a reminder was heard or swallowed.
    Allowed statuses: BROWSER_NOTIFIED, AUDIO_ATTEMPTED, FAILED.
    """
    allowed = {'BROWSER_NOTIFIED', 'AUDIO_ATTEMPTED', 'FAILED'}
    if status not in allowed:
        return False, 'Invalid delivery status.'

    event = ReminderEvent.query.filter_by(id=event_id, patient_id=patient_id).first()
    if not event:
        return False, 'Reminder event not found.'

    event.delivery_status = status
    event.job_triggered_at = event.job_triggered_at or datetime.now()
    if status == 'FAILED':
        event.last_error = (error_message or 'Client delivery failed')[:250]
        event.retry_count = (event.retry_count or 0) + 1
    else:
        event.last_error = None
    db.session.commit()

    log_reminder_job(
        status,
        'FAILED' if status == 'FAILED' else 'SUCCESS',
        reminder_event_id=event.id,
        details=error_message or f"Client reported {status}",
    )
    return True, 'Delivery status recorded.'


def record_dose_response(event_id, patient_id, action, notes=None, missed_reason=None):
    """
    Records a patient's response: 'TAKEN', 'SKIPPED', or 'SNOOZE'.
    Also supports optional structured missed_reason when skipping and decrements
    tracked medicine stock separately when TAKEN.
    Returns (success: bool, message: str)
    """
    event = ReminderEvent.query.filter_by(id=event_id, patient_id=patient_id).first()
    if not event:
        return False, "Reminder event not found."

    if event.status != 'PENDING':
        return False, f"This reminder has already been marked as {event.status}."

    now = datetime.now()

    if action == 'TAKEN':
        event.status = 'TAKEN'
        event.response_time = now
        delay = int((now - event.scheduled_datetime).total_seconds() / 60.0)
        event.response_delay_minutes = max(0, delay)
        event.notes = notes
        db.session.commit()
        decrement_stock_on_taken(event, actor_id=patient_id)
        return True, f"Great job! Marked {event.medicine_name} as TAKEN."

    elif action == 'SKIPPED':
        event.status = 'SKIPPED'
        event.response_time = now
        delay = int((now - event.scheduled_datetime).total_seconds() / 60.0)
        event.response_delay_minutes = max(0, delay)
        clean_reason = missed_reason.strip().upper() if missed_reason else None
        if clean_reason and clean_reason in VALID_MISSED_REASONS:
            event.missed_reason = clean_reason
        event.notes = notes or (MISSED_REASON_LABELS.get(event.missed_reason) if event.missed_reason else "Patient skipped dose")
        db.session.commit()
        return True, f"Noted: {event.medicine_name} was marked as SKIPPED."

    elif action == 'SNOOZE':
        if event.snooze_count >= event.max_snoozes:
            return False, f"Maximum of {event.max_snoozes} snoozes reached for this dose."

        event.snooze_count += 1
        event.next_reminder_datetime = now + timedelta(minutes=10)
        db.session.commit()
        return True, f"Reminder snoozed for 10 minutes ({event.snooze_count}/{event.max_snoozes} used)."

    return False, f"Unknown action '{action}'."


def record_missed_dose_reason(event_id, patient_id, reason_code, notes=None):
    """Allows a patient to optionally record/update why a SKIPPED or MISSED dose happened."""
    event = ReminderEvent.query.filter_by(id=event_id, patient_id=patient_id).first()
    if not event:
        return False, "Dose record not found."
    if event.status not in ('MISSED', 'SKIPPED'):
        return False, "Reasons can only be recorded for missed or skipped doses."

    clean_reason = reason_code.strip().upper() if reason_code else None
    if clean_reason and clean_reason not in VALID_MISSED_REASONS:
        return False, "Please select a valid reason."

    event.missed_reason = clean_reason if clean_reason else None
    if notes is not None:
        clean_notes = notes.strip()[:255]
        event.notes = clean_notes if clean_notes else event.notes
    db.session.commit()
    return True, "Reason saved for this dose record."


def record_caregiver_observation(event_id, caregiver_id, observation):
    """Records a separate caregiver follow-up observation on an authorized patient's dose."""
    event = db.session.get(ReminderEvent, event_id)
    if not event:
        return False, "Dose record not found."

    clean_obs = (observation or '').strip()[:255]
    event.caregiver_observation = clean_obs if clean_obs else None
    db.session.commit()
    return True, "Caregiver observation saved."


def calculate_missed_reason_stats(patient_id, days=30):
    """Returns counts and percentages of patient-reported reasons for MISSED/SKIPPED doses."""
    start_date = date.today() - timedelta(days=days)
    events = ReminderEvent.query.filter(
        ReminderEvent.patient_id == patient_id,
        ReminderEvent.scheduled_date >= start_date,
        ReminderEvent.status.in_(['MISSED', 'SKIPPED'])
    ).all()

    total_non_taken = len(events)
    counts = {}
    unreported = 0
    for ev in events:
        if ev.missed_reason and ev.missed_reason in MISSED_REASON_LABELS:
            counts[ev.missed_reason] = counts.get(ev.missed_reason, 0) + 1
        else:
            unreported += 1

    breakdown = [
        {
            'code': code,
            'label': MISSED_REASON_LABELS[code],
            'count': cnt,
            'pct': round((cnt / total_non_taken) * 100.0, 1) if total_non_taken else 0.0,
        }
        for code, cnt in sorted(counts.items(), key=lambda x: x[1], reverse=True)
    ]

    return {
        'total_non_taken': total_non_taken,
        'reported_count': total_non_taken - unreported,
        'unreported_count': unreported,
        'breakdown': breakdown,
    }


def send_missed_dose_alerts(event):
    """
    Creates MISSED_DOSE alerts for all caregivers linked to the patient.
    Avoids duplicate alerts for the same event.
    """
    caregiver_links = CaregiverPatient.query.filter_by(patient_id=event.patient_id, status='APPROVED').all()
    patient = db.session.get(User, event.patient_id)
    patient_name = patient.full_name if patient else f"Patient #{event.patient_id}"

    for link in caregiver_links:
        existing = Alert.query.filter_by(
            caregiver_id=link.caregiver_id,
            patient_id=event.patient_id,
            reminder_event_id=event.id,
            alert_type='MISSED_DOSE'
        ).first()

        if not existing:
            alert = Alert(
                caregiver_id=link.caregiver_id,
                patient_id=event.patient_id,
                reminder_event_id=event.id,
                alert_type='MISSED_DOSE',
                title=f"Missed Dose: {event.medicine_name}",
                message=(
                    f"{patient_name} did not respond to the {event.scheduled_time} reminder "
                    f"for {event.medicine_name} ({event.dosage}) within the 30-minute window. "
                    f"Please check in with the patient."
                ),
                severity='danger',
                lifecycle_status=ALERT_STATUS_NEW,
                is_read=False,
            )
            db.session.add(alert)
    db.session.commit()


def send_proactive_risk_alert(patient_id, event_id, probability, explanation):
    """
    Creates PROACTIVE_RISK alerts for all approved caregivers linked to the patient
    when ML model predicts high risk (>0.70).
    Avoids duplicates for the same event OR unchanged unresolved HIGH-risk state.
    """
    caregiver_links = CaregiverPatient.query.filter_by(patient_id=patient_id, status='APPROVED').all()
    patient = db.session.get(User, patient_id)
    patient_name = patient.full_name if patient else f"Patient #{patient_id}"
    prob_pct = round(probability * 100, 1)

    created = 0
    for link in caregiver_links:
        # Check exact duplicate for the same reminder event
        if event_id is not None:
            existing_event_alert = Alert.query.filter_by(
                caregiver_id=link.caregiver_id,
                patient_id=patient_id,
                reminder_event_id=event_id,
                alert_type='PROACTIVE_RISK'
            ).first()
            if existing_event_alert:
                continue
        else:
            # Prevent repeated spam for an already-active unresolved PROACTIVE_RISK alert
            unresolved = Alert.query.filter(
                Alert.caregiver_id == link.caregiver_id,
                Alert.patient_id == patient_id,
                Alert.alert_type == 'PROACTIVE_RISK',
                Alert.lifecycle_status.in_([ALERT_STATUS_NEW, ALERT_STATUS_ACKNOWLEDGED, ALERT_STATUS_FOLLOW_UP])
            ).first()
            if unresolved:
                continue

        alert = Alert(
            caregiver_id=link.caregiver_id,
            patient_id=patient_id,
            reminder_event_id=event_id,
            alert_type='PROACTIVE_RISK',
            title=f"High Risk Alert ({prob_pct}%): {patient_name}",
            message=(
                f"ML model estimates a {prob_pct}% probability that {patient_name} may fail to respond "
                f"to the upcoming reminder. {explanation}"
            ),
            severity='high',
            lifecycle_status=ALERT_STATUS_NEW,
            is_read=False,
        )
        db.session.add(alert)
        created += 1

    if created > 0:
        db.session.commit()
    return created


def update_alert_lifecycle(alert_id, caregiver_id, new_status, follow_up_note=None):
    """Transitions a caregiver's alert through NEW -> ACKNOWLEDGED -> FOLLOW_UP_REQUIRED -> RESOLVED."""
    status = (new_status or '').strip().upper()
    if status not in VALID_ALERT_STATUSES:
        return False, "Invalid alert status."

    alert = Alert.query.filter_by(id=alert_id, caregiver_id=caregiver_id).first()
    if not alert:
        return False, "Alert not found."

    now = datetime.utcnow()
    alert.lifecycle_status = status

    if follow_up_note is not None:
        clean_note = follow_up_note.strip()
        if clean_note:
            alert.follow_up_note = clean_note

    if status in (ALERT_STATUS_ACKNOWLEDGED, ALERT_STATUS_FOLLOW_UP, ALERT_STATUS_RESOLVED):
        alert.is_read = True
        alert.read_at = alert.read_at or now
        alert.acknowledged_at = alert.acknowledged_at or now

    if status == ALERT_STATUS_RESOLVED:
        alert.resolved_at = now
    elif status in (ALERT_STATUS_NEW, ALERT_STATUS_ACKNOWLEDGED, ALERT_STATUS_FOLLOW_UP):
        alert.resolved_at = None

    if status == ALERT_STATUS_NEW:
        alert.is_read = False

    db.session.commit()
    return True, f"Alert marked as {status.replace('_', ' ').title()}."


def escalate_unacknowledged_alerts(hours_threshold=4, max_escalations=2, current_time=None):
    """
    Flags alerts that remain in NEW status longer than hours_threshold without spamming duplicates.
    Increments escalation_count on the existing alert record up to max_escalations.
    """
    if current_time is None:
        current_time = datetime.utcnow()

    cutoff = current_time - timedelta(hours=hours_threshold)
    stale_alerts = Alert.query.filter(
        Alert.lifecycle_status == ALERT_STATUS_NEW,
        Alert.created_at <= cutoff,
        Alert.escalation_count < max_escalations
    ).all()

    escalated = 0
    for alert in stale_alerts:
        last_ref = alert.last_escalated_at or alert.created_at
        if last_ref <= cutoff:
            alert.escalation_count = (alert.escalation_count or 0) + 1
            alert.last_escalated_at = current_time
            alert.severity = 'danger'
            escalated += 1

    if escalated > 0:
        db.session.commit()
        log_reminder_job('ALERT_ESCALATION', 'SUCCESS', details=f"Escalated {escalated} unacknowledged alert(s)")
    return escalated


def calculate_patient_adherence(patient_id, days=None):
    """
    Calculates adherence statistics according to project requirements:
    Adherence Percentage = (Number of TAKEN eligible doses / Total eligible scheduled doses) * 100
    Where eligible doses = TAKEN + SKIPPED + MISSED (excluding future/cancelled PENDING).
    Handles zero-denominator cases gracefully without misleading 100% adherence.
    """
    query = ReminderEvent.query.filter_by(patient_id=patient_id)
    if days is not None:
        start_date = date.today() - timedelta(days=days)
        query = query.filter(ReminderEvent.scheduled_date >= start_date)

    events = query.all()

    taken = sum(1 for e in events if e.status == 'TAKEN')
    skipped = sum(1 for e in events if e.status == 'SKIPPED')
    missed = sum(1 for e in events if e.status == 'MISSED')
    pending = sum(1 for e in events if e.status == 'PENDING')

    total_eligible = taken + skipped + missed

    if total_eligible > 0:
        adherence_pct = round((taken / total_eligible) * 100.0, 1)
        has_history = True
    else:
        adherence_pct = 0.0
        has_history = False

    return {
        'adherence_pct': adherence_pct,
        'has_history': has_history,
        'taken': taken,
        'skipped': skipped,
        'missed': missed,
        'pending': pending,
        'total_eligible': total_eligible,
        'total_events': len(events)
    }


def calculate_adherence_trend(patient_id, window_days=7):
    """Compares recent window adherence percentage with the immediately preceding window."""
    today = date.today()
    recent_start = today - timedelta(days=window_days - 1)
    prev_end = recent_start - timedelta(days=1)
    prev_start = prev_end - timedelta(days=window_days - 1)

    recent_events = ReminderEvent.query.filter(
        ReminderEvent.patient_id == patient_id,
        ReminderEvent.scheduled_date >= recent_start,
        ReminderEvent.scheduled_date <= today,
        ReminderEvent.status.in_(['TAKEN', 'SKIPPED', 'MISSED'])
    ).all()

    prev_events = ReminderEvent.query.filter(
        ReminderEvent.patient_id == patient_id,
        ReminderEvent.scheduled_date >= prev_start,
        ReminderEvent.scheduled_date <= prev_end,
        ReminderEvent.status.in_(['TAKEN', 'SKIPPED', 'MISSED'])
    ).all()

    recent_total = len(recent_events)
    prev_total = len(prev_events)
    recent_pct = round((sum(1 for e in recent_events if e.status == 'TAKEN') / recent_total) * 100.0, 1) if recent_total else None
    prev_pct = round((sum(1 for e in prev_events if e.status == 'TAKEN') / prev_total) * 100.0, 1) if prev_total else None

    if recent_pct is None or prev_pct is None:
        return {
            'window_days': window_days,
            'recent_pct': recent_pct,
            'previous_pct': prev_pct,
            'delta_pct': None,
            'direction': 'INSUFFICIENT_HISTORY',
            'recent_total': recent_total,
            'previous_total': prev_total,
        }

    delta = round(recent_pct - prev_pct, 1)
    if delta > 2.0:
        direction = 'IMPROVING'
    elif delta < -2.0:
        direction = 'DECLINING'
    else:
        direction = 'STABLE'

    return {
        'window_days': window_days,
        'recent_pct': recent_pct,
        'previous_pct': prev_pct,
        'delta_pct': delta,
        'direction': direction,
        'recent_total': recent_total,
        'previous_total': prev_total,
    }


# ==========================================
# Medicine Stock & Refill Helpers
# (Kept strictly separate from adherence!)
# ==========================================
def calculate_daily_consumption(medicine):
    """Calculates average expected daily unit consumption from active schedules."""
    active_schedules = medicine.schedules.filter_by(is_active=True).all()
    if not active_schedules:
        return 0.0
    weekly_doses = 0
    for s in active_schedules:
        if s.frequency_type == 'daily':
            weekly_doses += 7
        else:
            days = [d.strip() for d in (s.days_of_week or '').split(',') if d.strip().isdigit()]
            weekly_doses += len(set(days))
    units_per_dose = max(1, medicine.units_per_dose or 1)
    return round((weekly_doses / 7.0) * units_per_dose, 2)


def calculate_medicine_stock_status(medicine):
    """Computes remaining days and stock warning level for a medicine."""
    qty = medicine.stock_quantity
    daily_use = calculate_daily_consumption(medicine)
    threshold_days = medicine.low_stock_threshold if medicine.low_stock_threshold is not None else 5

    if qty is None:
        return {
            'status': 'UNTRACKED',
            'stock_quantity': None,
            'units_per_dose': medicine.units_per_dose or 1,
            'daily_consumption': daily_use,
            'days_remaining': None,
            'threshold_days': threshold_days,
            'is_low': False,
        }

    if qty <= 0:
        return {
            'status': 'OUT',
            'stock_quantity': 0,
            'units_per_dose': medicine.units_per_dose or 1,
            'daily_consumption': daily_use,
            'days_remaining': 0,
            'threshold_days': threshold_days,
            'is_low': True,
        }

    days_remaining = int(qty // daily_use) if daily_use > 0 else None
    is_low = (days_remaining is not None and days_remaining <= threshold_days) or (daily_use == 0 and qty <= threshold_days)

    return {
        'status': 'LOW' if is_low else 'OK',
        'stock_quantity': qty,
        'units_per_dose': medicine.units_per_dose or 1,
        'daily_consumption': daily_use,
        'days_remaining': days_remaining,
        'threshold_days': threshold_days,
        'is_low': is_low,
    }


def record_stock_change(medicine, change_type, quantity_change, actor_id=None, note=None, units_per_dose=None, threshold_days=None):
    """Updates medicine stock quantity safely and logs a StockLog entry."""
    if units_per_dose is not None and units_per_dose >= 1:
        medicine.units_per_dose = int(units_per_dose)
    if threshold_days is not None and threshold_days >= 1:
        medicine.low_stock_threshold = int(threshold_days)

    if change_type == 'INITIAL':
        new_qty = max(0, int(quantity_change))
        delta = new_qty - (medicine.stock_quantity or 0)
    else:
        current = medicine.stock_quantity if medicine.stock_quantity is not None else 0
        new_qty = max(0, current + int(quantity_change))
        delta = new_qty - current

    medicine.stock_quantity = new_qty
    log = StockLog(
        medicine_id=medicine.id,
        patient_id=medicine.patient_id,
        actor_id=actor_id,
        change_type=change_type,
        quantity_change=delta,
        balance_after=new_qty,
        note=(note or '')[:255] if note else None,
    )
    db.session.add(log)
    db.session.commit()
    return new_qty


def decrement_stock_on_taken(event, actor_id=None):
    """Decrements tracked medicine stock when a dose is marked TAKEN."""
    if not event.medicine_id:
        return False
    med = db.session.get(Medicine, event.medicine_id)
    if not med or med.stock_quantity is None:
        return False
    use = max(1, med.units_per_dose or 1)
    if med.stock_quantity <= 0:
        return False
    actual_change = -min(use, med.stock_quantity)
    med.stock_quantity = med.stock_quantity + actual_change
    db.session.add(StockLog(
        medicine_id=med.id,
        patient_id=med.patient_id,
        actor_id=actor_id,
        change_type='DOSE_TAKEN',
        quantity_change=actual_change,
        balance_after=med.stock_quantity,
        note=f"Dose taken: {event.scheduled_date} {event.scheduled_time}",
    ))
    db.session.commit()
    return True


# ==========================================
# Monthly Adherence Calendar Helper
# ==========================================
def build_adherence_calendar(patient_id, year=None, month=None):
    """Builds a real DB-backed monthly adherence calendar grid."""
    today = date.today()
    if year is None or month is None:
        year, month = today.year, today.month
    month = max(1, min(12, int(month)))
    year = max(2020, min(2100, int(year)))

    first_day = date(year, month, 1)
    last_day = date(year, month, py_calendar.monthrange(year, month)[1])

    events = ReminderEvent.query.filter(
        ReminderEvent.patient_id == patient_id,
        ReminderEvent.scheduled_date >= first_day,
        ReminderEvent.scheduled_date <= last_day
    ).order_by(ReminderEvent.scheduled_time.asc()).all()

    by_date = {}
    month_totals = {'taken': 0, 'skipped': 0, 'missed': 0, 'pending': 0}
    for ev in events:
        key = ev.scheduled_date.isoformat()
        by_date.setdefault(key, {'taken': 0, 'skipped': 0, 'missed': 0, 'pending': 0, 'events': []})
        st = ev.status.lower()
        if st in by_date[key]:
            by_date[key][st] += 1
            month_totals[st] += 1
        by_date[key]['events'].append(ev)

    cal = py_calendar.Calendar(firstweekday=0)  # Monday start
    weeks = []
    for week in cal.monthdatescalendar(year, month):
        week_cells = []
        for d in week:
            iso = d.isoformat()
            info = by_date.get(iso, {'taken': 0, 'skipped': 0, 'missed': 0, 'pending': 0, 'events': []})
            total = info['taken'] + info['skipped'] + info['missed'] + info['pending']
            if total == 0:
                day_state = 'empty'
            elif info['missed'] > 0:
                day_state = 'missed'
            elif info['skipped'] > 0 and info['taken'] == 0:
                day_state = 'skipped'
            elif info['pending'] > 0 and info['taken'] == 0:
                day_state = 'pending'
            elif info['skipped'] > 0 or info['pending'] > 0:
                day_state = 'partial'
            else:
                day_state = 'complete'
            week_cells.append({
                'date': d,
                'iso': iso,
                'in_month': d.month == month,
                'is_today': d == today,
                'taken': info['taken'],
                'skipped': info['skipped'],
                'missed': info['missed'],
                'pending': info['pending'],
                'total': total,
                'state': day_state,
            })
        weeks.append(week_cells)

    # Prev / Next month
    prev_month = month - 1 if month > 1 else 12
    prev_year = year if month > 1 else year - 1
    next_month = month + 1 if month < 12 else 1
    next_year = year if month < 12 else year + 1

    eligible = month_totals['taken'] + month_totals['skipped'] + month_totals['missed']
    month_pct = round((month_totals['taken'] / eligible) * 100.0, 1) if eligible > 0 else 0.0

    return {
        'year': year,
        'month': month,
        'month_name': py_calendar.month_name[month],
        'prev_year': prev_year,
        'prev_month': prev_month,
        'next_year': next_year,
        'next_month': next_month,
        'weeks': weeks,
        'by_date': by_date,
        'totals': month_totals,
        'eligible': eligible,
        'adherence_pct': month_pct,
    }


# ==========================================
# Caregiver Daily & Monthly Patient Summary
# ==========================================
def build_caregiver_patient_summary(patient_id, caregiver_id, target_date=None, year=None, month=None):
    """Builds accurate daily and monthly adherence summaries for an authorized caregiver."""
    if target_date is None:
        target_date = date.today()
    if year is None or month is None:
        year, month = target_date.year, target_date.month

    daily_events = ReminderEvent.query.filter_by(
        patient_id=patient_id, scheduled_date=target_date
    ).order_by(ReminderEvent.scheduled_time.asc()).all()

    daily_taken = sum(1 for e in daily_events if e.status == 'TAKEN')
    daily_skipped = sum(1 for e in daily_events if e.status == 'SKIPPED')
    daily_missed = sum(1 for e in daily_events if e.status == 'MISSED')
    daily_pending = sum(1 for e in daily_events if e.status == 'PENDING')
    daily_eligible = daily_taken + daily_skipped + daily_missed
    daily_pct = round((daily_taken / daily_eligible) * 100.0, 1) if daily_eligible > 0 else None

    first_day = date(year, month, 1)
    last_day = date(year, month, py_calendar.monthrange(year, month)[1])
    monthly_events = ReminderEvent.query.filter(
        ReminderEvent.patient_id == patient_id,
        ReminderEvent.scheduled_date >= first_day,
        ReminderEvent.scheduled_date <= last_day
    ).all()
    m_taken = sum(1 for e in monthly_events if e.status == 'TAKEN')
    m_skipped = sum(1 for e in monthly_events if e.status == 'SKIPPED')
    m_missed = sum(1 for e in monthly_events if e.status == 'MISSED')
    m_pending = sum(1 for e in monthly_events if e.status == 'PENDING')
    m_eligible = m_taken + m_skipped + m_missed
    m_pct = round((m_taken / m_eligible) * 100.0, 1) if m_eligible > 0 else None

    latest_pred = Prediction.query.filter_by(patient_id=patient_id).order_by(Prediction.created_at.desc()).first()
    unacked_alerts = Alert.query.filter_by(
        caregiver_id=caregiver_id,
        patient_id=patient_id,
        lifecycle_status=ALERT_STATUS_NEW
    ).count()
    unresolved_alerts = Alert.query.filter(
        Alert.caregiver_id == caregiver_id,
        Alert.patient_id == patient_id,
        Alert.lifecycle_status != ALERT_STATUS_RESOLVED
    ).count()

    upcoming_schedule = Schedule.query.filter_by(
        patient_id=patient_id, is_active=True
    ).order_by(Schedule.scheduled_time.asc()).all()

    return {
        'target_date': target_date,
        'year': year,
        'month': month,
        'month_name': py_calendar.month_name[month],
        'daily': {
            'total': len(daily_events),
            'taken': daily_taken,
            'skipped': daily_skipped,
            'missed': daily_missed,
            'pending': daily_pending,
            'eligible': daily_eligible,
            'adherence_pct': daily_pct,
            'events': daily_events,
        },
        'monthly': {
            'total': len(monthly_events),
            'taken': m_taken,
            'skipped': m_skipped,
            'missed': m_missed,
            'pending': m_pending,
            'eligible': m_eligible,
            'adherence_pct': m_pct,
        },
        'latest_pred': latest_pred,
        'unacked_alerts': unacked_alerts,
        'unresolved_alerts': unresolved_alerts,
        'upcoming_schedule': upcoming_schedule,
    }

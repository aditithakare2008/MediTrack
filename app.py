import os
import io
import csv
from datetime import datetime, date, timedelta
from flask import (
    Flask, render_template, redirect, url_for, flash, request,
    jsonify, Response, abort
)
from flask_login import LoginManager, current_user, login_required
from apscheduler.schedulers.background import BackgroundScheduler
from werkzeug.security import generate_password_hash

from config import config_by_name
from models import (
    db, User, CaregiverPatient, Medicine, Schedule, ReminderEvent,
    Prediction, Alert, Message, StockLog, ReminderJobLog, AuditLog
)
from auth import (
    auth_bp, patient_required, caregiver_required, admin_required,
    verify_caregiver_patient_access
)
from security import generate_csrf_token, validate_csrf, log_audit
from reminders import (
    MISSED_REASONS, MISSED_REASON_LABELS,
    ALERT_STATUS_NEW, ALERT_STATUS_ACKNOWLEDGED, ALERT_STATUS_FOLLOW_UP, ALERT_STATUS_RESOLVED,
    generate_daily_reminder_events, process_escalations_and_missed,
    record_dose_response, record_dose_delivery_status,
    record_missed_dose_reason, record_caregiver_observation,
    calculate_missed_reason_stats, calculate_patient_adherence,
    calculate_adherence_trend, update_alert_lifecycle,
    escalate_unacknowledged_alerts, calculate_medicine_stock_status,
    record_stock_change, build_adherence_calendar,
    build_caregiver_patient_summary, log_reminder_job
)
from ml_model import predict_missed_risk, get_model_metrics, get_patient_risk_trend
from train_model import train_and_evaluate

scheduler = None

def create_app(config_name=None):
    if config_name is None:
        config_name = os.environ.get('FLASK_ENV', 'development')
        
    app = Flask(__name__)
    app.config.from_object(config_by_name.get(config_name, config_by_name['default']))
    
    # Initialize SQLAlchemy
    db.init_app(app)
    
    # Initialize Flask-Login
    login_manager = LoginManager()
    login_manager.login_view = 'auth.login'
    login_manager.login_message = 'Please log in to access this page.'
    login_manager.login_message_category = 'warning'
    login_manager.init_app(app)
    
    @login_manager.user_loader
    def load_user(user_id):
        return db.session.get(User, int(user_id))
        
    # Register Authentication Blueprint
    app.register_blueprint(auth_bp, url_prefix='/auth')

    # Enforce session-backed CSRF protection on state-changing requests
    @app.before_request
    def csrf_protect():
        validate_csrf()

    # Inject global navigation variables & helpers into templates
    @app.context_processor
    def inject_global_data():
        unread_alerts_count = 0
        pending_reminders_count = 0
        if current_user.is_authenticated:
            if current_user.is_caregiver:
                unread_alerts_count = Alert.query.filter(
                    Alert.caregiver_id == current_user.id,
                    Alert.lifecycle_status == ALERT_STATUS_NEW
                ).count()
            elif current_user.is_patient:
                today = date.today()
                pending_reminders_count = ReminderEvent.query.filter_by(
                    patient_id=current_user.id, scheduled_date=today, status='PENDING'
                ).count()
        return dict(
            unread_alerts_count=unread_alerts_count,
            pending_reminders_count=pending_reminders_count,
            now=datetime.now(),
            csrf_token=generate_csrf_token,
            missed_reasons=MISSED_REASONS,
            missed_reason_labels=MISSED_REASON_LABELS,
        )
        
    # ==========================================
    # Public & Common Routes
    # ==========================================
    @app.route('/')
    def index():
        if current_user.is_authenticated:
            if current_user.is_patient:
                return redirect(url_for('patient_dashboard'))
            elif current_user.is_caregiver:
                return redirect(url_for('caregiver_dashboard'))
            elif current_user.is_admin:
                return redirect(url_for('admin_dashboard'))
        return render_template('index.html')

    # ==========================================
    # Patient Routes
    # ==========================================

    


    
    @app.route('/patient/dashboard')
    @patient_required
    def patient_dashboard():
        today = date.today()
        # Ensure patient has a stable patient code
        if not current_user.patient_code:
            from models import generate_patient_code
            while True:
                code = generate_patient_code()
                if not User.query.filter_by(patient_code=code).first():
                    current_user.patient_code = code
                    db.session.commit()
                    break

        # Scan for escalations and generate today's doses
        process_escalations_and_missed()
        generate_daily_reminder_events(target_date=today, patient_id=current_user.id)

        # Today's scheduled doses
        today_reminders = ReminderEvent.query.filter_by(
            patient_id=current_user.id,
            scheduled_date=today
        ).order_by(ReminderEvent.scheduled_time.asc()).all()

        # All prescribed medicines for this patient
        prescribed_medicines = Medicine.query.filter_by(
            patient_id=current_user.id, is_active=True
        ).order_by(Medicine.name.asc()).all()

        # Active schedules for this patient
        active_schedules = Schedule.query.filter_by(
            patient_id=current_user.id, is_active=True
        ).order_by(Schedule.scheduled_time.asc()).all()

        # Pending connection requests from caregivers awaiting this patient's approval
        pending_requests = CaregiverPatient.query.filter_by(
            patient_id=current_user.id, status='PENDING'
        ).order_by(CaregiverPatient.created_at.desc()).all()

        # Approved linked caregivers
        approved_links = CaregiverPatient.query.filter_by(
            patient_id=current_user.id, status='APPROVED'
        ).order_by(CaregiverPatient.created_at.desc()).all()

        # Adherence metrics & trend comparison
        overall_stats = calculate_patient_adherence(current_user.id)
        seven_day_stats = calculate_patient_adherence(current_user.id, days=7)
        adherence_trend = calculate_adherence_trend(current_user.id, window_days=7)

        # AI risk summary & trend (reads existing DB predictions only; never retrains on load)
        risk_trend = get_patient_risk_trend(current_user.id, limit=5)

        # Low stock warnings (separate from adherence)
        low_stock_items = []
        for med in prescribed_medicines:
            st = calculate_medicine_stock_status(med)
            if st['is_low']:
                low_stock_items.append({'medicine': med, 'stock': st})

        # Active upcoming reminders (today, pending)
        upcoming_pending = [r for r in today_reminders if r.status == 'PENDING']

        # Recent completed / skipped / missed dose activity (last 8 events)
        recent_activity = ReminderEvent.query.filter(
            ReminderEvent.patient_id == current_user.id,
            ReminderEvent.status != 'PENDING'
        ).order_by(
            ReminderEvent.scheduled_date.desc(),
            ReminderEvent.scheduled_time.desc()
        ).limit(8).all()

        return render_template(
            'patient_dashboard.html',
            today_reminders=today_reminders,
            upcoming_pending=upcoming_pending,
            recent_activity=recent_activity,
            prescribed_medicines=prescribed_medicines,
            active_schedules=active_schedules,
            pending_requests=pending_requests,
            approved_links=approved_links,
            overall_stats=overall_stats,
            seven_day_stats=seven_day_stats,
            adherence_trend=adherence_trend,
            risk_trend=risk_trend,
            low_stock_items=low_stock_items,
            today=today
        )

    @app.route('/patient/preferences', methods=['POST'])
    @patient_required
    def patient_update_preferences():
        """Persist centralized sound and voice reminder preferences per patient."""
        data = request.get_json(silent=True) or request.form
        sound_val = data.get('sound_enabled')
        voice_val = data.get('voice_enabled')

        if sound_val is not None:
            current_user.reminder_sound_enabled = str(sound_val).lower() in ('true', '1', 'on', 'yes')
        if voice_val is not None:
            current_user.reminder_voice_enabled = str(voice_val).lower() in ('true', '1', 'on', 'yes')

        db.session.commit()
        log_audit(
            'REMINDER_PREFERENCES_UPDATED',
            target_type='user',
            target_id=current_user.id,
            details=f"sound={current_user.reminder_sound_enabled}, voice={current_user.reminder_voice_enabled}",
        )
        return jsonify({
            'ok': True,
            'sound_enabled': current_user.reminder_sound_enabled,
            'voice_enabled': current_user.reminder_voice_enabled,
        })

    @app.route('/patient/reminders/delivery-status', methods=['POST'])
    @patient_required
    def patient_reminder_delivery_status():
        """Records verifiable client-side notification/audio attempt status."""
        data = request.get_json(silent=True) or request.form
        event_id = data.get('event_id')
        status = (data.get('status') or '').strip().upper()
        error_msg = data.get('error')
        try:
            event_id = int(event_id)
        except (TypeError, ValueError):
            return jsonify({'ok': False, 'message': 'Invalid event_id'}), 400
        ok, msg = record_dose_delivery_status(event_id, current_user.id, status, error_msg)
        return jsonify({'ok': ok, 'message': msg}), (200 if ok else 400)

    @app.route('/patient/connection-request/<int:link_id>/approve', methods=['POST'])
    @patient_required
    def approve_connection_request(link_id):
        link = CaregiverPatient.query.filter_by(id=link_id, patient_id=current_user.id).first_or_404()
        link.status = 'APPROVED'
        link.updated_at = datetime.utcnow()
        db.session.commit()
        log_audit('CAREGIVER_LINK_APPROVED', target_type='caregiver_patient', target_id=link.id, details=f"caregiver_id={link.caregiver_id}")
        flash(f"Connection request approved! Caregiver {link.caregiver.full_name} can now monitor your schedule.", 'success')
        return redirect(url_for('patient_dashboard'))

    @app.route('/patient/connection-request/<int:link_id>/reject', methods=['POST'])
    @patient_required
    def reject_connection_request(link_id):
        link = CaregiverPatient.query.filter_by(id=link_id, patient_id=current_user.id).first_or_404()
        caregiver_name = link.caregiver.full_name
        link.status = 'REJECTED'
        link.updated_at = datetime.utcnow()
        db.session.commit()
        log_audit('CAREGIVER_LINK_REJECTED', target_type='caregiver_patient', target_id=link.id, details=f"caregiver_id={link.caregiver_id}")
        flash(f"Connection request from {caregiver_name} has been rejected.", 'info')
        return redirect(url_for('patient_dashboard'))

    @app.route('/patient/connection-request/<int:link_id>/revoke', methods=['POST'])
    @patient_required
    def revoke_caregiver_access(link_id):
        link = CaregiverPatient.query.filter_by(id=link_id, patient_id=current_user.id).first_or_404()
        caregiver_name = link.caregiver.full_name
        link.status = 'REVOKED'
        link.updated_at = datetime.utcnow()
        db.session.commit()
        log_audit('CAREGIVER_LINK_REVOKED', target_type='caregiver_patient', target_id=link.id, details=f"caregiver_id={link.caregiver_id}")
        flash(f"Access revoked for {caregiver_name}. They can no longer view your health records.", 'warning')
        return redirect(url_for('patient_dashboard'))

    @app.route('/patient/reminders/poll')
    @patient_required
    def patient_reminders_poll():
        """JSON endpoint for client-side polling of due reminder events.
        Returns a list of pending reminders that are due now (or after snooze).
        """
        from datetime import datetime, date
        now = datetime.now()
        # Update escalations so next_reminder_datetime is current
        process_escalations_and_missed(current_time=now)
        # Fetch due pending events for today (respecting scheduled time and snooze delay)
        due_events = ReminderEvent.query.filter(
            ReminderEvent.patient_id == current_user.id,
            ReminderEvent.status == 'PENDING',
            ReminderEvent.scheduled_date == date.today(),
            ReminderEvent.next_reminder_datetime <= now
        ).all()
        result = []
        for ev in due_events:
            result.append({
                "id": ev.id,
                "medicine_name": ev.medicine_name,
                "dosage": ev.dosage,
                "scheduled_time": ev.scheduled_time,
                "snooze_count": ev.snooze_count,
                "next_reminder_iso": ev.next_reminder_datetime.isoformat() if ev.next_reminder_datetime else None,
                "message": f"Dose {ev.medicine_name} ({ev.dosage}) is due now."
            })
        return jsonify(result)

    @app.route('/patient/reminders')
    @patient_required
    def patient_reminders():
        today = date.today()
        # Scan and escalate before showing
        process_escalations_and_missed()
        generate_daily_reminder_events(target_date=today, patient_id=current_user.id)
        
        reminders = ReminderEvent.query.filter_by(
            patient_id=current_user.id,
            scheduled_date=today
        ).order_by(ReminderEvent.scheduled_time.asc()).all()
        
        return render_template('reminders.html', reminders=reminders, today=today)

    @app.route('/patient/reminder/<int:event_id>/<action>', methods=['POST'])
    @patient_required
    def patient_reminder_action(event_id, action):
        action = action.upper()
        if action not in ['TAKEN', 'SKIPPED', 'SNOOZE']:
            flash('Invalid reminder action.', 'danger')
            return redirect(url_for('patient_reminders'))
            
        notes = request.form.get('notes', '').strip()
        missed_reason = request.form.get('missed_reason', '').strip()
        success, message = record_dose_response(
            event_id=event_id,
            patient_id=current_user.id,
            action=action,
            notes=notes if notes else None,
            missed_reason=missed_reason if missed_reason else None
        )

        if success:
            log_audit('DOSE_RESPONSE', target_type='reminder_event', target_id=event_id, details=f"action={action}")
            flash(message, 'success')
        else:
            flash(message, 'warning')
            
        # Optional return to dashboard if initiated from there
        from_dashboard = request.form.get('from_dashboard')
        if from_dashboard:
            return redirect(url_for('patient_dashboard'))
        return redirect(url_for('patient_reminders'))

    @app.route('/patient/reminder/<int:event_id>/reason', methods=['POST'])
    @patient_required
    def patient_update_missed_reason(event_id):
        reason = request.form.get('missed_reason', '').strip()
        notes = request.form.get('notes')
        ok, msg = record_missed_dose_reason(event_id, current_user.id, reason, notes=notes)
        if ok:
            log_audit('MISSED_REASON_UPDATED', target_type='reminder_event', target_id=event_id, details=f"reason={reason or 'CLEARED'}")
        flash(msg, 'success' if ok else 'warning')
        next_target = request.form.get('return_to', 'history')
        if next_target == 'reminders':
            return redirect(url_for('patient_reminders'))
        if next_target == 'dashboard':
            return redirect(url_for('patient_dashboard'))
        return redirect(url_for('patient_history'))

    @app.route('/patient/calendar')
    @patient_required
    def patient_calendar():
        today = date.today()
        year = request.args.get('year', default=today.year, type=int)
        month = request.args.get('month', default=today.month, type=int)
        selected_day = request.args.get('day', default=today.isoformat(), type=str)
        cal = build_adherence_calendar(current_user.id, year=year, month=month)
        selected_info = cal['by_date'].get(selected_day)
        return render_template(
            'calendar.html',
            cal=cal,
            selected_day=selected_day,
            selected_info=selected_info,
            patient=current_user,
            is_caregiver_view=False,
        )

    @app.route('/patient/stock')
    @patient_required
    def patient_stock():
        medicines = Medicine.query.filter_by(patient_id=current_user.id, is_active=True).order_by(Medicine.name.asc()).all()
        stock_items = [{'medicine': m, 'stock': calculate_medicine_stock_status(m)} for m in medicines]
        stock_logs = StockLog.query.filter_by(patient_id=current_user.id).order_by(StockLog.created_at.desc()).limit(30).all()
        return render_template('stock.html', stock_items=stock_items, stock_logs=stock_logs, patient=current_user)

    @app.route('/patient/medicine/<int:medicine_id>/stock', methods=['POST'])
    @patient_required
    def patient_update_stock(medicine_id):
        med = Medicine.query.filter_by(id=medicine_id, patient_id=current_user.id).first_or_404()
        action = request.form.get('action', 'refill').strip().lower()
        note = request.form.get('note', '').strip()
        try:
            qty = int(request.form.get('quantity', '0'))
            units = request.form.get('units_per_dose')
            units_int = int(units) if units and units.isdigit() else None
            thresh = request.form.get('low_stock_threshold')
            thresh_int = int(thresh) if thresh and thresh.isdigit() else None
        except ValueError:
            flash('Please enter valid whole numbers for quantity and threshold.', 'danger')
            return redirect(url_for('patient_stock'))

        if qty < 0 and action != 'adjust':
            flash('Quantity cannot be negative.', 'warning')
            return redirect(url_for('patient_stock'))

        change_map = {'set': 'INITIAL', 'refill': 'REFILL', 'adjust': 'ADJUSTMENT'}
        change_type = change_map.get(action, 'REFILL')
        if change_type == 'REFILL' and qty == 0:
            flash('Refill quantity must be greater than zero.', 'warning')
            return redirect(url_for('patient_stock'))

        new_qty = record_stock_change(
            med, change_type, qty, actor_id=current_user.id,
            note=note or f"{change_type.title()} recorded by patient",
            units_per_dose=units_int, threshold_days=thresh_int
        )
        log_audit('STOCK_UPDATED', target_type='medicine', target_id=med.id, details=f"type={change_type}, new_qty={new_qty}")
        flash(f"Stock updated for {med.name}: {new_qty} unit(s) remaining.", 'success')
        return redirect(url_for('patient_stock'))

    @app.route('/patient/history')
    @patient_required
    def patient_history():
        status_filter = request.args.get('status', '').strip().upper()
        days_filter = request.args.get('days', '30')
        
        query = ReminderEvent.query.filter_by(patient_id=current_user.id)
        
        if days_filter and days_filter.isdigit():
            days_count = int(days_filter)
            start_date = date.today() - timedelta(days=days_count)
            query = query.filter(ReminderEvent.scheduled_date >= start_date)
        else:
            days_count = 30
            
        if status_filter and status_filter in ['TAKEN', 'SKIPPED', 'MISSED', 'PENDING']:
            query = query.filter(ReminderEvent.status == status_filter)
            
        events = query.order_by(
            ReminderEvent.scheduled_date.desc(),
            ReminderEvent.scheduled_time.desc()
        ).all()
        
        stats = calculate_patient_adherence(current_user.id, days=days_count)
        reason_stats = calculate_missed_reason_stats(current_user.id, days=days_count)
        
        return render_template(
            'history.html',
            events=events,
            stats=stats,
            reason_stats=reason_stats,
            status_filter=status_filter,
            days_filter=days_count
        )

    # ==========================================
    # Caregiver Routes
    # ==========================================
    @app.route('/caregiver/dashboard')
    @caregiver_required
    def caregiver_dashboard():
        today = date.today()
        # Approved patients only
        linked_patients = current_user.get_linked_patients()
        
        # Pending sent requests
        sent_requests = current_user.get_sent_caregiver_requests()

        total_approved_patients = len(linked_patients)
        total_today_doses = 0
        total_today_taken = 0
        total_today_missed = 0
        high_risk_patients_count = 0

        patient_summaries = []
        for p in linked_patients:
            # Ensure today's reminders are generated for linked patient
            generate_daily_reminder_events(target_date=today, patient_id=p.id)
            
            # Today's events for this patient
            today_events = ReminderEvent.query.filter_by(
                patient_id=p.id, scheduled_date=today
            ).all()

            patient_today_count = len(today_events)
            patient_today_taken = sum(1 for e in today_events if e.status == 'TAKEN')
            patient_today_missed = sum(1 for e in today_events if e.status == 'MISSED')
            patient_pending_count = sum(1 for e in today_events if e.status == 'PENDING')

            total_today_doses += patient_today_count
            total_today_taken += patient_today_taken
            total_today_missed += patient_today_missed

            adherence = calculate_patient_adherence(p.id, days=7)
            adherence_trend = calculate_adherence_trend(p.id, window_days=7)
            risk_trend = get_patient_risk_trend(p.id, limit=5)
            latest_pred = risk_trend['current']
            if latest_pred and latest_pred.risk_level == 'HIGH':
                high_risk_patients_count += 1

            unacked_for_patient = Alert.query.filter_by(
                caregiver_id=current_user.id,
                patient_id=p.id,
                lifecycle_status=ALERT_STATUS_NEW
            ).count()

            missed_count_week = ReminderEvent.query.filter(
                ReminderEvent.patient_id == p.id,
                ReminderEvent.scheduled_date >= today - timedelta(days=7),
                ReminderEvent.status == 'MISSED'
            ).count()

            active_meds = Medicine.query.filter_by(patient_id=p.id, is_active=True).all()
            active_scheds = Schedule.query.filter_by(patient_id=p.id, is_active=True).all()
            low_stock_count = sum(1 for m in active_meds if calculate_medicine_stock_status(m)['is_low'])

            patient_summaries.append({
                'patient': p,
                'adherence': adherence,
                'adherence_trend': adherence_trend,
                'risk_trend': risk_trend,
                'latest_pred': latest_pred,
                'today_events': today_events,
                'patient_today_count': patient_today_count,
                'patient_today_taken': patient_today_taken,
                'patient_today_missed': patient_today_missed,
                'pending_count': patient_pending_count,
                'unacked_alerts_count': unacked_for_patient,
                'low_stock_count': low_stock_count,
                'missed_count_week': missed_count_week,
                'active_meds_count': len(active_meds),
                'active_scheds_count': len(active_scheds)
            })

        summary_stats = {
            'approved_patients': total_approved_patients,
            'today_doses': total_today_doses,
            'today_taken': total_today_taken,
            'today_missed': total_today_missed,
            'high_risk_count': high_risk_patients_count
        }

        # Unresolved alerts separated cleanly from recent history
        unresolved_alerts = Alert.query.filter(
            Alert.caregiver_id == current_user.id,
            Alert.lifecycle_status != ALERT_STATUS_RESOLVED
        ).order_by(Alert.created_at.desc()).limit(10).all()

        # Recent alerts for this caregiver
        recent_alerts = Alert.query.filter_by(caregiver_id=current_user.id).order_by(
            Alert.created_at.desc()
        ).limit(5).all()

        total_patients_count = len(patient_summaries)
        return render_template(
            'caregiver_dashboard.html',
            summary_stats=summary_stats,
            patient_summaries=patient_summaries,
            sent_requests=sent_requests,
            unresolved_alerts=unresolved_alerts,
            recent_alerts=recent_alerts,
            today=today,
            total_patients_count=total_patients_count,
            total_today_doses=total_today_doses,
            total_today_taken=total_today_taken,
            total_today_missed=total_today_missed,
            high_risk_patients_count=high_risk_patients_count
        )

    @app.route('/caregiver/link-patient', methods=['POST'])
    @caregiver_required
    def caregiver_link_patient():
        patient_code = request.form.get('patient_code', '').strip().upper()
        relationship = request.form.get('relationship', 'Caregiver').strip()
        
        if not patient_code:
            flash('Please enter a valid Patient Code.', 'warning')
            return redirect(url_for('caregiver_dashboard'))
            
        patient = User.query.filter_by(patient_code=patient_code, role='patient').first()
        if not patient:
            flash(f"No patient found with code '{patient_code}'. Please verify the code with the patient.", 'danger')
            return redirect(url_for('caregiver_dashboard'))
            
        # Check if already linked or request exists
        existing_link = CaregiverPatient.query.filter_by(
            caregiver_id=current_user.id, patient_id=patient.id
        ).first()
        
        if existing_link:
            if existing_link.status == 'APPROVED':
                flash(f"Patient {patient.full_name} ({patient_code}) is already approved and linked to your account.", 'info')
                return redirect(url_for('caregiver_dashboard'))
            elif existing_link.status == 'PENDING':
                flash(f"A connection request is already pending approval by {patient.full_name}.", 'warning')
                return redirect(url_for('caregiver_dashboard'))
            else: # REJECTED or REVOKED
                existing_link.status = 'PENDING'
                existing_link.relationship = relationship if relationship else 'Caregiver'
                existing_link.updated_at = datetime.utcnow()
                db.session.commit()
                flash(f"Connection request re-sent to {patient.full_name} ({patient_code}). Waiting for patient approval.", 'success')
                return redirect(url_for('caregiver_dashboard'))
                
        link = CaregiverPatient(
            caregiver_id=current_user.id,
            patient_id=patient.id,
            relationship=relationship if relationship else 'Caregiver',
            status='PENDING'
        )
        db.session.add(link)
        db.session.commit()
        
        flash(f"Connection request sent to {patient.full_name} ({patient_code})! You will gain access once the patient approves.", 'success')
        return redirect(url_for('caregiver_dashboard'))

    @app.route('/caregiver/patient/<int:patient_id>')
    @caregiver_required
    def caregiver_patient_details(patient_id):
        if not verify_caregiver_patient_access(current_user.id, patient_id):
            flash('Unauthorized: You do not have permission to view this patient', 'danger')
            return redirect(url_for('caregiver_dashboard'))
            
        patient = User.query.get_or_404(patient_id)
        medicines = Medicine.query.filter_by(patient_id=patient.id).order_by(Medicine.name.asc()).all()
        schedules = Schedule.query.filter_by(patient_id=patient.id).order_by(Schedule.scheduled_time.asc()).all()
        
        # Ensure today's reminders are generated and fetch today's events
        generate_daily_reminder_events(target_date=date.today(), patient_id=patient.id)
        today_events = ReminderEvent.query.filter_by(
            patient_id=patient.id, scheduled_date=date.today()
        ).order_by(ReminderEvent.scheduled_time.asc()).all()

        adherence_7d = calculate_patient_adherence(patient.id, days=7)
        adherence_overall = calculate_patient_adherence(patient.id)
        adherence_trend = calculate_adherence_trend(patient.id, window_days=7)
        reason_stats = calculate_missed_reason_stats(patient.id, days=30)

        # ML Risk history & trend
        risk_trend = get_patient_risk_trend(patient.id, limit=10)
        latest_prediction = risk_trend['current']

        # Medicine stock statuses
        stock_items = [{'medicine': m, 'stock': calculate_medicine_stock_status(m)} for m in medicines if m.is_active]

        # Recent 10 dose events
        recent_events = ReminderEvent.query.filter_by(patient_id=patient.id).order_by(
            ReminderEvent.scheduled_date.desc(),
            ReminderEvent.scheduled_time.desc()
        ).limit(10).all()

        # Recent alerts for this patient
        alerts = Alert.query.filter_by(
            caregiver_id=current_user.id, patient_id=patient.id
        ).order_by(Alert.created_at.desc()).limit(10).all()

        return render_template(
            'patient_details.html',
            patient=patient,
            medicines=medicines,
            schedules=schedules,
            today_events=today_events,
            adherence_7d=adherence_7d,
            adherence_overall=adherence_overall,
            adherence_trend=adherence_trend,
            reason_stats=reason_stats,
            risk_trend=risk_trend,
            latest_prediction=latest_prediction,
            stock_items=stock_items,
            recent_events=recent_events,
            alerts=alerts,
            today=date.today()
        )

    @app.route('/caregiver/patient/<int:patient_id>/calendar')
    @caregiver_required
    def caregiver_patient_calendar(patient_id):
        if not verify_caregiver_patient_access(current_user.id, patient_id):
            flash('Unauthorized: You do not have permission to view this patient', 'danger')
            return redirect(url_for('caregiver_dashboard'))
        patient = User.query.get_or_404(patient_id)
        today = date.today()
        year = request.args.get('year', default=today.year, type=int)
        month = request.args.get('month', default=today.month, type=int)
        selected_day = request.args.get('day', default=today.isoformat(), type=str)
        cal = build_adherence_calendar(patient.id, year=year, month=month)
        selected_info = cal['by_date'].get(selected_day)
        return render_template(
            'calendar.html',
            cal=cal,
            selected_day=selected_day,
            selected_info=selected_info,
            patient=patient,
            is_caregiver_view=True,
        )

    @app.route('/caregiver/patient/<int:patient_id>/summary')
    @caregiver_required
    def caregiver_patient_summary(patient_id):
        if not verify_caregiver_patient_access(current_user.id, patient_id):
            flash('Unauthorized: You do not have permission to view this patient', 'danger')
            return redirect(url_for('caregiver_dashboard'))
        patient = User.query.get_or_404(patient_id)
        today = date.today()
        date_str = request.args.get('date', '').strip()
        target_date = today
        if date_str:
            try:
                target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
            except ValueError:
                target_date = today
        year = request.args.get('year', default=target_date.year, type=int)
        month = request.args.get('month', default=target_date.month, type=int)
        summary = build_caregiver_patient_summary(patient.id, current_user.id, target_date=target_date, year=year, month=month)
        reason_stats = calculate_missed_reason_stats(patient.id, days=30)
        return render_template(
            'caregiver_summary.html',
            patient=patient,
            summary=summary,
            reason_stats=reason_stats,
        )

    @app.route('/caregiver/reminder/<int:event_id>/observation', methods=['POST'])
    @caregiver_required
    def caregiver_add_observation(event_id):
        event = ReminderEvent.query.get_or_404(event_id)
        if not verify_caregiver_patient_access(current_user.id, event.patient_id):
            abort(403)
        obs = request.form.get('observation', '').strip()
        ok, msg = record_caregiver_observation(event.id, current_user.id, obs)
        if ok:
            log_audit('CAREGIVER_OBSERVATION_SAVED', target_type='reminder_event', target_id=event.id, details=f"patient_id={event.patient_id}")
        flash(msg, 'success' if ok else 'warning')
        return redirect(url_for('caregiver_patient_details', patient_id=event.patient_id))

    @app.route('/caregiver/medicine/<int:medicine_id>/stock', methods=['POST'])
    @caregiver_required
    def caregiver_update_stock(medicine_id):
        med = Medicine.query.get_or_404(medicine_id)
        if not verify_caregiver_patient_access(current_user.id, med.patient_id):
            abort(403)
        action = request.form.get('action', 'refill').strip().lower()
        note = request.form.get('note', '').strip()
        try:
            qty = int(request.form.get('quantity', '0'))
            units = request.form.get('units_per_dose')
            units_int = int(units) if units and units.isdigit() else None
            thresh = request.form.get('low_stock_threshold')
            thresh_int = int(thresh) if thresh and thresh.isdigit() else None
        except ValueError:
            flash('Please enter valid whole numbers for stock.', 'danger')
            return redirect(url_for('caregiver_patient_details', patient_id=med.patient_id))

        if qty < 0 and action != 'adjust':
            flash('Quantity cannot be negative.', 'warning')
            return redirect(url_for('caregiver_patient_details', patient_id=med.patient_id))

        change_map = {'set': 'INITIAL', 'refill': 'REFILL', 'adjust': 'ADJUSTMENT'}
        change_type = change_map.get(action, 'REFILL')
        if change_type == 'REFILL' and qty == 0:
            flash('Refill quantity must be greater than zero.', 'warning')
            return redirect(url_for('caregiver_patient_details', patient_id=med.patient_id))
        new_qty = record_stock_change(
            med, change_type, qty, actor_id=current_user.id,
            note=note or f"{change_type.title()} recorded by caregiver",
            units_per_dose=units_int, threshold_days=thresh_int
        )
        log_audit('STOCK_UPDATED', target_type='medicine', target_id=med.id, details=f"type={change_type}, new_qty={new_qty}")
        flash(f"Stock updated for {med.name}: {new_qty} unit(s) remaining.", 'success')
        return redirect(url_for('caregiver_patient_details', patient_id=med.patient_id))

    @app.route('/caregiver/patient/<int:patient_id>/assess-risk', methods=['POST'])
    @caregiver_required
    def caregiver_assess_risk(patient_id):
        if not verify_caregiver_patient_access(current_user.id, patient_id):
            abort(403)
            
        res = predict_missed_risk(patient_id)
        if res['status'] == 'success':
            flash(
                f"Risk assessment updated: {res['risk_level']} Risk ({res['probability_pct']}% probability). {res['explanation']}",
                'info' if res['risk_level'] == 'LOW' else ('warning' if res['risk_level'] == 'MEDIUM' else 'danger')
            )
        elif res['status'] == 'insufficient_data':
            flash(f"Risk assessment: {res['message']}", 'warning')
        else:
            flash(f"Risk assessment error: {res.get('message', 'Unable to calculate')}", 'danger')
            
        return redirect(url_for('caregiver_patient_details', patient_id=patient_id))

    # ==========================================
    # Medicine Management Routes
    # ==========================================
    @app.route('/caregiver/patient/<int:patient_id>/medicines', methods=['GET', 'POST'])
    @caregiver_required
    def manage_medicines(patient_id):
        if not verify_caregiver_patient_access(current_user.id, patient_id):
            abort(403)
            
        patient = User.query.get_or_404(patient_id)
        
        if request.method == 'POST':
            name = request.form.get('name', '').strip()
            dosage = request.form.get('dosage', '').strip()
            instructions = request.form.get('instructions', '').strip()
            purpose = request.form.get('purpose', '').strip()
            
            # Optional initial schedule configuration
            scheduled_time = request.form.get('scheduled_time', '').strip()
            frequency_type = request.form.get('frequency_type', 'daily').strip()
            
            if not name or not dosage:
                flash('Medicine name and dosage are required.', 'danger')
            else:
                med = Medicine(
                    patient_id=patient.id,
                    created_by_id=current_user.id,
                    name=name,
                    dosage=dosage,
                    instructions=instructions if instructions else None,
                    purpose=purpose if purpose else None,
                    is_active=True
                )
                db.session.add(med)
                db.session.commit()
                
                # If caregiver also provided an initial schedule time, create it immediately
                if scheduled_time:
                    sched = Schedule(
                        medicine_id=med.id,
                        patient_id=patient.id,
                        scheduled_time=scheduled_time,
                        frequency_type=frequency_type,
                        days_of_week='0,1,2,3,4,5,6',
                        start_date=date.today(),
                        is_active=True
                    )
                    db.session.add(sched)
                    db.session.commit()
                    
                    # Generate today's dose event immediately
                    generate_daily_reminder_events(target_date=date.today(), patient_id=patient.id)
                    flash(f"Medicine '{name}' ({dosage}) and {scheduled_time} daily reminder schedule created successfully! Dose is now scheduled.", 'success')
                else:
                    flash(f"Medicine '{name}' ({dosage}) saved as ACTIVE. Important: Click 'Set Schedule Now' below so reminder doses will appear on the patient's dashboard.", 'info')
                    
                return redirect(url_for('manage_medicines', patient_id=patient.id))
                
        medicines = Medicine.query.filter_by(patient_id=patient.id).order_by(Medicine.created_at.desc()).all()
        return render_template('medicines.html', patient=patient, medicines=medicines)

    @app.route('/caregiver/medicine/<int:medicine_id>/edit', methods=['POST'])
    @caregiver_required
    def edit_medicine(medicine_id):
        medicine = Medicine.query.get_or_404(medicine_id)
        if not verify_caregiver_patient_access(current_user.id, medicine.patient_id):
            abort(403)
            
        name = request.form.get('name', '').strip()
        dosage = request.form.get('dosage', '').strip()
        instructions = request.form.get('instructions', '').strip()
        purpose = request.form.get('purpose', '').strip()
        is_active = bool(request.form.get('is_active'))
        
        if not name or not dosage:
            flash('Medicine name and dosage cannot be empty.', 'danger')
        else:
            medicine.name = name
            medicine.dosage = dosage
            medicine.instructions = instructions if instructions else None
            medicine.purpose = purpose if purpose else None
            medicine.is_active = is_active
            db.session.commit()
            flash(f"Medicine '{name}' updated successfully.", 'success')
            
        return redirect(url_for('manage_medicines', patient_id=medicine.patient_id))

    @app.route('/caregiver/medicine/<int:medicine_id>/delete', methods=['POST'])
    @caregiver_required
    def delete_medicine(medicine_id):
        medicine = Medicine.query.get_or_404(medicine_id)
        patient_id = medicine.patient_id
        if not verify_caregiver_patient_access(current_user.id, patient_id):
            abort(403)
            
        # Soft-delete to preserve dose history!
        medicine.is_active = False
        db.session.commit()
        flash(f"Medicine '{medicine.name}' deactivated. Historical doses remain preserved.", 'info')
        return redirect(url_for('manage_medicines', patient_id=patient_id))

    # ==========================================
    # Schedule Management Routes
    # ==========================================
    @app.route('/caregiver/patient/<int:patient_id>/schedules', methods=['GET', 'POST'])
    @caregiver_required
    def manage_schedules(patient_id):
        if not verify_caregiver_patient_access(current_user.id, patient_id):
            abort(403)
            
        patient = User.query.get_or_404(patient_id)
        medicines = Medicine.query.filter_by(patient_id=patient.id, is_active=True).all()
        selected_med_id = request.args.get('medicine_id', type=int)
        
        if request.method == 'POST':
            medicine_id = request.form.get('medicine_id')
            scheduled_time = request.form.get('scheduled_time', '').strip()
            frequency_type = request.form.get('frequency_type', 'daily').strip()
            selected_days = request.form.getlist('days')
            start_date_str = request.form.get('start_date', '').strip()
            end_date_str = request.form.get('end_date', '').strip()
            
            if not medicine_id or not scheduled_time:
                flash('Please select a medicine and reminder time.', 'danger')
            else:
                med = Medicine.query.filter_by(id=medicine_id, patient_id=patient.id).first()
                if not med:
                    flash('Invalid medicine selected.', 'danger')
                    return redirect(url_for('manage_schedules', patient_id=patient.id))
                    
                start_date = date.today()
                if start_date_str:
                    try:
                        start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
                    except ValueError:
                        start_date = date.today()
                        
                end_date = None
                if end_date_str:
                    try:
                        end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
                    except ValueError:
                        end_date = None
                        
                days_str = '0,1,2,3,4,5,6' if frequency_type == 'daily' else ','.join(selected_days)
                if frequency_type == 'selected_days' and not selected_days:
                    flash('Please select at least one day for selected-days schedule.', 'warning')
                else:
                    sched = Schedule(
                        medicine_id=int(medicine_id),
                        patient_id=patient.id,
                        scheduled_time=scheduled_time,
                        frequency_type=frequency_type,
                        days_of_week=days_str,
                        start_date=start_date,
                        end_date=end_date,
                        is_active=True
                    )
                    db.session.add(sched)
                    db.session.commit()
                    
                    # Generate upcoming reminder for today if matches
                    generate_daily_reminder_events(target_date=date.today(), patient_id=patient.id)
                    
                    flash(f"Schedule added successfully! Schedule for {med.name} at {scheduled_time} ({sched.get_days_display()}) Dose reminders are now active on the patient's dashboard.", 'success')
     
                    return redirect(url_for('manage_schedules', patient_id=patient.id))
                    
        schedules = Schedule.query.filter_by(patient_id=patient.id).order_by(Schedule.scheduled_time.asc()).all()
        return render_template(
            'schedules.html',
            patient=patient,
            medicines=medicines,
            schedules=schedules,
            selected_med_id=selected_med_id,
            today=date.today()
        )

    @app.route('/caregiver/schedule/<int:schedule_id>/edit', methods=['POST'])
    @caregiver_required
    def edit_schedule(schedule_id):
        sched = Schedule.query.get_or_404(schedule_id)
        if not verify_caregiver_patient_access(current_user.id, sched.patient_id):
            abort(403)
            
        scheduled_time = request.form.get('scheduled_time', '').strip()
        frequency_type = request.form.get('frequency_type', 'daily').strip()
        selected_days = request.form.getlist('days')
        is_active = bool(request.form.get('is_active'))
        
        if scheduled_time:
            sched.scheduled_time = scheduled_time
        sched.frequency_type = frequency_type
        if frequency_type == 'daily':
            sched.days_of_week = '0,1,2,3,4,5,6'
        elif selected_days:
            sched.days_of_week = ','.join(selected_days)
        sched.is_active = is_active
        db.session.commit()
        
        if sched.is_active:
            generate_daily_reminder_events(target_date=date.today(), patient_id=sched.patient_id)
            
        flash(f"Schedule for {sched.medicine.name} updated.", 'success')
        return redirect(url_for('manage_schedules', patient_id=sched.patient_id))

    @app.route('/caregiver/schedule/<int:schedule_id>/delete', methods=['POST'])
    @caregiver_required
    def delete_schedule(schedule_id):
        sched = Schedule.query.get_or_404(schedule_id)
        patient_id = sched.patient_id
        if not verify_caregiver_patient_access(current_user.id, patient_id):
            abort(403)
            
        # Set schedule inactive (preserves historical events via SET NULL / preserved records)
        sched.is_active = False
        db.session.commit()
        flash('Schedule deactivated. Past reminder history is preserved.', 'info')
        return redirect(url_for('manage_schedules', patient_id=patient_id))

    @app.route('/caregiver/alerts/poll')
    @caregiver_required
    def caregiver_alerts_poll():
        """Return recent unread alerts of interest for the loggedâ€‘in caregiver.
        Only alerts of type PROACTIVE_RISK or MISSED_DOSE are returned.
        The JSON contains a minimal set of fields needed for the browser notification.
        """
        alerts = Alert.query.filter(
            Alert.caregiver_id == current_user.id,
            Alert.is_read == False,
            Alert.alert_type.in_(['PROACTIVE_RISK', 'MISSED_DOSE'])
        ).order_by(Alert.created_at.desc()).limit(20).all()
        alert_list = []
        for a in alerts:
            alert_list.append({
                'id': a.id,
                'type': a.alert_type,
                'patient_name': a.patient.full_name if hasattr(a, 'patient') else '',
                'medicine_name': getattr(a, 'medicine_name', ''),
                'scheduled_time': getattr(a, 'scheduled_time', ''),
                'created_at': a.created_at.isoformat(),
                'message': a.message,
                'link': url_for('caregiver_patient_details', patient_id=a.patient_id)
            })
        return jsonify(alerts=alert_list)

    @app.route('/caregiver/alerts')
    @caregiver_required
    def caregiver_alerts():
        filter_type = request.args.get('type', 'all')
        filter_read = request.args.get('read', 'all')
        filter_status = request.args.get('status', 'all').upper()

        query = Alert.query.filter_by(caregiver_id=current_user.id)

        if filter_type in ['PROACTIVE_RISK', 'MISSED_DOSE']:
            query = query.filter_by(alert_type=filter_type)

        if filter_read == 'unread':
            query = query.filter_by(is_read=False)
        elif filter_read == 'read':
            query = query.filter_by(is_read=True)

        if filter_status in [ALERT_STATUS_NEW, ALERT_STATUS_ACKNOWLEDGED, ALERT_STATUS_FOLLOW_UP, ALERT_STATUS_RESOLVED]:
            query = query.filter_by(lifecycle_status=filter_status)
        elif filter_status == 'UNRESOLVED':
            query = query.filter(Alert.lifecycle_status != ALERT_STATUS_RESOLVED)

        alerts = query.order_by(Alert.created_at.desc()).all()
        unread_count = Alert.query.filter_by(caregiver_id=current_user.id, lifecycle_status=ALERT_STATUS_NEW).count()
        unresolved_count = Alert.query.filter(
            Alert.caregiver_id == current_user.id,
            Alert.lifecycle_status != ALERT_STATUS_RESOLVED
        ).count()

        return render_template(
            'alerts.html',
            alerts=alerts,
            filter_type=filter_type,
            filter_read=filter_read,
            filter_status=filter_status,
            unread_count=unread_count,
            unresolved_count=unresolved_count,
        )

    @app.route('/caregiver/alert/<int:alert_id>/read', methods=['POST'])
    @caregiver_required
    def mark_alert_read(alert_id):
        ok, msg = update_alert_lifecycle(alert_id, current_user.id, ALERT_STATUS_ACKNOWLEDGED)
        if not ok:
            abort(404)
        log_audit('ALERT_ACKNOWLEDGED', target_type='alert', target_id=alert_id)
        return redirect(url_for('caregiver_alerts'))

    @app.route('/caregiver/alert/<int:alert_id>/status', methods=['POST'])
    @caregiver_required
    def caregiver_update_alert_status(alert_id):
        new_status = request.form.get('lifecycle_status', '').strip().upper()
        follow_up_note = request.form.get('follow_up_note', '').strip()
        ok, msg = update_alert_lifecycle(
            alert_id,
            current_user.id,
            new_status,
            follow_up_note=follow_up_note if follow_up_note else None
        )
        if ok:
            log_audit('ALERT_STATUS_UPDATED', target_type='alert', target_id=alert_id, details=f"status={new_status}")
            flash(msg, 'success')
        else:
            flash(msg, 'warning')
        return redirect(request.form.get('return_to') or url_for('caregiver_alerts'))

    @app.route('/caregiver/alerts/mark-all-read', methods=['POST'])
    @caregiver_required
    def mark_all_alerts_read():
        now_utc = datetime.utcnow()
        Alert.query.filter_by(caregiver_id=current_user.id, lifecycle_status=ALERT_STATUS_NEW).update(
            {
                'is_read': True,
                'read_at': now_utc,
                'acknowledged_at': now_utc,
                'lifecycle_status': ALERT_STATUS_ACKNOWLEDGED
            }
        )
        db.session.commit()
        log_audit('ALERTS_ALL_ACKNOWLEDGED', target_type='alert', details='Marked all new alerts acknowledged')
        flash('All new alerts marked as acknowledged.', 'success')
        return redirect(url_for('caregiver_alerts'))

    # ==========================================
    # Administrator Routes
    # ==========================================
    @app.route('/admin/dashboard')
    @admin_required
    def admin_dashboard():
        total_users = User.query.count()
        patient_count = User.query.filter_by(role='patient').count()
        caregiver_count = User.query.filter_by(role='caregiver').count()
        admin_count = User.query.filter_by(role='admin').count()

        medicine_count = Medicine.query.count()
        active_schedule_count = Schedule.query.filter_by(is_active=True).count()
        total_reminders = ReminderEvent.query.count()

        taken_doses = ReminderEvent.query.filter_by(status='TAKEN').count()
        missed_doses = ReminderEvent.query.filter_by(status='MISSED').count()
        skipped_doses = ReminderEvent.query.filter_by(status='SKIPPED').count()

        failed_jobs_count = ReminderJobLog.query.filter_by(status='FAILED').count()
        unresolved_alerts_count = Alert.query.filter(Alert.lifecycle_status != ALERT_STATUS_RESOLVED).count()

        users = User.query.order_by(User.created_at.desc()).limit(50).all()
        caregiver_links = CaregiverPatient.query.order_by(CaregiverPatient.created_at.desc()).limit(50).all()
        recent_audits = AuditLog.query.order_by(AuditLog.created_at.desc()).limit(15).all()

        # High Risk Patients list (latest prediction == HIGH)
        high_risk_predictions = Prediction.query.filter_by(risk_level='HIGH').order_by(
            Prediction.created_at.desc()
        ).limit(10).all()

        high_risk_patients = []
        seen_patients = set()
        for p in high_risk_predictions:
            if p.patient_id not in seen_patients:
                seen_patients.add(p.patient_id)
                high_risk_patients.append(p)

        metrics = get_model_metrics()

        return render_template(
            'admin_dashboard.html',
            total_users=total_users,
            patient_count=patient_count,
            caregiver_count=caregiver_count,
            admin_count=admin_count,
            medicine_count=medicine_count,
            active_schedule_count=active_schedule_count,
            total_reminders=total_reminders,
            taken_doses=taken_doses,
            missed_doses=missed_doses,
            skipped_doses=skipped_doses,
            failed_jobs_count=failed_jobs_count,
            unresolved_alerts_count=unresolved_alerts_count,
            users=users,
            caregiver_links=caregiver_links,
            recent_audits=recent_audits,
            high_risk_patients=high_risk_patients,
            metrics=metrics
        )

    @app.route('/admin/user/<int:user_id>/toggle-active', methods=['POST'])
    @admin_required
    def admin_toggle_user_active(user_id):
        if user_id == current_user.id:
            flash('You cannot deactivate your own administrator account.', 'warning')
            return redirect(url_for('admin_dashboard'))
        user = User.query.get_or_404(user_id)
        user.is_active = not user.is_active
        db.session.commit()
        state = 'activated' if user.is_active else 'deactivated'
        log_audit('ADMIN_USER_STATUS_CHANGED', target_type='user', target_id=user.id, details=f"state={state}")
        flash(f"User {user.full_name} has been {state}.", 'success')
        return redirect(url_for('admin_dashboard'))

    @app.route('/admin/link/<int:link_id>/status', methods=['POST'])
    @admin_required
    def admin_update_link_status(link_id):
        link = CaregiverPatient.query.get_or_404(link_id)
        new_status = request.form.get('status', '').strip().upper()
        if new_status not in ('APPROVED', 'REJECTED', 'REVOKED', 'PENDING'):
            flash('Invalid relationship status.', 'danger')
            return redirect(url_for('admin_dashboard'))
        link.status = new_status
        link.updated_at = datetime.utcnow()
        db.session.commit()
        log_audit('ADMIN_LINK_STATUS_CHANGED', target_type='caregiver_patient', target_id=link.id, details=f"status={new_status}")
        flash(f"Relationship #{link.id} updated to {new_status}.", 'success')
        return redirect(url_for('admin_dashboard'))

    @app.route('/admin/audit-logs')
    @admin_required
    def admin_audit_logs():
        audit_logs = AuditLog.query.order_by(AuditLog.created_at.desc()).limit(100).all()
        job_logs = ReminderJobLog.query.order_by(ReminderJobLog.created_at.desc()).limit(100).all()
        return render_template('admin_audit.html', audit_logs=audit_logs, job_logs=job_logs)

    @app.route('/admin/ml-performance')
    @admin_required
    def ml_performance():
        metrics = get_model_metrics()
        recent_predictions = Prediction.query.order_by(Prediction.created_at.desc()).limit(20).all()
        return render_template('ml_performance.html', metrics=metrics, recent_predictions=recent_predictions)

    @app.route('/admin/retrain-model', methods=['POST'])
    @admin_required
    def admin_retrain_model():
        try:
            pipeline, metrics = train_and_evaluate()
            flash(
                f"ML Model retrained successfully! Accuracy: {metrics['accuracy']*100:.1f}%, F1: {metrics['f1_score']*100:.1f}%.",
                'success'
            )
        except Exception as e:
            flash(f"Error retraining model: {str(e)}", 'danger')
        return redirect(url_for('ml_performance'))

    @app.route('/admin/export/<string:record_type>')
    @admin_required
    def export_csv(record_type):
        si = io.StringIO()
        writer = csv.writer(si)
        
        if record_type == 'users':
            writer.writerow(['ID', 'Full Name', 'Email', 'Role', 'Patient Code', 'Phone', 'Age', 'Created At'])
            users = User.query.all()
            for u in users:
                writer.writerow([u.id, u.full_name, u.email, u.role, u.patient_code or '', u.phone or '', u.age or '', u.created_at])
            filename = f"meditrack_users_{date.today()}.csv"
            
        elif record_type == 'reminders':
            writer.writerow(['ID', 'Patient ID', 'Medicine Name', 'Dosage', 'Date', 'Time', 'Status', 'Response Delay (min)', 'Snooze Count', 'Notes'])
            reminders = ReminderEvent.query.all()
            for r in reminders:
                writer.writerow([r.id, r.patient_id, r.medicine_name, r.dosage, r.scheduled_date, r.scheduled_time, r.status, r.response_delay_minutes or '', r.snooze_count, r.notes or ''])
            filename = f"meditrack_reminders_{date.today()}.csv"
            
        elif record_type == 'predictions':
            writer.writerow(['ID', 'Patient ID', 'Risk Level', 'Probability (%)', 'Explanation', 'Created At'])
            preds = Prediction.query.all()
            for p in preds:
                writer.writerow([p.id, p.patient_id, p.risk_level, p.probability_percentage, p.explanation, p.created_at])
            filename = f"meditrack_predictions_{date.today()}.csv"
            
        elif record_type == 'alerts':
            writer.writerow(['ID', 'Caregiver ID', 'Patient ID', 'Type', 'Title', 'Message', 'Severity', 'Is Read', 'Created At'])
            alerts = Alert.query.all()
            for a in alerts:
                writer.writerow([a.id, a.caregiver_id, a.patient_id, a.alert_type, a.title, a.message, a.severity, a.is_read, a.created_at])
            filename = f"meditrack_alerts_{date.today()}.csv"
        else:
            abort(404)
            
        output = si.getvalue()
        return Response(
            output,
            mimetype="text/csv",
            headers={"Content-Disposition": f"attachment;filename={filename}"}
        )

    # ==========================================
    # CLI Commands
    # ==========================================
    @app.cli.command('init-db')
    def init_db_command():
        """Creates database tables."""
        db.create_all()
        print("Database tables created.")

   
    @app.cli.command('create-admin')
    def create_admin_command():
        """Creates the initial secure administrator account."""

        email = os.environ.get('ADMIN_EMAIL')
        password = os.environ.get('ADMIN_PASSWORD')

        if not email or not password:
            raise RuntimeError(
                'Set ADMIN_EMAIL and ADMIN_PASSWORD environment variables '
                'before creating the administrator account.'
            )

        if len(password) < 12:
            raise RuntimeError(
                'Administrator password must contain at least 12 characters.'
            )

        user = User.query.filter_by(email=email).first()

        if user:
            print(f"Admin user '{email}' already exists.")
            return

        admin = User(
            full_name="MediTrack Administrator",
            email=email,
            role="admin",
            phone="+91 99999 00000"
        )

        admin.set_password(password)
        db.session.add(admin)
        db.session.commit()

        print(f"Administrator account '{email}' created successfully.")


    @app.cli.command('seed-db')
    def seed_db_command():
        """Seeds the database with full demonstration data."""
        from seed_data import seed_database
        seed_database(app)

    @app.cli.command('train-ml')
    def train_ml_command():
        """Trains the ML model and updates metrics."""
        train_and_evaluate()

    
    # ==========================================
    # Background Scheduler Initialization
    # ==========================================
    global scheduler

    # Disabled by default.
    # Enable only in a dedicated single background process.
    scheduler_enabled = (
        os.environ.get(
            'ENABLE_BACKGROUND_SCHEDULER', 'false'
        ).strip().lower() == 'true'
    )

    if scheduler_enabled and scheduler is None:
        scheduler = BackgroundScheduler(daemon=True)

        scheduler.add_job(
            func=lambda: _run_scheduled_tasks(app),
            trigger='interval',
            seconds=60,
            id='meditrack_reminders_escalator',
            replace_existing=True,
            max_instances=1,
            coalesce=True
        )

        try:
            scheduler.start()
            app.logger.info(
                "MediTrack background scheduler started successfully."
            )
        except Exception as e:
            app.logger.exception(
                f"Could not start background scheduler: {e}"
            )

    return app


def _run_scheduled_tasks(app):
    """Periodic task executed by APScheduler."""
    with app.app_context():
        try:
            generate_daily_reminder_events()
            process_escalations_and_missed()
            escalate_unacknowledged_alerts(
                hours_threshold=app.config.get('ALERT_ESCALATION_HOURS', 4),
                max_escalations=app.config.get('ALERT_MAX_ESCALATIONS', 2),
            )
        except Exception as e:
            app.logger.error(f"Error in background scheduled task: {e}")
            log_reminder_job('ESCALATION', 'FAILED', details=str(e)[:200])

if __name__ == '__main__':
    app = create_app('development')
    app.run(host='127.0.0.1', port=5000, debug=True)

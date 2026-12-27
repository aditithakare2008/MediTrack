from datetime import datetime, date
import json
import secrets
from flask_sqlalchemy import SQLAlchemy
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash

db = SQLAlchemy()

def generate_patient_code():
    """Generates a friendly unique patient code, e.g., PT-7482"""
    return f"PT-{secrets.randbelow(9000) + 1000}"

class User(UserMixin, db.Model):
    __tablename__ = 'users'
    
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(256), nullable=False)
    full_name = db.Column(db.String(100), nullable=False)
    role = db.Column(db.String(20), nullable=False)  # 'patient', 'caregiver', 'admin'
    phone = db.Column(db.String(20), nullable=True)
    age = db.Column(db.Integer, nullable=True)
    patient_code = db.Column(db.String(20), unique=True, nullable=True, index=True)
    reminder_sound_enabled = db.Column(db.Boolean, default=False, nullable=False)
    reminder_voice_enabled = db.Column(db.Boolean, default=False, nullable=False)
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # Relationships
    # Caregivers linked to patients
    caregiver_links = db.relationship(
        'CaregiverPatient',
        foreign_keys='CaregiverPatient.caregiver_id',
        backref='caregiver',
        lazy='dynamic',
        cascade='all, delete-orphan'
    )
    # Patients linked to caregivers
    patient_links = db.relationship(
        'CaregiverPatient',
        foreign_keys='CaregiverPatient.patient_id',
        backref='patient',
        lazy='dynamic',
        cascade='all, delete-orphan'
    )
    # Medicines (for patients)
    medicines = db.relationship(
        'Medicine',
        foreign_keys='Medicine.patient_id',
        backref='patient',
        lazy='dynamic',
        cascade='all, delete-orphan'
    )
    # Reminder events (for patients)
    reminder_events = db.relationship(
        'ReminderEvent',
        foreign_keys='ReminderEvent.patient_id',
        backref='patient',
        lazy='dynamic',
        cascade='all, delete-orphan'
    )
    # Predictions (for patients)
    predictions = db.relationship(
        'Prediction',
        foreign_keys='Prediction.patient_id',
        backref='patient',
        lazy='dynamic',
        cascade='all, delete-orphan'
    )
    # Alerts received (caregivers)
    received_alerts = db.relationship(
        'Alert',
        foreign_keys='Alert.caregiver_id',
        backref='caregiver',
        lazy='dynamic',
        cascade='all, delete-orphan'
    )

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    @property
    def is_patient(self):
        return self.role == 'patient'

    @property
    def is_caregiver(self):
        return self.role == 'caregiver'

    @property
    def is_admin(self):
        return self.role == 'admin'

    def get_linked_patients(self):
        """Returns list of User objects for patients approved and linked to this caregiver."""
        if not self.is_caregiver:
            return []
        links = CaregiverPatient.query.filter_by(caregiver_id=self.id, status='APPROVED').all()
        return [link.patient for link in links if link.patient and link.patient.is_active]

    def get_linked_caregivers(self):
        """Returns list of User objects for caregivers approved and linked to this patient."""
        if not self.is_patient:
            return []
        links = CaregiverPatient.query.filter_by(patient_id=self.id, status='APPROVED').all()
        return [link.caregiver for link in links if link.caregiver and link.caregiver.is_active]

    def get_pending_caregiver_requests(self):
        """Returns list of CaregiverPatient link objects pending approval by this patient."""
        if not self.is_patient:
            return []
        return CaregiverPatient.query.filter_by(patient_id=self.id, status='PENDING').all()

    def get_sent_caregiver_requests(self):
        """Returns list of CaregiverPatient link objects sent by this caregiver that are pending approval."""
        if not self.is_caregiver:
            return []
        return CaregiverPatient.query.filter_by(caregiver_id=self.id, status='PENDING').all()

    def get_active_caregiver_links(self):
        """Returns list of CaregiverPatient link objects approved for this patient."""
        if not self.is_patient:
            return []
        return CaregiverPatient.query.filter_by(patient_id=self.id, status='APPROVED').all()

    def __repr__(self):
        return f"<User {self.email} ({self.role})>"


class CaregiverPatient(db.Model):
    __tablename__ = 'caregiver_patient'
    
    id = db.Column(db.Integer, primary_key=True)
    caregiver_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    patient_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    relationship = db.Column(db.String(50), default='Caregiver')  # e.g. Daughter, Nurse, Guardian
    status = db.Column(db.String(20), default='PENDING', nullable=False)  # 'PENDING', 'APPROVED', 'REJECTED', 'REVOKED'
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        db.UniqueConstraint('caregiver_id', 'patient_id', name='uq_caregiver_patient'),
    )


class Medicine(db.Model):
    __tablename__ = 'medicines'
    
    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    created_by_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    name = db.Column(db.String(120), nullable=False)
    dosage = db.Column(db.String(60), nullable=False)  # e.g., "500 mg", "1 tablet"
    instructions = db.Column(db.String(255), nullable=True)  # e.g., "Take with food"
    purpose = db.Column(db.String(120), nullable=True)  # e.g., "Blood pressure"
    stock_quantity = db.Column(db.Integer, nullable=True)  # None = stock tracking not enabled
    units_per_dose = db.Column(db.Integer, default=1, nullable=False)
    low_stock_threshold = db.Column(db.Integer, default=5, nullable=False)  # days remaining warning
    is_active = db.Column(db.Boolean, default=True)  # soft delete preserves history
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationships
    schedules = db.relationship('Schedule', backref='medicine', lazy='dynamic', cascade='all, delete-orphan')
    stock_logs = db.relationship('StockLog', backref='medicine', lazy='dynamic', cascade='all, delete-orphan')

    def __repr__(self):
        return f"<Medicine {self.name} ({self.dosage}) for Patient #{self.patient_id}>"


class Schedule(db.Model):
    __tablename__ = 'schedules'
    
    id = db.Column(db.Integer, primary_key=True)
    medicine_id = db.Column(db.Integer, db.ForeignKey('medicines.id', ondelete='CASCADE'), nullable=False)
    patient_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    scheduled_time = db.Column(db.String(5), nullable=False)  # "HH:MM", 24-hr format e.g. "08:30"
    frequency_type = db.Column(db.String(20), default='daily')  # 'daily', 'selected_days'
    days_of_week = db.Column(db.String(30), default='0,1,2,3,4,5,6')  # 0=Mon, 1=Tue, ..., 6=Sun
    start_date = db.Column(db.Date, default=date.today)
    end_date = db.Column(db.Date, nullable=True)
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def is_scheduled_on_day(self, weekday_int):
        """weekday_int: 0=Mon ... 6=Sun"""
        if not self.is_active:
            return False
        if self.frequency_type == 'daily':
            return True
        days = [int(d.strip()) for d in self.days_of_week.split(',') if d.strip().isdigit()]
        return weekday_int in days

    def get_days_display(self):
        day_names = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
        if self.frequency_type == 'daily':
            return 'Every Day'
        days = [int(d.strip()) for d in self.days_of_week.split(',') if d.strip().isdigit()]
        return ', '.join([day_names[d] for d in sorted(days) if d < 7])

    def __repr__(self):
        return f"<Schedule #{self.id} {self.scheduled_time} ({self.frequency_type})>"


class ReminderEvent(db.Model):
    __tablename__ = 'reminder_events'
    
    id = db.Column(db.Integer, primary_key=True)
    schedule_id = db.Column(db.Integer, db.ForeignKey('schedules.id', ondelete='SET NULL'), nullable=True)
    medicine_id = db.Column(db.Integer, db.ForeignKey('medicines.id', ondelete='SET NULL'), nullable=True)
    patient_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    
    # Preserved snapshots in case medicine/schedule is modified or deleted
    medicine_name = db.Column(db.String(120), nullable=False)
    dosage = db.Column(db.String(60), nullable=False)
    
    scheduled_date = db.Column(db.Date, nullable=False, index=True)
    scheduled_time = db.Column(db.String(5), nullable=False)  # "HH:MM"
    scheduled_datetime = db.Column(db.DateTime, nullable=False, index=True)
    next_reminder_datetime = db.Column(db.DateTime, nullable=False, index=True)
    
    # Status: 'PENDING', 'TAKEN', 'SKIPPED', 'MISSED'
    status = db.Column(db.String(20), default='PENDING', index=True)
    response_time = db.Column(db.DateTime, nullable=True)
    response_delay_minutes = db.Column(db.Integer, nullable=True)
    
    # Snooze tracking
    snooze_count = db.Column(db.Integer, default=0)
    max_snoozes = db.Column(db.Integer, default=2)
    escalation_level = db.Column(db.Integer, default=0)  # 0: initial, 1: 10m, 2: 20m, 3: 30m missed
    notes = db.Column(db.String(255), nullable=True)
    missed_reason = db.Column(db.String(40), nullable=True)
    caregiver_observation = db.Column(db.String(255), nullable=True)
    job_triggered_at = db.Column(db.DateTime, nullable=True)
    delivery_status = db.Column(db.String(30), default='SCHEDULED', nullable=False)
    last_error = db.Column(db.String(255), nullable=True)
    retry_count = db.Column(db.Integer, default=0, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    __table_args__ = (
        db.UniqueConstraint('patient_id', 'medicine_name', 'scheduled_date', 'scheduled_time', name='uq_patient_med_slot'),
    )

    @property
    def can_snooze(self):
        return self.status == 'PENDING' and self.snooze_count < self.max_snoozes

    def __repr__(self):
        return f"<ReminderEvent #{self.id} {self.medicine_name} {self.scheduled_date} {self.scheduled_time} [{self.status}]>"


class Prediction(db.Model):
    __tablename__ = 'predictions'
    
    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    reminder_event_id = db.Column(db.Integer, db.ForeignKey('reminder_events.id', ondelete='SET NULL'), nullable=True)
    
    probability = db.Column(db.Float, nullable=False)  # Risk of MISSED response (0.0 to 1.0)
    risk_level = db.Column(db.String(10), nullable=False)  # 'LOW', 'MEDIUM', 'HIGH'
    explanation = db.Column(db.Text, nullable=True)
    features_used = db.Column(db.Text, nullable=True)  # JSON formatted feature snapshot
    model_version = db.Column(db.String(30), default='logreg_v1.0')
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    @property
    def probability_percentage(self):
        return round(self.probability * 100, 1)

    def get_features_dict(self):
        if self.features_used:
            try:
                return json.loads(self.features_used)
            except Exception:
                return {}
        return {}

    def __repr__(self):
        return f"<Prediction #{self.id} Patient #{self.patient_id} {self.risk_level} ({self.probability_percentage}%)>"


class Alert(db.Model):
    __tablename__ = 'alerts'
    
    id = db.Column(db.Integer, primary_key=True)
    caregiver_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    patient_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    reminder_event_id = db.Column(db.Integer, db.ForeignKey('reminder_events.id', ondelete='SET NULL'), nullable=True)
    
    # 'PROACTIVE_RISK' or 'MISSED_DOSE'
    alert_type = db.Column(db.String(30), nullable=False, index=True)
    title = db.Column(db.String(150), nullable=False)
    message = db.Column(db.Text, nullable=False)
    severity = db.Column(db.String(20), default='medium')  # 'low', 'medium', 'high', 'danger'
    lifecycle_status = db.Column(db.String(25), default='NEW', nullable=False, index=True)  # NEW, ACKNOWLEDGED, FOLLOW_UP_REQUIRED, RESOLVED
    is_read = db.Column(db.Boolean, default=False, index=True)
    read_at = db.Column(db.DateTime, nullable=True)
    acknowledged_at = db.Column(db.DateTime, nullable=True)
    resolved_at = db.Column(db.DateTime, nullable=True)
    follow_up_note = db.Column(db.Text, nullable=True)
    escalation_count = db.Column(db.Integer, default=0, nullable=False)
    last_escalated_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    # Relationships
    patient_rel = db.relationship('User', foreign_keys=[patient_id], backref='generated_alerts')
    reminder_rel = db.relationship('ReminderEvent', foreign_keys=[reminder_event_id])

    def __repr__(self):
        return f"<Alert #{self.id} [{self.alert_type}] Patient #{self.patient_id} Read={self.is_read}>"


class Message(db.Model):
    __tablename__ = 'messages'
    
    id = db.Column(db.Integer, primary_key=True)
    sender_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    receiver_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    subject = db.Column(db.String(150), nullable=False)
    body = db.Column(db.Text, nullable=False)
    is_read = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    sender = db.relationship('User', foreign_keys=[sender_id])
    receiver = db.relationship('User', foreign_keys=[receiver_id])

    def __repr__(self):
        return f"<Message #{self.id} to User #{self.receiver_id}>"


class StockLog(db.Model):
    __tablename__ = 'stock_logs'

    id = db.Column(db.Integer, primary_key=True)
    medicine_id = db.Column(db.Integer, db.ForeignKey('medicines.id', ondelete='CASCADE'), nullable=False, index=True)
    patient_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    actor_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    change_type = db.Column(db.String(25), nullable=False)  # INITIAL, REFILL, DOSE_TAKEN, ADJUSTMENT
    quantity_change = db.Column(db.Integer, nullable=False)
    balance_after = db.Column(db.Integer, nullable=False)
    note = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    actor = db.relationship('User', foreign_keys=[actor_id])

    def __repr__(self):
        return f"<StockLog #{self.id} Med #{self.medicine_id} {self.change_type} ({self.quantity_change:+d})>"


class ReminderJobLog(db.Model):
    __tablename__ = 'reminder_job_logs'

    id = db.Column(db.Integer, primary_key=True)
    reminder_event_id = db.Column(db.Integer, db.ForeignKey('reminder_events.id', ondelete='SET NULL'), nullable=True, index=True)
    job_type = db.Column(db.String(30), nullable=False, index=True)  # DAILY_GENERATE, ESCALATION, POLL_TRIGGER, BROWSER_NOTIFIED, AUDIO_ATTEMPTED, ALERT_ESCALATION
    status = db.Column(db.String(20), nullable=False, index=True)  # SUCCESS, FAILED, SKIPPED
    details = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    def __repr__(self):
        return f"<ReminderJobLog #{self.id} {self.job_type} [{self.status}]>"


class AuditLog(db.Model):
    __tablename__ = 'audit_logs'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True, index=True)
    action = db.Column(db.String(60), nullable=False, index=True)
    target_type = db.Column(db.String(40), nullable=True)
    target_id = db.Column(db.Integer, nullable=True)
    details = db.Column(db.String(255), nullable=True)
    ip_address = db.Column(db.String(45), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    user = db.relationship('User', foreign_keys=[user_id])

    def __repr__(self):
        return f"<AuditLog #{self.id} {self.action}>"

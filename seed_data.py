from datetime import datetime, date, time, timedelta
from models import db, User, CaregiverPatient, Medicine, Schedule, ReminderEvent, Alert, Prediction
from reminders import generate_daily_reminder_events
from ml_model import predict_missed_risk

def seed_database(app):
    """Populates the database with demo accounts, medicines, schedules, and historical records."""
    with app.app_context():
        # Clear existing data
        db.drop_all()
        db.create_all()
        
        print("Creating administrator account...")
        admin = User(
            full_name="System Administrator",
            email="admin@meditrack.org",
            role="admin",
            phone="+91 98765 43210"
        )
        admin.set_password("Admin@123")
        db.session.add(admin)
        
        print("Creating caregivers...")
        caregiver_sarah = User(
            full_name="Sarah Jenkins (RN)",
            email="sarah.caregiver@example.com",
            role="caregiver",
            phone="+91 91234 56789"
        )
        caregiver_sarah.set_password("Caregiver@123")
        db.session.add(caregiver_sarah)
        
        caregiver_raj = User(
            full_name="Dr. Raj Patel",
            email="raj.caregiver@example.com",
            role="caregiver",
            phone="+91 98765 00000"
        )
        caregiver_raj.set_password("Caregiver@123")
        db.session.add(caregiver_raj)
        
        db.session.commit()
        
        print("Creating patients...")
        # Patient 1: John Doe - high adherence (~90%)
        patient_john = User(
            full_name="John Doe",
            email="john.patient@example.com",
            role="patient",
            phone="+91 98111 22233",
            age=68,
            patient_code="PT-1001"
        )
        patient_john.set_password("Patient@123")
        db.session.add(patient_john)
        
        # Patient 2: Eleanor Vance - moderate adherence (~68%)
        patient_eleanor = User(
            full_name="Eleanor Vance",
            email="eleanor.patient@example.com",
            role="patient",
            phone="+91 98222 33344",
            age=74,
            patient_code="PT-1002"
        )
        patient_eleanor.set_password("Patient@123")
        db.session.add(patient_eleanor)
        
        # Patient 3: Robert Chen - low adherence, frequent missed doses (~45%)
        patient_robert = User(
            full_name="Robert Chen",
            email="robert.patient@example.com",
            role="patient",
            phone="+91 98333 44455",
            age=62,
            patient_code="PT-1003"
        )
        patient_robert.set_password("Patient@123")
        db.session.add(patient_robert)
        
        # Patient 4: Anita Roy - brand new patient with < 3 records (testing Insufficient Data state)
        patient_anita = User(
            full_name="Anita Roy",
            email="anita.patient@example.com",
            role="patient",
            phone="+91 98444 55566",
            age=45,
            patient_code="PT-1004"
        )
        patient_anita.set_password("Patient@123")
        db.session.add(patient_anita)
        
        db.session.commit()
        
        print("Linking caregivers to patients...")
        links = [
            CaregiverPatient(caregiver_id=caregiver_sarah.id, patient_id=patient_john.id, relationship="Nurse Caregiver"),
            CaregiverPatient(caregiver_id=caregiver_sarah.id, patient_id=patient_eleanor.id, relationship="Home Care Assistant"),
            CaregiverPatient(caregiver_id=caregiver_sarah.id, patient_id=patient_robert.id, relationship="Case Manager"),
            CaregiverPatient(caregiver_id=caregiver_raj.id, patient_id=patient_anita.id, relationship="Attending Physician"),
            CaregiverPatient(caregiver_id=caregiver_raj.id, patient_id=patient_john.id, relationship="Cardiologist"),
        ]
        db.session.add_all(links)
        db.session.commit()
        
        print("Adding medicines and schedules...")
        # John Doe's Medicines
        med_j1 = Medicine(
            patient_id=patient_john.id,
            created_by_id=caregiver_sarah.id,
            name="Metformin",
            dosage="500 mg",
            instructions="Take with breakfast and dinner",
            purpose="Type 2 Diabetes"
        )
        med_j2 = Medicine(
            patient_id=patient_john.id,
            created_by_id=caregiver_sarah.id,
            name="Amlodipine",
            dosage="5 mg",
            instructions="Take every morning with a glass of water",
            purpose="Hypertension"
        )
        med_j3 = Medicine(
            patient_id=patient_john.id,
            created_by_id=caregiver_sarah.id,
            name="Atorvastatin",
            dosage="20 mg",
            instructions="Take at bedtime",
            purpose="Cholesterol management"
        )
        db.session.add_all([med_j1, med_j2, med_j3])
        db.session.commit()
        
        sched_j1 = Schedule(medicine_id=med_j1.id, patient_id=patient_john.id, scheduled_time="08:00", frequency_type="daily")
        sched_j2 = Schedule(medicine_id=med_j1.id, patient_id=patient_john.id, scheduled_time="20:00", frequency_type="daily")
        sched_j3 = Schedule(medicine_id=med_j2.id, patient_id=patient_john.id, scheduled_time="09:00", frequency_type="daily")
        sched_j4 = Schedule(medicine_id=med_j3.id, patient_id=patient_john.id, scheduled_time="21:30", frequency_type="daily")
        db.session.add_all([sched_j1, sched_j2, sched_j3, sched_j4])
        
        # Eleanor's Medicines
        med_e1 = Medicine(
            patient_id=patient_eleanor.id,
            created_by_id=caregiver_sarah.id,
            name="Lisinopril",
            dosage="10 mg",
            instructions="Take in the morning",
            purpose="Blood Pressure"
        )
        med_e2 = Medicine(
            patient_id=patient_eleanor.id,
            created_by_id=caregiver_sarah.id,
            name="Omeprazole",
            dosage="20 mg",
            instructions="Take 30 minutes before first meal",
            purpose="Acid Reflux"
        )
        db.session.add_all([med_e1, med_e2])
        db.session.commit()
        
        sched_e1 = Schedule(medicine_id=med_e1.id, patient_id=patient_eleanor.id, scheduled_time="08:30", frequency_type="daily")
        sched_e2 = Schedule(medicine_id=med_e2.id, patient_id=patient_eleanor.id, scheduled_time="07:30", frequency_type="daily")
        db.session.add_all([sched_e1, sched_e2])
        
        # Robert's Medicines
        med_r1 = Medicine(
            patient_id=patient_robert.id,
            created_by_id=caregiver_sarah.id,
            name="Gabapentin",
            dosage="300 mg",
            instructions="Take three times daily",
            purpose="Neuropathic Pain"
        )
        med_r2 = Medicine(
            patient_id=patient_robert.id,
            created_by_id=caregiver_sarah.id,
            name="Clopidogrel",
            dosage="75 mg",
            instructions="Take with water after dinner",
            purpose="Blood thinner"
        )
        db.session.add_all([med_r1, med_r2])
        db.session.commit()
        
        sched_r1 = Schedule(medicine_id=med_r1.id, patient_id=patient_robert.id, scheduled_time="09:00", frequency_type="daily")
        sched_r2 = Schedule(medicine_id=med_r1.id, patient_id=patient_robert.id, scheduled_time="14:00", frequency_type="daily")
        sched_r3 = Schedule(medicine_id=med_r1.id, patient_id=patient_robert.id, scheduled_time="20:00", frequency_type="daily")
        sched_r4 = Schedule(medicine_id=med_r2.id, patient_id=patient_robert.id, scheduled_time="21:00", frequency_type="daily")
        db.session.add_all([sched_r1, sched_r2, sched_r3, sched_r4])
        
        # Anita's Medicine (Single new medicine)
        med_a1 = Medicine(
            patient_id=patient_anita.id,
            created_by_id=caregiver_raj.id,
            name="Levothyroxine",
            dosage="50 mcg",
            instructions="Take first thing in the morning with water",
            purpose="Thyroid hormone replacement"
        )
        db.session.add(med_a1)
        db.session.commit()
        
        sched_a1 = Schedule(medicine_id=med_a1.id, patient_id=patient_anita.id, scheduled_time="07:00", frequency_type="daily")
        db.session.add(sched_a1)
        db.session.commit()
        
        print("Generating historical records for past 7 days...")
        today = date.today()
        
        # Generate history for John (High adherence: 92%)
        for day_offset in range(7, 0, -1):
            past_date = today - timedelta(days=day_offset)
            for sched, med in [(sched_j1, med_j1), (sched_j2, med_j1), (sched_j3, med_j2), (sched_j4, med_j3)]:
                hr, mn = [int(p) for p in sched.scheduled_time.split(':')]
                dt = datetime.combine(past_date, time(hr, mn))
                
                # John takes ~95% of doses on time, occasionally 1 skipped
                if day_offset == 3 and sched.scheduled_time == "21:30":
                    status = 'SKIPPED'
                    delay = 12
                    notes = "Patient was feeling nauseous"
                else:
                    status = 'TAKEN'
                    delay = 4
                    notes = "Taken as scheduled"
                    
                resp_time = dt + timedelta(minutes=delay)
                event = ReminderEvent(
                    schedule_id=sched.id,
                    medicine_id=med.id,
                    patient_id=patient_john.id,
                    medicine_name=med.name,
                    dosage=med.dosage,
                    scheduled_date=past_date,
                    scheduled_time=sched.scheduled_time,
                    scheduled_datetime=dt,
                    next_reminder_datetime=dt,
                    status=status,
                    response_time=resp_time,
                    response_delay_minutes=delay,
                    notes=notes,
                    escalation_level=0
                )
                db.session.add(event)
                
        # Generate history for Eleanor (Moderate adherence: ~70%)
        for day_offset in range(7, 0, -1):
            past_date = today - timedelta(days=day_offset)
            for sched, med in [(sched_e1, med_e1), (sched_e2, med_e2)]:
                hr, mn = [int(p) for p in sched.scheduled_time.split(':')]
                dt = datetime.combine(past_date, time(hr, mn))
                
                if day_offset in [2, 5] and sched.scheduled_time == "08:30":
                    status = 'MISSED'
                    delay = None
                    resp_time = None
                    notes = "No response within 30 minutes"
                    esc = 3
                elif day_offset == 4 and sched.scheduled_time == "07:30":
                    status = 'SKIPPED'
                    delay = 18
                    resp_time = dt + timedelta(minutes=delay)
                    notes = "Patient skipped due to fasting"
                    esc = 1
                else:
                    status = 'TAKEN'
                    delay = 8
                    resp_time = dt + timedelta(minutes=delay)
                    notes = "Taken"
                    esc = 0
                    
                event = ReminderEvent(
                    schedule_id=sched.id,
                    medicine_id=med.id,
                    patient_id=patient_eleanor.id,
                    medicine_name=med.name,
                    dosage=med.dosage,
                    scheduled_date=past_date,
                    scheduled_time=sched.scheduled_time,
                    scheduled_datetime=dt,
                    next_reminder_datetime=dt,
                    status=status,
                    response_time=resp_time,
                    response_delay_minutes=delay,
                    notes=notes,
                    escalation_level=esc
                )
                db.session.add(event)
                
        # Generate history for Robert (Low adherence, ~45%, high risk)
        for day_offset in range(7, 0, -1):
            past_date = today - timedelta(days=day_offset)
            for sched, med in [(sched_r1, med_r1), (sched_r2, med_r1), (sched_r3, med_r1), (sched_r4, med_r2)]:
                hr, mn = [int(p) for p in sched.scheduled_time.split(':')]
                dt = datetime.combine(past_date, time(hr, mn))
                
                # Frequent missed doses, especially afternoon and evening
                if sched.scheduled_time in ["14:00", "20:00", "21:00"] and day_offset in [1, 2, 4, 6]:
                    status = 'MISSED'
                    delay = None
                    resp_time = None
                    notes = "Unanswered reminder after 3 escalations"
                    esc = 3
                elif sched.scheduled_time == "14:00" and day_offset == 3:
                    status = 'SKIPPED'
                    delay = 22
                    resp_time = dt + timedelta(minutes=delay)
                    notes = "Patient skipped - away from home"
                    esc = 2
                else:
                    status = 'TAKEN'
                    delay = 14
                    resp_time = dt + timedelta(minutes=delay)
                    notes = "Taken late"
                    esc = 1
                    
                event = ReminderEvent(
                    schedule_id=sched.id,
                    medicine_id=med.id,
                    patient_id=patient_robert.id,
                    medicine_name=med.name,
                    dosage=med.dosage,
                    scheduled_date=past_date,
                    scheduled_time=sched.scheduled_time,
                    scheduled_datetime=dt,
                    next_reminder_datetime=dt,
                    status=status,
                    response_time=resp_time,
                    response_delay_minutes=delay,
                    notes=notes,
                    escalation_level=esc
                )
                db.session.add(event)
                
        # Anita has only 1 recorded dose (so adherence has < 3 records -> Insufficient Data test)
        past_date = today - timedelta(days=1)
        dt = datetime.combine(past_date, time(7, 0))
        event_anita = ReminderEvent(
            schedule_id=sched_a1.id,
            medicine_id=med_a1.id,
            patient_id=patient_anita.id,
            medicine_name=med_a1.name,
            dosage=med_a1.dosage,
            scheduled_date=past_date,
            scheduled_time=sched_a1.scheduled_time,
            scheduled_datetime=dt,
            next_reminder_datetime=dt,
            status='TAKEN',
            response_time=dt + timedelta(minutes=5),
            response_delay_minutes=5,
            notes="Initial dose taken",
            escalation_level=0
        )
        db.session.add(event_anita)
        
        db.session.commit()
        
        print("Generating today's active reminder events...")
        generate_daily_reminder_events(target_date=today)
        
        print("Running ML risk predictions for patients...")
        predict_missed_risk(patient_john.id)
        predict_missed_risk(patient_eleanor.id)
        predict_missed_risk(patient_robert.id)
        predict_missed_risk(patient_anita.id)
        
        # Add sample alerts for Sarah
        alert1 = Alert(
            caregiver_id=caregiver_sarah.id,
            patient_id=patient_robert.id,
            alert_type='MISSED_DOSE',
            title='Confirmed Missed Dose: Gabapentin',
            message="Robert Chen did not respond to the 20:00 reminder for Gabapentin (300 mg). 30-minute reminder window has expired.",
            severity='danger',
            is_read=False
        )
        alert2 = Alert(
            caregiver_id=caregiver_sarah.id,
            patient_id=patient_robert.id,
            alert_type='PROACTIVE_RISK',
            title='High Missed-Response Risk: Robert Chen',
            message="ML model estimates an 82.4% probability of missed response for upcoming evening reminders. Recent 7-day adherence is 46.2% with 4 missed doses.",
            severity='high',
            is_read=False
        )
        alert3 = Alert(
            caregiver_id=caregiver_sarah.id,
            patient_id=patient_eleanor.id,
            alert_type='MISSED_DOSE',
            title='Missed Dose: Lisinopril',
            message="Eleanor Vance missed the morning 08:30 dose for Lisinopril (10 mg) two days ago.",
            severity='danger',
            is_read=True,
            read_at=datetime.utcnow() - timedelta(days=1)
        )
        db.session.add_all([alert1, alert2, alert3])
        db.session.commit()
        
        print("=" * 60)
        print("MediTrack Database Seeded Successfully!")
        print("Demo Accounts:")
        print("1. Admin:     admin@meditrack.org / Admin@123")
        print("2. Caregiver: sarah.caregiver@example.com / Caregiver@123")
        print("3. Caregiver: raj.caregiver@example.com / Caregiver@123")
        print("4. Patient:   john.patient@example.com / Patient@123 (High adherence, Low risk)")
        print("5. Patient:   eleanor.patient@example.com / Patient@123 (Moderate adherence, Medium risk)")
        print("6. Patient:   robert.patient@example.com / Patient@123 (Low adherence, High risk)")
        print("7. Patient:   anita.patient@example.com / Patient@123 (New patient, Insufficient data)")
        print("=" * 60)

if __name__ == '__main__':
    from app import create_app
    app = create_app()
    seed_database(app)

import pytest
import os
import sys
from pathlib import Path

# Add project root to sys.path
BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from app import create_app
from models import db, User, CaregiverPatient, Medicine, Schedule, ReminderEvent, Alert
from datetime import date, datetime, timedelta

@pytest.fixture
def app():
    app = create_app('testing')
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()

@pytest.fixture
def client(app):
    return app.test_client()

@pytest.fixture
def runner(app):
    return app.test_cli_runner()

@pytest.fixture
def sample_users(app):
    with app.app_context():
        # Admin
        admin = User(full_name="Admin Test", email="admin@test.com", role="admin")
        admin.set_password("Admin@123")
        
        # Caregivers
        cg1 = User(full_name="Caregiver 1", email="cg1@test.com", role="caregiver")
        cg1.set_password("Caregiver@123")
        
        cg2 = User(full_name="Caregiver 2", email="cg2@test.com", role="caregiver")
        cg2.set_password("Caregiver@123")
        
        # Patients
        p1 = User(full_name="Patient 1", email="p1@test.com", role="patient", patient_code="PT-9001", age=65)
        p1.set_password("Patient@123")
        
        p2 = User(full_name="Patient 2", email="p2@test.com", role="patient", patient_code="PT-9002", age=70)
        p2.set_password("Patient@123")
        
        db.session.add_all([admin, cg1, cg2, p1, p2])
        db.session.commit()
        
        # Link cg1 to p1 as approved
        link = CaregiverPatient(caregiver_id=cg1.id, patient_id=p1.id, relationship="Nurse", status="APPROVED")
        db.session.add(link)
        db.session.commit()
        
        return {
            'admin': admin.id,
            'cg1': cg1.id,
            'cg2': cg2.id,
            'p1': p1.id,
            'p2': p2.id
        }

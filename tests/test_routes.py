from models import db, User, CaregiverPatient, Medicine, Schedule

def test_caregiver_linking_patient_and_approval_flow(client, sample_users, app):
    p1_id = sample_users['p1']
    cg2_id = sample_users['cg2']

    # 1. Caregiver 2 logs in and sends connection request using patient code PT-9001
    client.post('/auth/login', data={'email': 'cg2@test.com', 'password': 'Caregiver@123'})
    resp = client.post('/caregiver/link-patient', data={
        'patient_code': 'PT-9001',
        'relationship': 'Personal Nurse'
    }, follow_redirects=True)
    assert resp.status_code == 200
    assert b'Connection request sent to Patient 1' in resp.data

    # 2. Caregiver 2 cannot access Patient 1 yet while request is PENDING
    resp_unauth = client.get(f'/caregiver/patient/{p1_id}', follow_redirects=True)
    assert b'Unauthorized: You do not have permission to view this patient' in resp_unauth.data

    with app.app_context():
        link = CaregiverPatient.query.filter_by(caregiver_id=cg2_id, patient_id=p1_id).first()
        assert link is not None
        assert link.status == 'PENDING'
        link_id = link.id

    # 3. Patient 1 logs in and approves connection request
    client.get('/auth/logout')
    client.post('/auth/login', data={'email': 'p1@test.com', 'password': 'Patient@123'})
    resp_approve = client.post(f'/patient/connection-request/{link_id}/approve', follow_redirects=True)
    assert resp_approve.status_code == 200
    assert b'Connection request approved' in resp_approve.data

    with app.app_context():
        link = CaregiverPatient.query.filter_by(id=link_id).first()
        assert link.status == 'APPROVED'

    # 4. Caregiver 2 logs in and can now access Patient 1
    client.get('/auth/logout')
    client.post('/auth/login', data={'email': 'cg2@test.com', 'password': 'Caregiver@123'})
    resp_auth = client.get(f'/caregiver/patient/{p1_id}', follow_redirects=True)
    assert resp_auth.status_code == 200
    assert b'Patient 1' in resp_auth.data

    # 5. Patient 1 revokes caregiver access
    client.get('/auth/logout')
    client.post('/auth/login', data={'email': 'p1@test.com', 'password': 'Patient@123'})
    resp_revoke = client.post(f'/patient/connection-request/{link_id}/revoke', follow_redirects=True)
    assert resp_revoke.status_code == 200
    assert b'Access revoked' in resp_revoke.data

    # 6. Caregiver 2 is immediately blocked from accessing Patient 1
    client.get('/auth/logout')
    client.post('/auth/login', data={'email': 'cg2@test.com', 'password': 'Caregiver@123'})
    resp_blocked = client.get(f'/caregiver/patient/{p1_id}', follow_redirects=True)
    assert b'Unauthorized: You do not have permission to view this patient' in resp_blocked.data

def test_caregiver_unauthorized_patient_access(client, sample_users):
    # Log in caregiver 2 (not linked to p2)
    client.post('/auth/login', data={'email': 'cg2@test.com', 'password': 'Caregiver@123'})
    p2_id = sample_users['p2']
    
    # Try to access p2 details
    resp = client.get(f'/caregiver/patient/{p2_id}', follow_redirects=True)
    assert b'Unauthorized: You do not have permission to view this patient' in resp.data

def test_manage_medicine_and_schedule_flow(client, sample_users, app):
    # Log in caregiver 1 (linked to p1)
    client.post('/auth/login', data={'email': 'cg1@test.com', 'password': 'Caregiver@123'})
    p1_id = sample_users['p1']
    
    # Add medicine
    resp = client.post(f'/caregiver/patient/{p1_id}/medicines', data={
        'name': 'Atorvastatin',
        'dosage': '20 mg',
        'purpose': 'Cholesterol',
        'instructions': 'Take at night'
    }, follow_redirects=True)
    assert resp.status_code == 200
    assert b'Atorvastatin' in resp.data
    
    with app.app_context():
        med = Medicine.query.filter_by(patient_id=p1_id, name='Atorvastatin').first()
        assert med is not None
        med_id = med.id
        
    # Add schedule for this medicine
    resp2 = client.post(f'/caregiver/patient/{p1_id}/schedules', data={
        'medicine_id': str(med_id),
        'scheduled_time': '21:00',
        'frequency_type': 'daily'
    }, follow_redirects=True)
    assert resp2.status_code == 200
    assert b'Schedule added successfully' in resp2.data

def test_admin_csv_exports(client, sample_users):
    # Log in as admin
    client.post('/auth/login', data={'email': 'admin@test.com', 'password': 'Admin@123'})
    
    # Export users CSV
    resp = client.get('/admin/export/users')
    assert resp.status_code == 200
    assert resp.headers['Content-Type'] == 'text/csv; charset=utf-8'
    assert b'Full Name,Email,Role' in resp.data
    assert b'Admin Test' in resp.data
    
    # Export reminders CSV
    resp2 = client.get('/admin/export/reminders')
    assert resp2.status_code == 200
    assert resp2.headers['Content-Type'] == 'text/csv; charset=utf-8'

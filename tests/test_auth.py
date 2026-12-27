from models import User

def test_user_registration(client, app):
    # Register patient
    resp = client.post('/auth/register', data={
        'full_name': 'New Patient',
        'email': 'new.patient@test.com',
        'password': 'Password123',
        'confirm_password': 'Password123',
        'role': 'patient',
        'age': '60'
    }, follow_redirects=True)
    assert resp.status_code == 200
    
    with app.app_context():
        user = User.query.filter_by(email='new.patient@test.com').first()
        assert user is not None
        assert user.is_patient
        assert user.patient_code.startswith('PT-')
        assert user.check_password('Password123')
        assert not user.check_password('WrongPassword')

def test_login_and_logout(client, sample_users):
    # Login patient 1
    resp = client.post('/auth/login', data={
        'email': 'p1@test.com',
        'password': 'Patient@123'
    }, follow_redirects=True)
    assert resp.status_code == 200
    assert b'Patient Portal' in resp.data
    
    # Logout
    logout_resp = client.get('/auth/logout', follow_redirects=True)
    assert logout_resp.status_code == 200
    assert b'logged out' in logout_resp.data

def test_invalid_login(client, sample_users):
    resp = client.post('/auth/login', data={
        'email': 'p1@test.com',
        'password': 'WrongPassword123'
    }, follow_redirects=True)
    assert resp.status_code == 200
    assert b'Invalid email or password' in resp.data

def test_role_authorization_protection(client, sample_users):
    # Patient tries to access admin dashboard
    client.post('/auth/login', data={'email': 'p1@test.com', 'password': 'Patient@123'})
    resp = client.get('/admin/dashboard', follow_redirects=True)
    assert b'Administrator privileges required' in resp.data
    
    # Patient tries to access caregiver dashboard
    resp2 = client.get('/caregiver/dashboard', follow_redirects=True)
    assert b'Access restricted to caregivers' in resp2.data

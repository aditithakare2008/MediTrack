from functools import wraps
from flask import Blueprint, render_template, redirect, url_for, flash, request, abort
from flask_login import login_user, logout_user, login_required, current_user
from models import db, User, CaregiverPatient, generate_patient_code
from security import is_safe_redirect, log_audit

auth_bp = Blueprint('auth', __name__)

def patient_required(f):
    @wraps(f)
    @login_required
    def decorated_function(*args, **kwargs):
        if not current_user.is_patient and not current_user.is_admin:
            flash('Access restricted to patients.', 'warning')
            return redirect(url_for('auth.login'))
        return f(*args, **kwargs)
    return decorated_function

def caregiver_required(f):
    @wraps(f)
    @login_required
    def decorated_function(*args, **kwargs):
        if not current_user.is_caregiver and not current_user.is_admin:
            flash('Access restricted to caregivers.', 'warning')
            return redirect(url_for('auth.login'))
        return f(*args, **kwargs)
    return decorated_function

def admin_required(f):
    @wraps(f)
    @login_required
    def decorated_function(*args, **kwargs):
        if not current_user.is_admin:
            flash('Administrator privileges required.', 'danger')
            return redirect(url_for('auth.login'))
        return f(*args, **kwargs)
    return decorated_function

def verify_caregiver_patient_access(caregiver_id, patient_id):
    """
    Ensures that a caregiver can only access patients linked to their account.
    Returns True if permitted, False otherwise.
    """
    if current_user.is_admin:
        return True
    link = CaregiverPatient.query.filter_by(
        caregiver_id=caregiver_id, patient_id=patient_id, status='APPROVED'
    ).first()
    return link is not None

@auth_bp.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect_user_dashboard(current_user)
        
    if request.method == 'POST':
        full_name = request.form.get('full_name', '').strip()
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        confirm_password = request.form.get('confirm_password', '')
        role = request.form.get('role', 'patient').strip().lower()
        phone = request.form.get('phone', '').strip()
        age_str = request.form.get('age', '').strip()
        
        # Validation
        if not full_name or not email or not password:
            flash('Please fill in all required fields.', 'danger')
            return render_template('register.html')
            
        if len(password) < 6:
            flash('Password must be at least 6 characters long.', 'danger')
            return render_template('register.html')
            
        if password != confirm_password:
            flash('Passwords do not match.', 'danger')
            return render_template('register.html')
            
        if role not in ['patient', 'caregiver']:
            flash('Invalid role selected.', 'danger')
            return render_template('register.html')
            
        if User.query.filter_by(email=email).first():
            flash('An account with this email address already exists.', 'danger')
            return render_template('register.html')
            
        age = None
        if age_str and age_str.isdigit():
            age = int(age_str)
            
        patient_code = None
        if role == 'patient':
            # Generate unique patient code
            while True:
                code = generate_patient_code()
                if not User.query.filter_by(patient_code=code).first():
                    patient_code = code
                    break
                    
        user = User(
            full_name=full_name,
            email=email,
            role=role,
            phone=phone if phone else None,
            age=age,
            patient_code=patient_code
        )
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        log_audit('USER_REGISTERED', target_type='user', target_id=user.id, details=f"role={role}", user_id=user.id)
        
        if role == 'patient':
            flash(f'Registration successful! Your Patient Code is {patient_code}. Keep it safe to share with your caregiver.', 'success')
        else:
            flash('Caregiver account created successfully! You can now log in.', 'success')
            
        return redirect(url_for('auth.login'))
        
    return render_template('register.html')

@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect_user_dashboard(current_user)
        
    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        remember = bool(request.form.get('remember'))
        
        if not email or not password:
            flash('Please enter your email and password.', 'warning')
            return render_template('login.html')
            
        user = User.query.filter_by(email=email).first()
        if not user or not user.check_password(password):
            log_audit('LOGIN_FAILED', target_type='user', details='Invalid credentials attempt', user_id=user.id if user else None)
            flash('Invalid email or password. Please try again.', 'danger')
            return render_template('login.html')
            
        if not user.is_active:
            log_audit('LOGIN_BLOCKED_INACTIVE', target_type='user', target_id=user.id, details='Inactive account', user_id=user.id)
            flash('This account is currently deactivated.', 'danger')
            return render_template('login.html')
            
        login_user(user, remember=remember)
        log_audit('LOGIN_SUCCESS', target_type='user', target_id=user.id, details=f"role={user.role}", user_id=user.id)
        flash(f'Welcome back, {user.full_name}!', 'success')
        
        # Check next redirect parameter safely (prevent open redirects)
        next_page = request.args.get('next')
        if is_safe_redirect(next_page):
            return redirect(next_page)
            
        return redirect_user_dashboard(user)
        
    return render_template('login.html')

@auth_bp.route('/logout')
@login_required
def logout():
    log_audit('LOGOUT', target_type='user', target_id=current_user.id, user_id=current_user.id)
    logout_user()
    flash('You have been logged out successfully.', 'info')
    return redirect(url_for('index'))

def redirect_user_dashboard(user):
    if user.is_patient:
        return redirect(url_for('patient_dashboard'))
    elif user.is_caregiver:
        return redirect(url_for('caregiver_dashboard'))
    elif user.is_admin:
        return redirect(url_for('admin_dashboard'))
    return redirect(url_for('index'))

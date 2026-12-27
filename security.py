"""
Lightweight security helpers for MediTrack (zero external dependencies):
- Session-backed CSRF token generation & validation
- Safe local redirect validation
- Audit logging helper (never logs passwords, secrets, or tokens)
"""
import hmac
import secrets
from urllib.parse import urlparse
from flask import session, request, current_app, abort
from flask_login import current_user
from models import db, AuditLog


def generate_csrf_token():
    token = session.get('_csrf_token')
    if not token:
        token = secrets.token_urlsafe(32)
        session['_csrf_token'] = token
    return token


def validate_csrf():
    """Validate CSRF token for state-changing requests when CSRF is enabled."""
    if not current_app.config.get('WTF_CSRF_ENABLED', True):
        return
    if request.method not in ('POST', 'PUT', 'PATCH', 'DELETE'):
        return

    expected = session.get('_csrf_token')
    supplied = (
        request.form.get('csrf_token')
        or request.headers.get('X-CSRFToken')
        or (request.get_json(silent=True) or {}).get('csrf_token')
    )
    if not expected or not supplied or not hmac.compare_digest(str(expected), str(supplied)):
        abort(400, description='Invalid or missing CSRF token. Please refresh the page and try again.')


def is_safe_redirect(target):
    """Only allow relative single-slash local redirects to prevent open-redirect attacks."""
    if not target:
        return False
    parsed = urlparse(target)
    return parsed.scheme == '' and parsed.netloc == '' and target.startswith('/') and not target.startswith('//')


def log_audit(action, target_type=None, target_id=None, details=None, user_id=None):
    """Records a safe audit log entry without raising if logging fails."""
    try:
        uid = user_id
        if uid is None and current_user and getattr(current_user, 'is_authenticated', False):
            uid = current_user.id
        ip_addr = request.remote_addr if request else None
        safe_details = str(details)[:250] if details else None
        entry = AuditLog(
            user_id=uid,
            action=str(action)[:60],
            target_type=str(target_type)[:40] if target_type else None,
            target_id=target_id,
            details=safe_details,
            ip_address=str(ip_addr)[:45] if ip_addr else None,
        )
        db.session.add(entry)
        db.session.commit()
    except Exception:
        db.session.rollback()

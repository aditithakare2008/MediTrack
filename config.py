
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def get_database_url():
    database_url = os.environ.get('DATABASE_URL')

    if not database_url:
        instance_dir = BASE_DIR / 'instance'
        instance_dir.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{instance_dir / 'meditrack.db'}"

    # Normalize PostgreSQL URLs for SQLAlchemy + psycopg 3
    if database_url.startswith('postgres://'):
        database_url = database_url.replace(
            'postgres://', 'postgresql+psycopg://', 1
        )
    elif database_url.startswith('postgresql://'):
        database_url = database_url.replace(
            'postgresql://', 'postgresql+psycopg://', 1
        )

    return database_url


class Config:
    SECRET_KEY = os.environ.get(
        'SECRET_KEY',
        'meditrack-diploma-project-secret-key-2026'
    )

    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_DATABASE_URI = get_database_url()

    WTF_CSRF_ENABLED = True
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'

    TIMEZONE = os.environ.get('TIMEZONE', 'Asia/Kolkata')

    REMINDER_WINDOW_MINUTES = 30
    SNOOZE_MINUTES = 10
    MAX_SNOOZE_COUNT = 2
    ALERT_ESCALATION_HOURS = 4
    ALERT_MAX_ESCALATIONS = 2

    ML_LOW_RISK_MAX = 0.40
    ML_HIGH_RISK_MIN = 0.70

    ML_ARTIFACTS_DIR = BASE_DIR / 'ml_artifacts'
    ML_ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)


class DevelopmentConfig(Config):
    DEBUG = True


class TestingConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = 'sqlite:///:memory:'
    WTF_CSRF_ENABLED = False


class ProductionConfig(Config):
    DEBUG = False
    SQLALCHEMY_ENGINE_OPTIONS = {
        'pool_pre_ping': True,
        'pool_recycle': 240,
    }

    # Never allow the development fallback secret in production.
    SECRET_KEY = os.environ.get('SECRET_KEY')

    if not SECRET_KEY:
        raise RuntimeError(
            'SECRET_KEY environment variable must be set in production.'
        )


config_by_name = {
    'development': DevelopmentConfig,
    'testing': TestingConfig,
    'production': ProductionConfig,
    'default': DevelopmentConfig
}

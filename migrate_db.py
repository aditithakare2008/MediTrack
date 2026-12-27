"""
Safe, idempotent SQLite migration script for MediTrack.
Preserves all existing user, medicine, schedule, reminder, prediction, and alert data.
Usage:
    python migrate_db.py                 # Migrates instance/meditrack.db
    python migrate_db.py path/to/db.db   # Migrates a specific SQLite DB (e.g. a copy for testing)
"""
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path


def _get_columns(cur, table_name):
    return {row[1] for row in cur.execute(f'PRAGMA table_info("{table_name}")').fetchall()}


def _table_exists(cur, table_name):
    row = cur.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table_name,)
    ).fetchone()
    return row is not None


def _add_column_if_missing(cur, table, col, definition):
    cols = _get_columns(cur, table)
    if col not in cols:
        cur.execute(f'ALTER TABLE "{table}" ADD COLUMN "{col}" {definition}')
        print(f"  + Added {table}.{col}")
        return True
    return False


def migrate_sqlite_db(db_path, create_backup=False):
    db_path = Path(db_path).resolve()
    if not db_path.exists():
        print(f"Database file not found at: {db_path}")
        return False

    if create_backup:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_path = db_path.with_name(f"{db_path.stem}.backup_{stamp}{db_path.suffix}")
        shutil.copy2(db_path, backup_path)
        print(f"Backup created: {backup_path}")

    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    cur = conn.cursor()

    changes = 0
    try:
        # Preserve legacy caregiver_patient columns
        if _table_exists(cur, "caregiver_patient"):
            changes += _add_column_if_missing(cur, "caregiver_patient", "status", "VARCHAR(20) DEFAULT 'APPROVED'")
            changes += _add_column_if_missing(cur, "caregiver_patient", "updated_at", "DATETIME")

        # users: persistent reminder preferences
        if _table_exists(cur, "users"):
            changes += _add_column_if_missing(cur, "users", "reminder_sound_enabled", "BOOLEAN NOT NULL DEFAULT 0")
            changes += _add_column_if_missing(cur, "users", "reminder_voice_enabled", "BOOLEAN NOT NULL DEFAULT 0")

        # medicines: optional stock & refill tracking
        if _table_exists(cur, "medicines"):
            changes += _add_column_if_missing(cur, "medicines", "stock_quantity", "INTEGER")
            changes += _add_column_if_missing(cur, "medicines", "units_per_dose", "INTEGER NOT NULL DEFAULT 1")
            changes += _add_column_if_missing(cur, "medicines", "low_stock_threshold", "INTEGER NOT NULL DEFAULT 5")

        # reminder_events: missed-dose reasons, caregiver observation & delivery tracking
        if _table_exists(cur, "reminder_events"):
            changes += _add_column_if_missing(cur, "reminder_events", "missed_reason", "VARCHAR(40)")
            changes += _add_column_if_missing(cur, "reminder_events", "caregiver_observation", "VARCHAR(255)")
            changes += _add_column_if_missing(cur, "reminder_events", "job_triggered_at", "DATETIME")
            changes += _add_column_if_missing(cur, "reminder_events", "delivery_status", "VARCHAR(30) NOT NULL DEFAULT 'SCHEDULED'")
            changes += _add_column_if_missing(cur, "reminder_events", "last_error", "VARCHAR(255)")
            changes += _add_column_if_missing(cur, "reminder_events", "retry_count", "INTEGER NOT NULL DEFAULT 0")

        # alerts: full alert lifecycle & escalation
        if _table_exists(cur, "alerts"):
            added_lifecycle = _add_column_if_missing(
                cur, "alerts", "lifecycle_status", "VARCHAR(25) NOT NULL DEFAULT 'NEW'"
            )
            changes += added_lifecycle
            changes += _add_column_if_missing(cur, "alerts", "acknowledged_at", "DATETIME")
            changes += _add_column_if_missing(cur, "alerts", "resolved_at", "DATETIME")
            changes += _add_column_if_missing(cur, "alerts", "follow_up_note", "TEXT")
            changes += _add_column_if_missing(cur, "alerts", "escalation_count", "INTEGER NOT NULL DEFAULT 0")
            changes += _add_column_if_missing(cur, "alerts", "last_escalated_at", "DATETIME")

            if added_lifecycle:
                cur.execute(
                    "UPDATE alerts SET lifecycle_status = 'ACKNOWLEDGED', acknowledged_at = COALESCE(acknowledged_at, read_at) WHERE is_read = 1"
                )
                print("  ~ Backfilled alerts.lifecycle_status for previously read alerts")

        # New table: stock_logs
        if not _table_exists(cur, "stock_logs"):
            cur.execute("""
                CREATE TABLE stock_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    medicine_id INTEGER NOT NULL,
                    patient_id INTEGER NOT NULL,
                    actor_id INTEGER,
                    change_type VARCHAR(25) NOT NULL,
                    quantity_change INTEGER NOT NULL,
                    balance_after INTEGER NOT NULL,
                    note VARCHAR(255),
                    created_at DATETIME,
                    FOREIGN KEY (medicine_id) REFERENCES medicines(id) ON DELETE CASCADE,
                    FOREIGN KEY (patient_id) REFERENCES users(id) ON DELETE CASCADE,
                    FOREIGN KEY (actor_id) REFERENCES users(id) ON DELETE SET NULL
                )
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS ix_stock_logs_medicine_id ON stock_logs(medicine_id)")
            cur.execute("CREATE INDEX IF NOT EXISTS ix_stock_logs_patient_id ON stock_logs(patient_id)")
            cur.execute("CREATE INDEX IF NOT EXISTS ix_stock_logs_created_at ON stock_logs(created_at)")
            print("  + Created table stock_logs")
            changes += 1

        # New table: reminder_job_logs
        if not _table_exists(cur, "reminder_job_logs"):
            cur.execute("""
                CREATE TABLE reminder_job_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    reminder_event_id INTEGER,
                    job_type VARCHAR(30) NOT NULL,
                    status VARCHAR(20) NOT NULL,
                    details VARCHAR(255),
                    created_at DATETIME,
                    FOREIGN KEY (reminder_event_id) REFERENCES reminder_events(id) ON DELETE SET NULL
                )
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS ix_reminder_job_logs_reminder_event_id ON reminder_job_logs(reminder_event_id)")
            cur.execute("CREATE INDEX IF NOT EXISTS ix_reminder_job_logs_job_type ON reminder_job_logs(job_type)")
            cur.execute("CREATE INDEX IF NOT EXISTS ix_reminder_job_logs_status ON reminder_job_logs(status)")
            cur.execute("CREATE INDEX IF NOT EXISTS ix_reminder_job_logs_created_at ON reminder_job_logs(created_at)")
            print("  + Created table reminder_job_logs")
            changes += 1

        # New table: audit_logs
        if not _table_exists(cur, "audit_logs"):
            cur.execute("""
                CREATE TABLE audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER,
                    action VARCHAR(60) NOT NULL,
                    target_type VARCHAR(40),
                    target_id INTEGER,
                    details VARCHAR(255),
                    ip_address VARCHAR(45),
                    created_at DATETIME,
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL
                )
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS ix_audit_logs_user_id ON audit_logs(user_id)")
            cur.execute("CREATE INDEX IF NOT EXISTS ix_audit_logs_action ON audit_logs(action)")
            cur.execute("CREATE INDEX IF NOT EXISTS ix_audit_logs_created_at ON audit_logs(created_at)")
            print("  + Created table audit_logs")
            changes += 1

        # Helpful indexes on new columns
        cur.execute("CREATE INDEX IF NOT EXISTS ix_alerts_lifecycle_status ON alerts(lifecycle_status)")

        conn.commit()
        integrity = cur.execute("PRAGMA integrity_check").fetchone()[0]
        print(f"Migration complete ({changes} schema change(s)). Integrity check: {integrity}")
        return integrity == "ok"
    except Exception as exc:
        conn.rollback()
        print(f"Migration FAILED and rolled back: {exc}")
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    default_db = Path(__file__).resolve().parent / "instance" / "meditrack.db"
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else default_db
    ok = migrate_sqlite_db(target, create_backup=(len(sys.argv) == 1))
    sys.exit(0 if ok else 1)

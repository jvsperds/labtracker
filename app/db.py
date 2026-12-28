import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from app import config


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    display_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    is_admin INTEGER NOT NULL DEFAULT 0,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    csrf_token TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires_at);

CREATE TABLE IF NOT EXISTS uploads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    stored_path TEXT NOT NULL,
    lab_date TEXT NOT NULL,
    file_type TEXT NOT NULL,
    lab_order_id TEXT NOT NULL DEFAULT '',
    rows_imported INTEGER NOT NULL DEFAULT 0,
    uploaded_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_uploads_user ON uploads(user_id, lab_date DESC);

CREATE TABLE IF NOT EXISTS lab_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    lab_date TEXT NOT NULL,
    test_name TEXT NOT NULL,
    value TEXT NOT NULL,
    value_numeric REAL,
    unit TEXT NOT NULL DEFAULT '',
    ref_range TEXT NOT NULL DEFAULT '',
    flag TEXT NOT NULL DEFAULT '',
    source_file TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    UNIQUE(user_id, lab_date, test_name COLLATE NOCASE)
);

CREATE INDEX IF NOT EXISTS idx_lab_results_user_date ON lab_results(user_id, lab_date);
CREATE INDEX IF NOT EXISTS idx_lab_results_user_test ON lab_results(user_id, test_name);
"""


def _connect() -> sqlite3.Connection:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    config.UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(config.DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


@contextmanager
def get_db() -> Iterator[sqlite3.Connection]:
    conn = _connect()
    try:
        yield conn
    finally:
        conn.close()


DEMO_RESULTS = [
    # 2025-03-14
    ("2025-03-14", "HbA1c", "5.6", 5.6, "%", "<5.7", "Normal"),
    ("2025-03-14", "Glucose (Fasting)", "96", 96.0, "mg/dL", "70-99", "Normal"),
    ("2025-03-14", "Total Cholesterol", "238", 238.0, "mg/dL", "<200", "High"),
    ("2025-03-14", "LDL Cholesterol", "158", 158.0, "mg/dL", "<100", "High"),
    ("2025-03-14", "HDL Cholesterol", "46", 46.0, "mg/dL", ">40", "Normal"),
    ("2025-03-14", "Triglycerides", "170", 170.0, "mg/dL", "<150", "High"),
    ("2025-03-14", "Non-HDL Cholesterol", "192", 192.0, "mg/dL", "<130", "High"),
    ("2025-03-14", "ALT (SGPT)", "58", 58.0, "U/L", "10-40", "High"),
    ("2025-03-14", "AST (SGOT)", "41", 41.0, "U/L", "10-40", "High"),
    ("2025-03-14", "Creatinine", "0.94", 0.94, "mg/dL", "0.70-1.30", "Normal"),
    ("2025-03-14", "eGFR", "101", 101.0, "mL/min", ">=60", "Normal"),
    ("2025-03-14", "Uric Acid (BUA)", "7.6", 7.6, "mg/dL", "3.5-7.2", "High"),
    ("2025-03-14", "Hemoglobin", "15.1", 15.1, "g/dL", "13.5-17.5", "Normal"),
    ("2025-03-14", "WBC Count (Blood)", "6.8", 6.8, "x10^9/L", "4.5-11.0", "Normal"),
    ("2025-03-14", "Platelet Count", "245", 245.0, "x10^9/L", "150-400", "Normal"),
    ("2025-03-14", "Sodium", "140", 140.0, "mmol/L", "136-145", "Normal"),
    ("2025-03-14", "Potassium", "4.2", 4.2, "mmol/L", "3.5-5.1", "Normal"),
    # 2025-08-22
    ("2025-08-22", "HbA1c", "5.5", 5.5, "%", "<5.7", "Normal"),
    ("2025-08-22", "Glucose (Fasting)", "94", 94.0, "mg/dL", "70-99", "Normal"),
    ("2025-08-22", "Total Cholesterol", "224", 224.0, "mg/dL", "<200", "High"),
    ("2025-08-22", "LDL Cholesterol", "146", 146.0, "mg/dL", "<100", "High"),
    ("2025-08-22", "HDL Cholesterol", "49", 49.0, "mg/dL", ">40", "Normal"),
    ("2025-08-22", "Triglycerides", "145", 145.0, "mg/dL", "<150", "Normal"),
    ("2025-08-22", "Non-HDL Cholesterol", "175", 175.0, "mg/dL", "<130", "High"),
    ("2025-08-22", "ALT (SGPT)", "51", 51.0, "U/L", "10-40", "High"),
    ("2025-08-22", "AST (SGOT)", "36", 36.0, "U/L", "10-40", "Normal"),
    ("2025-08-22", "Creatinine", "0.91", 0.91, "mg/dL", "0.70-1.30", "Normal"),
    ("2025-08-22", "eGFR", "104", 104.0, "mL/min", ">=60", "Normal"),
    ("2025-08-22", "Uric Acid (BUA)", "7.3", 7.3, "mg/dL", "3.5-7.2", "High"),
    ("2025-08-22", "Hemoglobin", "15.3", 15.3, "g/dL", "13.5-17.5", "Normal"),
    ("2025-08-22", "WBC Count (Blood)", "6.2", 6.2, "x10^9/L", "4.5-11.0", "Normal"),
    ("2025-08-22", "Platelet Count", "252", 252.0, "x10^9/L", "150-400", "Normal"),
    ("2025-08-22", "Sodium", "139", 139.0, "mmol/L", "136-145", "Normal"),
    ("2025-08-22", "Potassium", "4.1", 4.1, "mmol/L", "3.5-5.1", "Normal"),
    # 2026-02-10
    ("2026-02-10", "HbA1c", "5.4", 5.4, "%", "<5.7", "Normal"),
    ("2026-02-10", "Glucose (Fasting)", "91", 91.0, "mg/dL", "70-99", "Normal"),
    ("2026-02-10", "Total Cholesterol", "212", 212.0, "mg/dL", "<200", "High"),
    ("2026-02-10", "LDL Cholesterol", "134", 134.0, "mg/dL", "<100", "High"),
    ("2026-02-10", "HDL Cholesterol", "52", 52.0, "mg/dL", ">40", "Normal"),
    ("2026-02-10", "Triglycerides", "128", 128.0, "mg/dL", "<150", "Normal"),
    ("2026-02-10", "Non-HDL Cholesterol", "160", 160.0, "mg/dL", "<130", "High"),
    ("2026-02-10", "ALT (SGPT)", "45", 45.0, "U/L", "10-40", "High"),
    ("2026-02-10", "AST (SGOT)", "33", 33.0, "U/L", "10-40", "Normal"),
    ("2026-02-10", "Creatinine", "0.90", 0.90, "mg/dL", "0.70-1.30", "Normal"),
    ("2026-02-10", "eGFR", "106", 106.0, "mL/min", ">=60", "Normal"),
    ("2026-02-10", "Uric Acid (BUA)", "7.4", 7.4, "mg/dL", "3.5-7.2", "High"),
    ("2026-02-10", "Hemoglobin", "15.0", 15.0, "g/dL", "13.5-17.5", "Normal"),
    ("2026-02-10", "WBC Count (Blood)", "6.5", 6.5, "x10^9/L", "4.5-11.0", "Normal"),
    ("2026-02-10", "Platelet Count", "248", 248.0, "x10^9/L", "150-400", "Normal"),
    ("2026-02-10", "Sodium", "141", 141.0, "mmol/L", "136-145", "Normal"),
    ("2026-02-10", "Potassium", "4.3", 4.3, "mmol/L", "3.5-5.1", "Normal"),
    # 2026-09-18
    ("2026-09-18", "HbA1c", "5.3", 5.3, "%", "<5.7", "Normal"),
    ("2026-09-18", "Glucose (Fasting)", "89", 89.0, "mg/dL", "70-99", "Normal"),
    ("2026-09-18", "Total Cholesterol", "204", 204.0, "mg/dL", "<200", "High"),
    ("2026-09-18", "LDL Cholesterol", "124", 124.0, "mg/dL", "<100", "High"),
    ("2026-09-18", "HDL Cholesterol", "55", 55.0, "mg/dL", ">40", "Normal"),
    ("2026-09-18", "Triglycerides", "118", 118.0, "mg/dL", "<150", "Normal"),
    ("2026-09-18", "Non-HDL Cholesterol", "149", 149.0, "mg/dL", "<130", "High"),
    ("2026-09-18", "ALT (SGPT)", "38", 38.0, "U/L", "10-40", "Normal"),
    ("2026-09-18", "AST (SGOT)", "29", 29.0, "U/L", "10-40", "Normal"),
    ("2026-09-18", "Creatinine", "0.89", 0.89, "mg/dL", "0.70-1.30", "Normal"),
    ("2026-09-18", "eGFR", "107", 107.0, "mL/min", ">=60", "Normal"),
    ("2026-09-18", "Uric Acid (BUA)", "7.5", 7.5, "mg/dL", "3.5-7.2", "High"),
    ("2026-09-18", "Hemoglobin", "15.2", 15.2, "g/dL", "13.5-17.5", "Normal"),
    ("2026-09-18", "WBC Count (Blood)", "6.1", 6.1, "x10^9/L", "4.5-11.0", "Normal"),
    ("2026-09-18", "Platelet Count", "241", 241.0, "x10^9/L", "150-400", "Normal"),
    ("2026-09-18", "Sodium", "140", 140.0, "mmol/L", "136-145", "Normal"),
    ("2026-09-18", "Potassium", "4.2", 4.2, "mmol/L", "3.5-5.1", "Normal"),
]


def init_db() -> None:
    from app.auth import hash_password

    with get_db() as conn:
        conn.executescript(SCHEMA_SQL)
        # Safe additive migration for existing DBs
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(uploads)").fetchall()}
        if "lab_order_id" not in cols:
            conn.execute("ALTER TABLE uploads ADD COLUMN lab_order_id TEXT NOT NULL DEFAULT ''")
        existing_admin = conn.execute(
            "SELECT id FROM users WHERE username = ?",
            (config.ADMIN_USERNAME,),
        ).fetchone()
        now = datetime.now(timezone.utc).isoformat()
        if not existing_admin:
            cur = conn.execute(
                """
                INSERT INTO users (username, display_name, password_hash, is_admin, is_active, created_at)
                VALUES (?, ?, ?, 1, 1, ?)
                """,
                (
                    config.ADMIN_USERNAME,
                    config.ADMIN_DISPLAY_NAME,
                    hash_password(config.ADMIN_PASSWORD),
                    now,
                ),
            )
            admin_id = cur.lastrowid
            if config.SEED_DEMO_DATA:
                seed_demo_for_user(conn, admin_id)
            conn.commit()


def seed_demo_for_user(conn: sqlite3.Connection, user_id: int) -> int:
    now = datetime.now(timezone.utc).isoformat()
    count = 0
    for lab_date, test_name, value, val_num, unit, ref_range, flag in DEMO_RESULTS:
        conn.execute(
            """
            INSERT INTO lab_results (
                user_id, lab_date, test_name, value, value_numeric,
                unit, ref_range, flag, source_file, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, lab_date, test_name) DO NOTHING
            """,
            (
                user_id,
                lab_date,
                test_name,
                value,
                val_num,
                unit,
                ref_range,
                flag,
                "Demo Seed Panel",
                now,
            ),
        )
        count += 1
    return count


def upsert_lab_rows(
    conn: sqlite3.Connection,
    user_id: int,
    lab_date: str,
    rows: list[dict],
    source_file: str = "",
) -> tuple[int, int]:
    now = datetime.now(timezone.utc).isoformat()
    added = 0
    updated = 0
    for row in rows:
        test_name = str(row.get("test_name", "")).strip()
        if not test_name:
            continue
        value = str(row.get("value", "")).strip()
        val_num = row.get("value_numeric", None)
        if val_num == "" or val_num is None:
            val_num = None
        else:
            try:
                val_num = float(val_num)
            except (TypeError, ValueError):
                val_num = None
        unit = str(row.get("unit", "") or "").strip()
        ref_range = str(row.get("ref_range", "") or "").strip()
        flag = str(row.get("flag", "") or "").strip()
        row_date = str(row.get("date") or lab_date).strip()

        existing = conn.execute(
            """
            SELECT id FROM lab_results
            WHERE user_id = ? AND lab_date = ? AND test_name = ? COLLATE NOCASE
            """,
            (user_id, row_date, test_name),
        ).fetchone()
        if existing:
            conn.execute(
                """
                UPDATE lab_results
                SET test_name = ?, value = ?, value_numeric = ?, unit = ?,
                    ref_range = ?, flag = ?, source_file = ?, updated_at = ?
                WHERE id = ?
                """,
                (test_name, value, val_num, unit, ref_range, flag, source_file, now, existing["id"]),
            )
            updated += 1
        else:
            conn.execute(
                """
                INSERT INTO lab_results (
                    user_id, lab_date, test_name, value, value_numeric,
                    unit, ref_range, flag, source_file, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (user_id, row_date, test_name, value, val_num, unit, ref_range, flag, source_file, now),
            )
            added += 1
    conn.commit()
    return added, updated

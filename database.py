"""
database.py — single reset point for BloodBridge.
Running `python database.py` drops and recreates all tables and seeds demo data.
"""

import hashlib
import os
import secrets
import sqlite3

from dotenv import load_dotenv

load_dotenv()

DB_PATH = "bloodbridge.db"


def get_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


# ---------------------------------------------------------------------------
# Password utilities (stdlib only — no bcrypt dependency)
# ---------------------------------------------------------------------------

def _hash_password(password: str) -> str:
    """Return 'salt$hash' using pbkdf2_hmac-sha256. Never stores plaintext."""
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 260_000)
    return f"{salt}${dk.hex()}"


def verify_password(stored: str, provided: str) -> bool:
    """Constant-time comparison against a stored 'salt$hash' string."""
    try:
        salt, dk_hex = stored.split("$", 1)
    except ValueError:
        return False
    dk = hashlib.pbkdf2_hmac("sha256", provided.encode(), salt.encode(), 260_000)
    return secrets.compare_digest(dk.hex(), dk_hex)


# ---------------------------------------------------------------------------
# Schema creation
# ---------------------------------------------------------------------------

def init_db():
    conn = get_connection()
    cur = conn.cursor()

    cur.executescript("""
        PRAGMA foreign_keys = OFF;
        DROP TABLE IF EXISTS audit_log;
        DROP TABLE IF EXISTS notifications;
        DROP TABLE IF EXISTS transfers;
        DROP TABLE IF EXISTS inventory;
        DROP TABLE IF EXISTS blood_banks;
        DROP TABLE IF EXISTS users;

        CREATE TABLE blood_banks (
            bank_id    TEXT PRIMARY KEY,
            bank_name  TEXT NOT NULL,
            dist_km    REAL NOT NULL,
            speed_kmh  REAL NOT NULL
        );

        CREATE TABLE inventory (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            bank_id          TEXT NOT NULL,
            blood_group      TEXT NOT NULL,
            component_type   TEXT NOT NULL,
            quantity         INTEGER NOT NULL,
            minimum_reserve  INTEGER NOT NULL,
            expiry_days      INTEGER NOT NULL,
            FOREIGN KEY (bank_id) REFERENCES blood_banks(bank_id)
        );

        CREATE TABLE transfers (
            transfer_id   TEXT PRIMARY KEY,
            hospital      TEXT,
            source_bank   TEXT,
            blood_group   TEXT,
            component     TEXT,
            units         INTEGER,
            eta_mins      INTEGER,
            status        TEXT,
            created_at    TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            approved_by   TEXT,
            approved_at   TEXT
        );

        CREATE TABLE notifications (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            transfer_id     TEXT NOT NULL,
            recipient_type  TEXT NOT NULL,
            recipient       TEXT NOT NULL,
            channel         TEXT NOT NULL,
            subject         TEXT,
            body            TEXT,
            status          TEXT NOT NULL DEFAULT 'DRAFT',
            created_at      TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            sent_at         TEXT,
            error           TEXT,
            FOREIGN KEY (transfer_id) REFERENCES transfers(transfer_id)
        );

        CREATE TABLE users (
            username       TEXT PRIMARY KEY,
            password_hash  TEXT NOT NULL,
            role           TEXT NOT NULL CHECK(role IN ('hospital_staff','bank_staff','admin')),
            bank_id        TEXT,
            hospital_name  TEXT,
            FOREIGN KEY (bank_id) REFERENCES blood_banks(bank_id)
        );

        CREATE TABLE audit_log (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp   TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            username    TEXT,
            action      TEXT NOT NULL,
            transfer_id TEXT,
            detail      TEXT
        );

        CREATE TRIGGER trg_audit_no_update
        BEFORE UPDATE ON audit_log
        BEGIN
            SELECT RAISE(ABORT, 'audit_log is append-only: UPDATE is not allowed');
        END;

        CREATE TRIGGER trg_audit_no_delete
        BEFORE DELETE ON audit_log
        BEGIN
            SELECT RAISE(ABORT, 'audit_log is append-only: DELETE is not allowed');
        END;

        CREATE INDEX IF NOT EXISTS idx_audit_username ON audit_log(username);
        CREATE INDEX IF NOT EXISTS idx_transfers_status ON transfers(status);
        CREATE INDEX IF NOT EXISTS idx_notif_transfer ON notifications(transfer_id);
    """)
    cur.execute("PRAGMA foreign_keys = ON")

    # ---- blood banks ----
    banks = [
        ("BANK_001", "Central Blood Bank",      5, 30),
        ("BANK_002", "Metro Health Depot",      12, 40),
        ("BANK_003", "St. Jude Reserve",         3, 25),
        ("BANK_004", "City West Blood Center",  25, 30),
        ("BANK_005", "Lakeside Blood Bank",      8, 35),
    ]
    cur.executemany("INSERT INTO blood_banks VALUES (?, ?, ?, ?)", banks)

    # ---- inventory: bank_id, group, component, quantity, minimum_reserve, expiry_days ----
    stock = [
        # Red blood cells (original rows — unchanged)
        ("BANK_001", "B+",  "red blood cells", 15, 3, 12),
        ("BANK_001", "O+",  "red blood cells", 10, 2,  9),
        ("BANK_002", "B+",  "red blood cells",  4, 2,  5),
        ("BANK_002", "O+",  "red blood cells",  6, 2,  7),
        ("BANK_003", "O-",  "red blood cells", 20, 5, 20),
        ("BANK_003", "A+",  "red blood cells",  8, 2, 14),
        ("BANK_004", "B+",  "red blood cells", 10, 2,  2),
        ("BANK_004", "O+",  "red blood cells", 12, 2,  1),
        ("BANK_005", "O+",  "red blood cells", 14, 3, 15),
        ("BANK_005", "AB+", "red blood cells",  5, 1, 10),
        # Plasma — NOTE: rules are simplified for student prototype only.
        ("BANK_001", "AB",  "plasma",           8, 2, 10),
        ("BANK_002", "A",   "plasma",           6, 1,  8),
        ("BANK_003", "B",   "plasma",           5, 1, 12),
        ("BANK_004", "AB",  "plasma",           4, 1,  7),
        ("BANK_005", "A",   "plasma",           7, 2,  9),
        # Platelets — NOTE: rules are simplified for student prototype only.
        ("BANK_001", "O+",  "platelets",        6, 1,  4),
        ("BANK_002", "A+",  "platelets",        4, 1,  3),
        ("BANK_003", "B-",  "platelets",        5, 1,  5),
        ("BANK_004", "O-",  "platelets",        3, 1,  2),
        ("BANK_005", "AB+", "platelets",        4, 1,  4),
    ]
    cur.executemany(
        "INSERT INTO inventory (bank_id, blood_group, component_type, quantity, "
        "minimum_reserve, expiry_days) VALUES (?, ?, ?, ?, ?, ?)",
        stock,
    )

    # ---- demo users ----
    # Passwords come from env vars; if empty or missing, generate random ones and print once.
    demo_specs = [
        # username,    env_var,              role,             bank_id,    hospital_name
        ("hospital1",  "DEMO_PW_HOSPITAL",   "hospital_staff", None,       "St. John Hospital"),
        ("hospital2",  "DEMO_PW_HOSPITAL2",  "hospital_staff", None,       "City Hospital"),
        ("hospital3",  "DEMO_PW_HOSPITAL3",  "hospital_staff", None,       "Green Valley Hospital"),
        ("bank_001",   "DEMO_PW_BANK001",    "bank_staff",     "BANK_001", None),
        ("bank_002",   "DEMO_PW_BANK002",    "bank_staff",     "BANK_002", None),
        ("bank_003",   "DEMO_PW_BANK003",    "bank_staff",     "BANK_003", None),
        ("bank_004",   "DEMO_PW_BANK004",    "bank_staff",     "BANK_004", None),
        ("bank_005",   "DEMO_PW_BANK005",    "bank_staff",     "BANK_005", None),
        ("admin",      "DEMO_PW_ADMIN",      "admin",          None,       None),
    ]

    creds = []
    for uname, env_var, role, bank_id, hosp in demo_specs:
        env_pw = (os.getenv(env_var) or "").strip()
        if env_pw:
            pw = env_pw
            display_pw = "(from .env)"
        else:
            pw = secrets.token_urlsafe(10)
            display_pw = pw

        cur.execute(
            "INSERT INTO users (username, password_hash, role, bank_id, hospital_name) "
            "VALUES (?, ?, ?, ?, ?)",
            (uname, _hash_password(pw), role, bank_id, hosp),
        )
        scope = hosp or bank_id or "-"
        creds.append((uname, display_pw, role, scope))

    conn.commit()
    conn.close()

    # Print generated credentials exactly once (never stored in plaintext after this)
    print("\n=== BloodBridge demo accounts ===")
    print("(DEMO ONLY — do not use in production)\n")
    for uname, display_pw, role, scope in creds:
        print(f"  username={uname:<12} password={display_pw:<16} role={role:<15} scope={scope}")
    print("\nSet DEMO_PW_* env vars to fix these passwords across resets.\n")


if __name__ == "__main__":
    init_db()
    conn = get_connection()
    rows = conn.execute("""
        SELECT b.bank_name, i.blood_group, i.component_type,
               i.quantity, i.minimum_reserve, i.expiry_days
        FROM inventory i JOIN blood_banks b ON b.bank_id = i.bank_id
        ORDER BY b.bank_id, i.component_type
    """).fetchall()
    print("Database created. Stock:")
    for r in rows:
        print(f"  {r['bank_name']:<24} {r['component_type']:<17} {r['blood_group']:<4} "
              f"qty={r['quantity']:<3} reserve={r['minimum_reserve']} "
              f"expires in {r['expiry_days']} days")
    conn.close()

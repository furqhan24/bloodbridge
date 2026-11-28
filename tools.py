"""
tools.py — deterministic safety rules for BloodBridge.

IMPORTANT — CLINICAL DISCLAIMER:
  The plasma and platelet compatibility rules below are SIMPLIFIED for a
  student prototype only. They must be verified against a current clinical
  transfusion medicine reference before any real use. Red blood cell rules
  are also simplified (ABO only, no antibody screen). Do NOT use this code
  to make actual transfusion decisions.
"""

import re
import datetime
from database import get_connection, verify_password

# ---------------------------------------------------------------------------
# Component rules — keyed by component name.
# Each entry:
#   donors:  dict  recipient_group -> [safe donor groups]
#   min_expiry_days:  int   refuse stock expiring sooner than this
#   note:  str    clinical caveat
# ---------------------------------------------------------------------------
#
# IMPORTANT — CLINICAL DISCLAIMER (repeated):
#   These rules are simplified for a student prototype.
#   Verify against a clinical source before any real use.
#
# Red blood cells: standard ABO + Rh compatibility.
# Plasma: reverse ABO (Rh irrelevant); only the ABO letter matters.
#   Recipient O  <- O, A, B, AB
#   Recipient A  <- A, AB
#   Recipient B  <- B, AB
#   Recipient AB <- AB only
# Platelets: conservative identical ABO+Rh match only; short shelf life.

COMPONENT_RULES = {
    "red blood cells": {
        "donors": {
            "O-":  ["O-"],
            "O+":  ["O+", "O-"],
            "A-":  ["A-", "O-"],
            "A+":  ["A+", "A-", "O+", "O-"],
            "B-":  ["B-", "O-"],
            "B+":  ["B+", "B-", "O+", "O-"],
            "AB-": ["AB-", "A-", "B-", "O-"],
            "AB+": ["AB+", "AB-", "A+", "A-", "B+", "B-", "O+", "O-"],
        },
        "min_expiry_days": 3,
        "note": "Standard ABO+Rh red cell compatibility (simplified, no antibody screen).",
    },
    "plasma": {
        # Rh irrelevant for plasma — stored groups use ABO letter only (no +/-).
        # Recipient ABO determines which plasma ABO is safe.
        "donors": {
            # Rh-positive recipients
            "O+":  ["O", "A", "B", "AB"],
            "A+":  ["A", "AB"],
            "B+":  ["B", "AB"],
            "AB+": ["AB"],
            # Rh-negative recipients (same ABO rule)
            "O-":  ["O", "A", "B", "AB"],
            "A-":  ["A", "AB"],
            "B-":  ["B", "AB"],
            "AB-": ["AB"],
        },
        "min_expiry_days": 1,
        "note": "Simplified plasma ABO compatibility (Rh ignored). Student prototype only.",
    },
    "platelets": {
        # Conservative: identical ABO + Rh required.
        "donors": {
            "O-":  ["O-"],
            "O+":  ["O+"],
            "A-":  ["A-"],
            "A+":  ["A+"],
            "B-":  ["B-"],
            "B+":  ["B+"],
            "AB-": ["AB-"],
            "AB+": ["AB+"],
        },
        "min_expiry_days": 1,  # platelets have a very short shelf life
        "note": "Conservative identical ABO+Rh for platelets. Student prototype only.",
    },
}

SUPPORTED_COMPONENTS = set(COMPONENT_RULES.keys())

# Legacy alias kept for backwards compatibility
ABO_DONORS = COMPONENT_RULES["red blood cells"]["donors"]
MIN_EXPIRY_DAYS = COMPONENT_RULES["red blood cells"]["min_expiry_days"]

# Validation constants
MAX_UNITS = 50       # maximum sane single-request quantity


# ---------------------------------------------------------------------------
# Request validation (deterministic — Task 2)
# ---------------------------------------------------------------------------

VALID_BLOOD_GROUPS = set(ABO_DONORS.keys())  # the 8 canonical groups


def validate_request(parsed: dict, acting_user: dict | None = None) -> dict:
    """
    Deterministically validate the structured output from the Request Analysis Agent.
    Returns {"valid": True, "data": {...}} or
            {"valid": False, "missing": [...], "errors": {...}}.
    Fields: requesting_hospital, blood_group, component_type,
            quantity_requested, deadline_mins.
    If acting_user is hospital_staff, requesting_hospital is always overwritten
    with acting_user['hospital_name'] (ignoring any other hospital in the text).
    """
    errors = {}
    missing = []

    if acting_user and acting_user.get("role") == "hospital_staff":
        hospital = (acting_user.get("hospital_name") or "").strip()
    else:
        hospital = (parsed.get("requesting_hospital") or "").strip()
    if not hospital:
        missing.append("requesting_hospital")
        errors["requesting_hospital"] = "Hospital name is required."

    raw_group = parsed.get("blood_group")
    group = normalize_blood_group(raw_group) if raw_group else None
    if not group:
        missing.append("blood_group")
        errors["blood_group"] = f"Blood group '{raw_group}' is not recognised. Use e.g. O+, AB-, B positive."

    component = (parsed.get("component_type") or "").strip().lower()
    if component not in SUPPORTED_COMPONENTS:
        missing.append("component_type")
        errors["component_type"] = (
            f"'{component}' is not a supported component. "
            f"Supported: {', '.join(sorted(SUPPORTED_COMPONENTS))}."
        )

    qty = parsed.get("quantity_requested")
    try:
        qty = int(qty)
        if qty <= 0 or qty > MAX_UNITS:
            errors["quantity_requested"] = f"Quantity must be 1–{MAX_UNITS}. Got {qty}."
            missing.append("quantity_requested")
    except (TypeError, ValueError):
        missing.append("quantity_requested")
        errors["quantity_requested"] = "Quantity must be a positive integer."

    deadline = parsed.get("deadline_mins")
    try:
        deadline = float(deadline)
        if deadline <= 0:
            errors["deadline_mins"] = "Deadline must be a positive number."
            missing.append("deadline_mins")
    except (TypeError, ValueError):
        missing.append("deadline_mins")
        errors["deadline_mins"] = "Deadline (in minutes) must be provided."

    if missing:
        return {"valid": False, "missing": missing, "errors": errors}

    return {
        "valid": True,
        "data": {
            "requesting_hospital": hospital,
            "blood_group": group,
            "component_type": component,
            "quantity_requested": int(qty),
            "deadline_mins": float(deadline),
        },
    }


# ---------------------------------------------------------------------------
# Blood group normalisation
# ---------------------------------------------------------------------------

def normalize_blood_group(text):
    """'O-positive', 'b positive', 'O neg', 'B+', 'AB' -> 'O+', 'B+', 'O-', 'B+', or None.
    For plasma inventory we also accept bare ABO letters without Rh (returned as-is)."""
    if text is None:
        return None
    t = str(text).strip().upper()

    # Bare ABO letter for plasma inventory (no Rh part)
    if t in ("A", "B", "O", "AB"):
        return t

    m = re.match(
        r"\s*(AB|A|B|O)[\s\-]*(POS(?:ITIVE)?|NEG(?:ATIVE)?|\+|-)\s*$", t
    )
    if not m:
        return None
    sign = "+" if m.group(2) == "+" or m.group(2).startswith("POS") else "-"
    return m.group(1) + sign


# ---------------------------------------------------------------------------
# Inventory
# ---------------------------------------------------------------------------

def get_inventory(component="red blood cells"):
    """Every stock row joined with its bank details."""
    conn = get_connection()
    rows = conn.execute("""
        SELECT b.bank_id, b.bank_name, b.dist_km, b.speed_kmh,
               i.blood_group, i.component_type, i.quantity,
               i.minimum_reserve, i.expiry_days
        FROM inventory i JOIN blood_banks b ON b.bank_id = i.bank_id
        WHERE i.component_type = ?
    """, (component,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Compatibility
# ---------------------------------------------------------------------------

def is_compatible(recipient_group, donor_group, component="red blood cells"):
    """Check if donor_group blood is compatible with recipient_group for the given component."""
    rules = COMPONENT_RULES.get(component, {})
    donors = rules.get("donors", {})
    return donor_group in donors.get(recipient_group, [])


# ---------------------------------------------------------------------------
# Logistics
# ---------------------------------------------------------------------------

def travel_time_mins(dist_km, speed_kmh):
    return round(dist_km / speed_kmh * 60)


# ---------------------------------------------------------------------------
# Candidate ranking (deterministic safety rules)
# ---------------------------------------------------------------------------

def find_candidates(blood_group, units, deadline_mins, component="red blood cells"):
    """Run every safety check and return ALL stock rows with a pass/fail
    and a reason. Passing rows come first, best match first."""
    recipient = normalize_blood_group(blood_group)
    if recipient is None:
        return {"error": f"Could not understand blood group '{blood_group}'"}

    rules = COMPONENT_RULES.get(component)
    if rules is None:
        return {"error": f"Unsupported component '{component}'"}

    min_expiry = rules["min_expiry_days"]

    results = []
    for row in get_inventory(component):
        available = row["quantity"] - row["minimum_reserve"]
        eta = travel_time_mins(row["dist_km"], row["speed_kmh"])
        donor_group = row["blood_group"]

        reason = None
        if not is_compatible(recipient, donor_group, component):
            reason = f"Incompatible ({donor_group} cannot go to {recipient} for {component})"
        elif row["expiry_days"] < min_expiry:
            reason = f"Expires in {row['expiry_days']} days (minimum {min_expiry} for {component})"
        elif available < units:
            reason = f"Only {available} units free after reserve (need {units})"
        elif eta > deadline_mins:
            reason = f"ETA {eta} mins exceeds deadline of {deadline_mins} mins"

        results.append({
            "bank_id": row["bank_id"],
            "bank_name": row["bank_name"],
            "blood_group": donor_group,
            "match_type": "exact" if donor_group == recipient else "substitute",
            "available_units": available,
            "expiry_days": row["expiry_days"],
            "eta_mins": eta,
            "passed": reason is None,
            "reject_reason": reason,
        })

    # passing first; then exact before substitute (save O-); then shortest ETA; then freshest
    results.sort(key=lambda r: (
        not r["passed"],
        r["match_type"] != "exact",
        r["eta_mins"],
        -r["expiry_days"],
    ))
    return {
        "recipient_group": recipient,
        "units": units,
        "deadline_mins": deadline_mins,
        "component": component,
        "candidates": results,
    }


# ---------------------------------------------------------------------------
# Transfer creation (re-validates before inserting)
# ---------------------------------------------------------------------------

def create_validated_transfer(hospital, recipient_group, units,
                               deadline_mins, bank_id, donor_group,
                               component="red blood cells",
                               acting_user: dict | None = None,
                               request_ref: str | None = None):
    """Creates a PENDING transfer, but only if the chosen bank/blood group
    really passes every safety check. Nothing is deducted until a human approves."""
    import uuid

    if acting_user and acting_user.get("role") == "hospital_staff":
        hospital = (acting_user.get("hospital_name") or "").strip()
        if not hospital:
            return {"error": "hospital_staff user has no hospital_name configured."}

    check = find_candidates(recipient_group, units, deadline_mins, component)
    if "error" in check:
        return {"error": check["error"]}

    match = [c for c in check["candidates"]
             if c["bank_id"] == bank_id
             and c["blood_group"] == donor_group
             and c["passed"]]
    if not match:
        return {"error": "That bank did not pass the safety checks. "
                         "Transfer NOT created."}
    c = match[0]

    transfer_id = "TRF-" + uuid.uuid4().hex[:6].upper()
    conn = get_connection()
    conn.execute(
        "INSERT INTO transfers (transfer_id, hospital, source_bank, blood_group, "
        "component, units, eta_mins, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (transfer_id, hospital, bank_id, donor_group, component,
         units, c["eta_mins"], "PENDING_HUMAN_APPROVAL"),
    )
    _write_audit(
        conn,
        acting_user.get("username") if acting_user else None,
        "TRANSFER_CREATED",
        transfer_id,
        format_transfer_created_detail(
            request_ref, units, donor_group, component, bank_id, c["eta_mins"], hospital
        ),
    )
    conn.commit()
    conn.close()

    return {
        "transfer_id": transfer_id,
        "status": "PENDING_HUMAN_APPROVAL",
        "source_bank": f"{c['bank_name']} ({bank_id})",
        "blood_group": donor_group,
        "component": component,
        "units": units,
        "eta_mins": c["eta_mins"],
    }


# ---------------------------------------------------------------------------
# Transfer retrieval
# ---------------------------------------------------------------------------

def get_transfer(transfer_id, acting_user: dict | None = None):
    conn = get_connection()
    row = conn.execute("""
        SELECT t.*, b.bank_name FROM transfers t
        LEFT JOIN blood_banks b ON b.bank_id = t.source_bank
        WHERE t.transfer_id = ?""", (transfer_id,)).fetchone()
    conn.close()
    if not row:
        return None
    d = dict(row)
    if acting_user and acting_user.get("role") == "hospital_staff":
        if d.get("hospital") != acting_user.get("hospital_name"):
            return None
    return d


def get_transfers(limit=20, acting_user: dict | None = None):
    conn = get_connection()
    if acting_user and acting_user.get("role") == "hospital_staff":
        hosp = acting_user.get("hospital_name") or ""
        rows = conn.execute("""
            SELECT t.transfer_id, t.hospital, b.bank_name, t.blood_group,
                   t.component, t.units, t.eta_mins, t.status,
                   t.created_at, t.approved_by, t.approved_at
            FROM transfers t LEFT JOIN blood_banks b ON b.bank_id = t.source_bank
            WHERE t.hospital = ?
            ORDER BY t.rowid DESC LIMIT ?""", (hosp, limit)).fetchall()
    else:
        rows = conn.execute("""
            SELECT t.transfer_id, t.hospital, b.bank_name, t.blood_group,
                   t.component, t.units, t.eta_mins, t.status,
                   t.created_at, t.approved_by, t.approved_at
            FROM transfers t LEFT JOIN blood_banks b ON b.bank_id = t.source_bank
            ORDER BY t.rowid DESC LIMIT ?""", (limit,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_pending_transfers_for(user: dict | None) -> list[dict]:
    """Return PENDING_HUMAN_APPROVAL transfers that `user` is authorised to act on.
    - bank_staff: only transfers where source_bank == user['bank_id']
    - admin: all pending transfers
    - hospital_staff (or None): []
    """
    if not user:
        return []
    role = user.get("role")
    if role == "admin":
        conn = get_connection()
        rows = conn.execute("""
            SELECT t.*, b.bank_name FROM transfers t
            LEFT JOIN blood_banks b ON b.bank_id = t.source_bank
            WHERE t.status = 'PENDING_HUMAN_APPROVAL'
            ORDER BY t.rowid DESC
        """).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    if role == "bank_staff":
        bank_id = user.get("bank_id")
        if not bank_id:
            return []
        conn = get_connection()
        rows = conn.execute("""
            SELECT t.*, b.bank_name FROM transfers t
            LEFT JOIN blood_banks b ON b.bank_id = t.source_bank
            WHERE t.status = 'PENDING_HUMAN_APPROVAL' AND t.source_bank = ?
            ORDER BY t.rowid DESC
        """, (bank_id,)).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    return []


# ---------------------------------------------------------------------------
# Permission helpers
# ---------------------------------------------------------------------------

def _can_approve(user: dict, transfer: dict) -> bool:
    """Return True iff user is authorised to approve/reject this transfer."""
    role = user.get("role")
    if role == "admin":
        return True
    if role == "bank_staff":
        return user.get("bank_id") == transfer.get("source_bank")
    return False  # hospital_staff cannot approve


def _truncate(text: str | None, max_len: int = 80) -> str:
    """Collapse newlines/tabs and truncate free text to a safe length."""
    s = " ".join(str(text or "").split())
    if len(s) > max_len:
        return s[: max_len - 3] + "..."
    return s


def make_request_ref() -> str:
    """Generate a short request reference such as REQ-1A2B3C."""
    import uuid
    return "REQ-" + uuid.uuid4().hex[:6].upper()


def format_request_submitted_detail(req_ref: str, data: dict) -> str:
    hosp = _truncate(data.get("requesting_hospital"), 60)
    qty = int(data.get("quantity_requested") or 0)
    bg = data.get("blood_group") or ""
    comp = data.get("component_type") or ""
    dl = int(round(float(data.get("deadline_mins") or 0)))
    return f"{req_ref} | {hosp} | {qty} x {bg} {comp} | deadline {dl} min"


def format_transfer_created_detail(
    req_ref: str | None,
    units: int,
    blood_group: str,
    component: str,
    bank_id: str,
    eta_mins: int,
    hospital: str,
) -> str:
    prefix = f"{req_ref} | " if req_ref else ""
    hosp = _truncate(hospital, 60)
    return f"{prefix}{int(units)} x {blood_group} {component} | source {bank_id} | ETA {int(eta_mins)} min | hospital {hosp}"


def format_transfer_decision_detail(transfer: dict) -> str:
    hosp = _truncate(transfer.get("hospital"), 60)
    return (
        f"{hosp} | {transfer.get('units')} x {transfer.get('blood_group')} "
        f"{transfer.get('component')} | source {transfer.get('source_bank')}"
    )


def _write_audit(conn, username, action, transfer_id=None, detail=None):
    safe_detail = _truncate(detail, 240) if detail is not None else None
    conn.execute(
        "INSERT INTO audit_log (username, action, transfer_id, detail) "
        "VALUES (?, ?, ?, ?)",
        (username, action, transfer_id, safe_detail),
    )


def log_request_submitted(username: str, data: dict, req_ref: str | None = None) -> str:
    """Write a REQUEST_SUBMITTED audit entry and return the request reference."""
    ref = req_ref or make_request_ref()
    conn = get_connection()
    _write_audit(conn, username, "REQUEST_SUBMITTED", detail=format_request_submitted_detail(ref, data))
    conn.commit()
    conn.close()
    return ref


def log_logout(username: str):
    """Write a LOGOUT audit entry."""
    conn = get_connection()
    _write_audit(conn, username, "LOGOUT", detail="User logged out")
    conn.commit()
    conn.close()


def sanitize_csv_cell(value) -> str:
    """Neutralize spreadsheet formula injection (=, +, -, @, tab, CR)."""
    if value is None:
        return ""
    s = str(value)
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s


def dataframe_to_safe_csv(df) -> str:
    """Return a CSV string with every cell sanitized against formula injection."""
    safe_df = df.copy()
    for col in safe_df.columns:
        safe_df[col] = safe_df[col].apply(sanitize_csv_cell)
    safe_df.columns = [sanitize_csv_cell(c) for c in safe_df.columns]
    return safe_df.to_csv(index=False)


# ---------------------------------------------------------------------------
# Approval / Rejection (authorization enforced here, not only in UI)
# ---------------------------------------------------------------------------

def approve_transfer(transfer_id, acting_user: dict):
    """Human approval: re-check the stock, deduct it, mark APPROVED.
    acting_user must be a dict with 'username', 'role', and optionally 'bank_id'.
    """
    conn = get_connection()
    try:
        t = conn.execute("SELECT * FROM transfers WHERE transfer_id = ?",
                         (transfer_id,)).fetchone()
        if t is None:
            return {"error": "Transfer not found."}
        t = dict(t)
        if t["status"] != "PENDING_HUMAN_APPROVAL":
            return {"error": f"This transfer is already {t['status']}."}

        if not _can_approve(acting_user, t):
            reason = (
                f"Denied: role {acting_user.get('role')} "
                f"(bank {acting_user.get('bank_id') or '-'}) cannot approve {t.get('source_bank')}"
            )
            _write_audit(conn, acting_user.get("username"), "APPROVE_DENIED",
                         transfer_id, reason)
            conn.commit()
            return {"error": "You do not have permission to approve this transfer."}

        stock = conn.execute(
            "SELECT id, quantity, minimum_reserve, expiry_days FROM inventory "
            "WHERE bank_id = ? AND blood_group = ? AND component_type = ?",
            (t["source_bank"], t["blood_group"], t["component"])).fetchone()
        if stock is None:
            return {"error": "That stock no longer exists."}

        component = t["component"]
        from database import get_connection as _gc  # noqa — same module cycle avoidance
        min_expiry = COMPONENT_RULES.get(component, {}).get("min_expiry_days", MIN_EXPIRY_DAYS)

        free = stock["quantity"] - stock["minimum_reserve"]
        if free < t["units"] or stock["expiry_days"] < min_expiry:
            return {"error": f"Stock changed since this was recommended "
                             f"(only {free} free units now, expiry={stock['expiry_days']}d). "
                             f"Reject it and run the request again."}

        now_utc = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        conn.execute("UPDATE inventory SET quantity = quantity - ? WHERE id = ?",
                     (t["units"], stock["id"]))
        conn.execute(
            "UPDATE transfers SET status='APPROVED', approved_by=?, approved_at=? "
            "WHERE transfer_id=?",
            (acting_user.get("username"), now_utc, transfer_id),
        )
        _write_audit(conn, acting_user.get("username"), "APPROVED", transfer_id,
                     format_transfer_decision_detail(t))
        conn.commit()
        return {"message": f"Approved. {t['units']} units reserved from "
                           f"{t['source_bank']} and stock updated."}
    finally:
        conn.close()


def reject_transfer(transfer_id, acting_user: dict):
    """Reject a pending transfer. acting_user must be authorized."""
    conn = get_connection()
    try:
        t = conn.execute("SELECT * FROM transfers WHERE transfer_id = ?",
                         (transfer_id,)).fetchone()
        if t is None:
            return {"error": "Transfer not found."}
        t = dict(t)
        if t["status"] != "PENDING_HUMAN_APPROVAL":
            return {"error": f"This transfer is already {t['status']}."}

        if not _can_approve(acting_user, t):
            reason = (
                f"Denied: role {acting_user.get('role')} "
                f"(bank {acting_user.get('bank_id') or '-'}) cannot reject {t.get('source_bank')}"
            )
            _write_audit(conn, acting_user.get("username"), "REJECT_DENIED",
                         transfer_id, reason)
            conn.commit()
            return {"error": "You do not have permission to reject this transfer."}

        conn.execute("UPDATE transfers SET status='REJECTED' WHERE transfer_id=?",
                     (transfer_id,))
        _write_audit(conn, acting_user.get("username"), "REJECTED", transfer_id,
                     format_transfer_decision_detail(t))
        conn.commit()
        return {"message": "Rejected. No stock was changed."}
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Auth helpers (login, lockout)
# ---------------------------------------------------------------------------

# In-memory failed-login counter { username: [timestamp, ...] }
_failed_logins: dict = {}
_LOCKOUT_WINDOW_SECS = 300   # 5 minutes sliding window
_MAX_FAILURES = 5


def _prune_failures(username: str):
    """Remove old entries outside the lockout window."""
    cutoff = datetime.datetime.now(datetime.timezone.utc).timestamp() - _LOCKOUT_WINDOW_SECS
    _failed_logins[username] = [t for t in _failed_logins.get(username, []) if t > cutoff]


def is_locked_out(username: str) -> bool:
    _prune_failures(username)
    return len(_failed_logins.get(username, [])) >= _MAX_FAILURES


def authenticate(username: str, password: str) -> dict | None:
    """Verify credentials. Returns user dict on success, None on failure.
    Records login failures in memory (lockout) and in audit_log.
    """
    _prune_failures(username)
    if is_locked_out(username):
        # Don't even query the DB while locked out — but log the attempt
        conn = get_connection()
        _write_audit(conn, username, "LOGIN_LOCKED", detail="Too many failures")
        conn.commit()
        conn.close()
        return None

    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM users WHERE username = ?", (username,)
        ).fetchone()

        if row is None or not verify_password(row["password_hash"], password):
            # Record failure
            _failed_logins.setdefault(username, []).append(
                datetime.datetime.now(datetime.timezone.utc).timestamp()
            )
            _write_audit(conn, username, "LOGIN_FAILED", detail="Bad credentials")
            if len(_failed_logins[username]) >= _MAX_FAILURES:
                _write_audit(
                    conn, username, "LOGIN_LOCKED",
                    detail=f"{_MAX_FAILURES} failed attempts; account locked",
                )
            conn.commit()
            return None

        # Success — reset failure count
        _failed_logins.pop(username, None)
        _write_audit(conn, username, "LOGIN_SUCCESS")
        conn.commit()
        return dict(row)
    finally:
        conn.close()


def get_audit_log(limit=50):
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    out = find_candidates("O positive", units=8, deadline_mins=30)
    print("Recipient:", out["recipient_group"])
    for c in out["candidates"]:
        status = "PASS" if c["passed"] else "FAIL"
        print(f"{status}  {c['bank_name']:<24} {c['blood_group']:<4} "
              f"{c['match_type']:<10} eta={c['eta_mins']:>2}m  "
              f"{c['reject_reason'] or ''}")

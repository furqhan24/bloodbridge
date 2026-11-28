"""
notify.py — notification dispatch for BloodBridge.

Default provider: "simulated" — marks SENT_SIMULATED, no credentials needed.
Optional real providers (enabled only when env vars present):
  SMTP: SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, SMTP_FROM
  Telegram: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID

Failures in sending do NOT roll back approvals. Errors are recorded on the
notification row and surfaced in the UI.

NOTE: No patient-identifying information is included in notifications.
"""

import datetime
import os
import smtplib
import email.message
from database import get_connection


# ---------------------------------------------------------------------------
# DB helpers
# ---------------------------------------------------------------------------

def save_draft(transfer_id: str, recipient_type: str, recipient: str,
               channel: str, subject: str, body: str) -> int:
    """Persist a DRAFT notification. Returns the row id."""
    conn = get_connection()
    cur = conn.execute(
        "INSERT INTO notifications (transfer_id, recipient_type, recipient, "
        "channel, subject, body, status) VALUES (?, ?, ?, ?, ?, ?, 'DRAFT')",
        (transfer_id, recipient_type, recipient, channel, subject, body),
    )
    row_id = cur.lastrowid
    conn.commit()
    conn.close()
    return row_id


def get_notifications(transfer_id: str | None = None, limit: int = 100):
    conn = get_connection()
    if transfer_id:
        rows = conn.execute(
            "SELECT * FROM notifications WHERE transfer_id = ? ORDER BY id",
            (transfer_id,),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM notifications ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def _update_notification(notif_id: int, status: str, error: str | None = None):
    sent_at = None
    if status.startswith("SENT"):
        sent_at = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn = get_connection()
    conn.execute(
        "UPDATE notifications SET status=?, sent_at=?, error=? WHERE id=?",
        (status, sent_at, error, notif_id),
    )
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# Sending providers
# ---------------------------------------------------------------------------

def _send_simulated(notif: dict):
    _update_notification(notif["id"], "SENT_SIMULATED")


def _send_smtp(notif: dict):
    host = os.getenv("SMTP_HOST", "")
    port = int(os.getenv("SMTP_PORT", "587"))
    user = os.getenv("SMTP_USER", "")
    password = os.getenv("SMTP_PASSWORD", "")
    from_addr = os.getenv("SMTP_FROM", user)

    if not host or not user:
        raise RuntimeError("SMTP_HOST / SMTP_USER not configured")

    msg = email.message.EmailMessage()
    msg["Subject"] = notif.get("subject", "(no subject)")
    msg["From"] = from_addr
    msg["To"] = notif["recipient"]
    msg.set_content(notif["body"])

    with smtplib.SMTP(host, port, timeout=10) as s:
        s.ehlo()
        s.starttls()
        s.login(user, password)
        s.send_message(msg)


def _send_telegram(notif: dict):
    import urllib.request, urllib.parse, json  # noqa stdlib
    token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "")
    if not token or not chat_id:
        raise RuntimeError("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not configured")

    text = f"*{notif.get('subject', '')}*\n\n{notif['body']}"
    payload = json.dumps({"chat_id": chat_id, "text": text, "parse_mode": "Markdown"}).encode()
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=payload,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        if resp.status != 200:
            raise RuntimeError(f"Telegram returned {resp.status}")


def _dispatch(notif: dict) -> tuple[str, str, str | None]:
    """Choose the right provider and send. Errors are caught and recorded.
    Returns (status, provider_used, error_or_none).
    """
    channel = notif.get("channel", "simulated")
    try:
        if channel == "email" and os.getenv("SMTP_HOST"):
            _send_smtp(notif)
            _update_notification(notif["id"], "SENT_EMAIL")
            return ("SENT_EMAIL", "email", None)
        elif channel == "telegram" and os.getenv("TELEGRAM_BOT_TOKEN"):
            _send_telegram(notif)
            _update_notification(notif["id"], "SENT_TELEGRAM")
            return ("SENT_TELEGRAM", "telegram", None)
        else:
            _send_simulated(notif)
            return ("SENT_SIMULATED", "simulated", None)
    except Exception as exc:
        err = str(exc)
        _update_notification(notif["id"], "FAILED", err)
        return ("FAILED", channel, err)


# ---------------------------------------------------------------------------
# Public interface
# ---------------------------------------------------------------------------

def send_notifications_for_transfer(transfer_id: str, acting_user: dict | None = None):
    """
    Called after a transfer is APPROVED.
    Dispatches all DRAFT notifications for this transfer.
    Failures do NOT raise — they are recorded on the row.
    Writes one NOTIFICATIONS_SENT audit entry.
    """
    import tools as bb

    rows = get_notifications(transfer_id)
    drafts = [n for n in rows if n["status"] == "DRAFT"]
    providers = []
    errors = []
    sent_count = 0

    for notif in drafts:
        status, provider, err = _dispatch(notif)
        if provider not in providers:
            providers.append(provider)
        if status == "FAILED":
            errors.append(bb._truncate(err, 60))
        else:
            sent_count += 1

    prov_str = ", ".join(providers) if providers else "none"
    detail = f"{len(drafts)} message(s) ({sent_count} sent, {len(errors)} failed) | provider {prov_str}"
    if errors:
        detail += f" | error: {'; '.join(errors)}"

    conn = get_connection()
    bb._write_audit(
        conn,
        acting_user.get("username") if acting_user else None,
        "NOTIFICATIONS_SENT",
        transfer_id,
        detail,
    )
    conn.commit()
    conn.close()


def cancel_notifications_for_transfer(transfer_id: str, acting_user: dict | None = None):
    """
    Called after a transfer is REJECTED.
    Marks all DRAFT notifications CANCELLED — nothing is sent.
    Writes one NOTIFICATIONS_CANCELLED audit entry.
    """
    import tools as bb

    conn = get_connection()
    cur = conn.execute(
        "UPDATE notifications SET status='CANCELLED' "
        "WHERE transfer_id=? AND status='DRAFT'",
        (transfer_id,),
    )
    cancelled = cur.rowcount
    bb._write_audit(
        conn,
        acting_user.get("username") if acting_user else None,
        "NOTIFICATIONS_CANCELLED",
        transfer_id,
        f"{cancelled} draft(s) cancelled",
    )
    conn.commit()
    conn.close()

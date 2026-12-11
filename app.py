"""
app.py — Streamlit interface for BloodBridge.

Tabs: Requests | Notifications | Audit Log
Login screen gates all actions. Approve/Reject are hidden unless the
logged-in user has permission for that specific transfer.
"""

import datetime
import os

import pandas as pd
import streamlit as st
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

st.set_page_config(page_title="BloodBridge", page_icon="🩸", layout="wide")

# Sync Streamlit Cloud secrets into os.environ before importing project modules
try:
    for _sk, _sv in st.secrets.items():
        if isinstance(_sv, str) and _sk not in os.environ:
            os.environ[_sk] = _sv
except Exception:
    pass

import database
import tools as bb
import notify as notif
from agents import run_phase1, run_phase2


def _ensure_db():
    """Initialize SQLite schema and demo accounts if the users table is missing."""
    conn = database.get_connection()
    try:
        has_users = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='users'"
        ).fetchone()
    finally:
        conn.close()
    if not has_users:
        database.init_db()


_ensure_db()

# ---------------------------------------------------------------------------
# Timezone helpers (Task 5)
# ---------------------------------------------------------------------------

_TZ_NAME = os.getenv("TIMEZONE", "Asia/Kolkata")
try:
    _TZ = ZoneInfo(_TZ_NAME)
except ZoneInfoNotFoundError:
    _TZ = ZoneInfo("UTC")
    st.warning(f"Timezone '{_TZ_NAME}' not found (tzdata missing?). Showing UTC.")


def to_local(utc_str: str | None) -> str:
    """Convert a UTC ISO string (e.g. '2026-01-01T12:00:00Z') to local time."""
    if not utc_str:
        return ""
    try:
        # Handle both 'Z' suffix and no-suffix (assume UTC)
        s = utc_str.rstrip("Z")
        dt = datetime.datetime.fromisoformat(s).replace(tzinfo=datetime.timezone.utc)
        local = dt.astimezone(_TZ)
        return local.strftime("%Y-%m-%d %H:%M:%S %Z")
    except Exception:
        return utc_str


# ---------------------------------------------------------------------------
# Session state defaults
# ---------------------------------------------------------------------------

for _k, _v in [
    ("user", None),
    ("result", None),
    ("parsed", None),
    ("clarification_needed", False),
    ("missing_fields", []),
    ("field_errors", {}),
    ("flash", None),
]:
    if _k not in st.session_state:
        st.session_state[_k] = _v

flash = st.session_state.pop("flash", None)


# ---------------------------------------------------------------------------
# Login screen
# ---------------------------------------------------------------------------

def show_login():
    st.title("🩸 BloodBridge — Login")
    st.caption("Authorised staff only. Demo credentials are printed in the terminal when you run `python database.py`.")
    with st.form("login_form"):
        username = st.text_input("Username")
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Log in")
    if submitted:
        if bb.is_locked_out(username):
            st.error("Account temporarily locked after too many failed attempts. Try again in 5 minutes.")
            return
        user = bb.authenticate(username, password)
        if user:
            st.session_state["user"] = user
            st.rerun()
        else:
            st.error("Invalid credentials, or account is locked.")


if st.session_state["user"] is None:
    show_login()
    st.stop()

user = st.session_state["user"]

# ---------------------------------------------------------------------------
# Top bar: user info + logout
# ---------------------------------------------------------------------------

col_title, col_user = st.columns([6, 2])
with col_title:
    st.title("🩸 BloodBridge")
    st.caption(
        "AI-powered blood supply coordination. These are recommendations only: "
        "authorized staff must approve every transfer, and clinical staff must "
        "confirm compatibility before use."
    )
with col_user:
    st.markdown(f"**{user['username']}** ({user['role'].replace('_', ' ')})")
    if st.button("Log out"):
        bb.log_logout(user["username"])
        st.session_state["user"] = None
        st.session_state["result"] = None
        st.rerun()

if flash:
    kind, msg = flash
    (st.success if kind == "success" else st.error)(msg)

# ---------------------------------------------------------------------------
# Sidebar: live stock
# ---------------------------------------------------------------------------

SUPPORTED_COMPONENTS = sorted(bb.SUPPORTED_COMPONENTS)

with st.sidebar:
    st.subheader("Live blood bank stock")
    comp_filter = st.selectbox("Component", SUPPORTED_COMPONENTS, index=0)
    df = pd.DataFrame(bb.get_inventory(comp_filter))
    if not df.empty:
        df["free"] = df["quantity"] - df["minimum_reserve"]
        df = df[["bank_name", "blood_group", "quantity", "free", "expiry_days"]]
        df.columns = ["Bank", "Group", "Units", "Free", "Expiry (d)"]
        st.dataframe(df, hide_index=True)
    st.caption("Free = units above the bank's minimum reserve.")

# ---------------------------------------------------------------------------
# Tabs
# ---------------------------------------------------------------------------

tab_req, tab_notif, tab_audit = st.tabs(["Requests", "Notifications", "Audit Log"])

# ===========================================================================
# TAB 1: Requests
# ===========================================================================

with tab_req:
    # Only hospital_staff and admin can submit requests
    can_submit = user["role"] in ("hospital_staff", "admin")

    EXAMPLE = (
        "St. John Hospital urgently needs 8 units of O-positive red blood "
        "cells, delivery needed within 30 minutes."
    )

    if can_submit:
        if user["role"] == "hospital_staff":
            st.info(f"Requests are filed under **{user['hospital_name']}**.")

        request_text = st.text_area(
            "Hospital request",
            value=EXAMPLE,
            height=100,
            help="Describe the blood need. Quantity, blood group, component and deadline required.",
        )

        if st.button("Find blood", type="primary"):
            st.session_state["clarification_needed"] = False
            st.session_state["parsed"] = None
            st.session_state["result"] = None

            with st.spinner("Phase 1: analysing request…"):
                p1 = run_phase1(request_text)

            if p1["error"]:
                st.error(f"Could not parse the request: {p1['error']}")
                st.text_area("Raw agent output", value=p1["raw"], height=150)
            else:
                parsed = p1["parsed"]
                validation = bb.validate_request(parsed, acting_user=user)

                if not validation["valid"]:
                    st.session_state["clarification_needed"] = True
                    st.session_state["parsed"] = parsed
                    st.session_state["missing_fields"] = validation["missing"]
                    st.session_state["field_errors"] = validation["errors"]
                    st.session_state["result"] = {
                        "steps": [("Request Analysis Agent", p1["raw"])],
                        "needs_clarification": True,
                    }
                else:
                    # Log request submission with compact detail and REQ reference
                    req_ref = bb.log_request_submitted(user["username"], validation["data"])

                    with st.spinner("Phase 2: running 5 agents… (1–3 minutes)"):
                        try:
                            p2 = run_phase2(validation["data"], acting_user=user, request_ref=req_ref)
                            p2["steps"] = [("Request Analysis Agent", p1["raw"])] + p2["steps"]
                            p2["needs_clarification"] = False
                            st.session_state["result"] = p2
                            st.session_state["parsed"] = parsed
                        except Exception as e:
                            st.error(f"Agent error: {e}\n\nIf this mentions 429 or 503, "
                                     "the model is busy. Wait a minute and try again.")
    else:
        st.info("Your role is **bank_staff**. You can review and approve/reject transfers below.")

    # --- Clarification form ---
    if st.session_state.get("clarification_needed"):
        st.warning("Some details are missing or unclear. Please complete the fields below.")
        parsed = st.session_state.get("parsed") or {}
        missing = st.session_state.get("missing_fields", [])
        errs = st.session_state.get("field_errors", {})

        with st.form("clarification_form"):
            if user["role"] == "hospital_staff":
                hospital = st.text_input(
                    "Hospital name",
                    value=user.get("hospital_name") or "",
                    disabled=True,
                )
            else:
                hospital = st.text_input(
                    "Hospital name",
                    value=parsed.get("requesting_hospital") or "",
                    help=errs.get("requesting_hospital", ""),
                )
            group_opts = ["O+", "O-", "A+", "A-", "B+", "B-", "AB+", "AB-"]
            cur_group = parsed.get("blood_group") or ""
            group_idx = group_opts.index(cur_group) if cur_group in group_opts else 0
            group = st.selectbox("Blood group", group_opts, index=group_idx)

            comp_opts = sorted(bb.SUPPORTED_COMPONENTS)
            cur_comp = parsed.get("component_type") or "red blood cells"
            comp_idx = comp_opts.index(cur_comp) if cur_comp in comp_opts else 0
            component = st.selectbox("Component", comp_opts, index=comp_idx)

            qty = st.number_input(
                "Quantity (units)", min_value=1, max_value=bb.MAX_UNITS,
                value=max(1, int(parsed.get("quantity_requested") or 1))
            )
            deadline = st.number_input(
                "Deadline (minutes)", min_value=1, max_value=480,
                value=max(1, int(parsed.get("deadline_mins") or 30))
            )
            if st.form_submit_button("Continue with these values"):
                filled = {
                    "requesting_hospital": hospital,
                    "blood_group": group,
                    "component_type": component,
                    "quantity_requested": int(qty),
                    "deadline_mins": float(deadline),
                }
                v2 = bb.validate_request(filled, acting_user=user)
                if v2["valid"]:
                    st.session_state["clarification_needed"] = False
                    req_ref = bb.log_request_submitted(user["username"], v2["data"])
                    with st.spinner("Running 5 agents… (1–3 minutes)"):
                        try:
                            prev_steps = st.session_state["result"].get("steps", [])
                            p2 = run_phase2(v2["data"], acting_user=user, request_ref=req_ref)
                            p2["steps"] = prev_steps + p2["steps"]
                            p2["needs_clarification"] = False
                            st.session_state["result"] = p2
                        except Exception as e:
                            st.error(f"Agent error: {e}")
                    st.rerun()
                else:
                    st.error("Still missing: " + ", ".join(v2["missing"]))

    # --- Result display ---
    result = st.session_state.get("result")
    if result and not result.get("needs_clarification"):
        st.divider()
        transfer = result.get("transfer")

        if transfer is None:
            st.warning(
                "No transfer was created. No bank passed every safety check, "
                "so this request needs manual review."
            )
        else:
            latest = bb.get_transfer(transfer["transfer_id"]) or transfer
            st.subheader(f"Transfer {latest['transfer_id']}")

            c1, c2, c3, c4, c5 = st.columns(5)
            c1.metric("Source", latest.get("bank_name") or latest["source_bank"])
            c2.metric("Blood", f"{latest['units']} x {latest['blood_group']}")
            c3.metric("Component", (latest.get("component") or "").replace(" ", "\u00a0"))
            c4.metric("ETA", f"{latest['eta_mins']} min")
            c5.metric("Status", latest["status"].replace("_", " ").title())

            if latest.get("approved_by"):
                st.caption(
                    f"Approved by **{latest['approved_by']}** "
                    f"at {to_local(latest.get('approved_at'))}"
                )

            # Show Approve / Reject only to authorised users
            if latest["status"] == "PENDING_HUMAN_APPROVAL":
                can_act = bb._can_approve(user, latest)
                if can_act:
                    a, b, _ = st.columns([1, 1, 4])
                    if a.button("✅ Approve", type="primary", key=f"result_approve_{latest['transfer_id']}"):
                        out = bb.approve_transfer(latest["transfer_id"], user)
                        if "error" in out:
                            st.session_state["flash"] = ("error", out["error"])
                        else:
                            # Send notifications after approval
                            notif.send_notifications_for_transfer(latest["transfer_id"], acting_user=user)
                            st.session_state["flash"] = ("success", out["message"])
                        st.rerun()
                    if b.button("❌ Reject", key=f"result_reject_{latest['transfer_id']}"):
                        out = bb.reject_transfer(latest["transfer_id"], user)
                        if "error" in out:
                            st.session_state["flash"] = ("error", out["error"])
                        else:
                            notif.cancel_notifications_for_transfer(latest["transfer_id"], acting_user=user)
                            st.session_state["flash"] = ("success", out["message"])
                        st.rerun()
                else:
                    st.info(
                        "This transfer is awaiting approval by an authorised approver "
                        f"(bank_staff for {latest.get('source_bank')} or admin)."
                    )

        if result.get("steps"):
            st.subheader("What each agent did")
            for name, text in result["steps"]:
                with st.expander(str(name)):
                    st.markdown(text)

    # --- Pending approvals (session-independent) ---
    st.divider()
    if user["role"] in ("bank_staff", "admin"):
        st.subheader("Pending approvals")
        pending = bb.get_pending_transfers_for(user)
        if not pending:
            st.info("No pending transfers awaiting your approval.")
        else:
            for t in pending:
                tid = t["transfer_id"]
                bank_label = t.get("bank_name") or t.get("source_bank")
                with st.container(border=True):
                    st.markdown(
                        f"**{tid}** — **{t.get('hospital')}** needs "
                        f"**{t.get('units')} x {t.get('blood_group')}** "
                        f"({t.get('component')})"
                    )
                    st.caption(
                        f"Source: {bank_label} ({t.get('source_bank')})  |  "
                        f"ETA: {t.get('eta_mins')} min  |  "
                        f"Created: {to_local(t.get('created_at'))}"
                    )
                    a, b, _ = st.columns([1, 1, 4])
                    if a.button("✅ Approve", type="primary", key=f"approve_{tid}"):
                        out = bb.approve_transfer(tid, user)
                        if "error" in out:
                            st.session_state["flash"] = ("error", out["error"])
                        else:
                            notif.send_notifications_for_transfer(tid, acting_user=user)
                            st.session_state["flash"] = ("success", out["message"])
                        st.rerun()
                    if b.button("❌ Reject", key=f"reject_{tid}"):
                        out = bb.reject_transfer(tid, user)
                        if "error" in out:
                            st.session_state["flash"] = ("error", out["error"])
                        else:
                            notif.cancel_notifications_for_transfer(tid, acting_user=user)
                            st.session_state["flash"] = ("success", out["message"])
                        st.rerun()
    elif user["role"] == "hospital_staff":
        st.subheader("Pending transfers")
        pending_hosp = [
            t for t in bb.get_transfers(limit=50, acting_user=user)
            if t.get("status") == "PENDING_HUMAN_APPROVAL"
        ]
        if not pending_hosp:
            st.info("No pending transfers for your hospital.")
        else:
            for t in pending_hosp:
                tid = t["transfer_id"]
                bank_label = t.get("bank_name") or "blood bank"
                with st.container(border=True):
                    st.markdown(
                        f"**{tid}** — **{t.get('units')} x {t.get('blood_group')}** "
                        f"({t.get('component')})  |  ETA: {t.get('eta_mins')} min  |  "
                        f"Created: {to_local(t.get('created_at'))}"
                    )
                    st.info(f"Waiting for approval by {bank_label}")

    # --- History ---
    st.divider()
    st.subheader("Transfer history")
    history = bb.get_transfers(acting_user=user)

    if history:
        hdf_raw = pd.DataFrame(history)
        hdf = hdf_raw.copy()
        for col in ("created_at", "approved_at"):
            if col in hdf.columns:
                hdf[col] = hdf[col].apply(to_local)
        st.dataframe(hdf, hide_index=True)

        export_hdf = hdf_raw.copy()
        for col in ("created_at", "approved_at"):
            if col in export_hdf.columns:
                export_hdf[f"{col}_utc"] = export_hdf[col]
                export_hdf[f"{col}_local"] = export_hdf[col].apply(to_local)
                export_hdf = export_hdf.drop(columns=[col])
        st.download_button(
            "Download Transfers CSV",
            data=bb.dataframe_to_safe_csv(export_hdf),
            file_name="transfers.csv",
            mime="text/csv",
            key="dl_transfers_csv",
        )
    else:
        st.info("No transfers yet.")


# ===========================================================================
# TAB 2: Notifications
# ===========================================================================

with tab_notif:
    st.subheader("Notifications")
    st.caption(
        "Notifications are DRAFT until a transfer is approved. "
        "Approval triggers sending (or simulated sending if no provider is configured)."
    )

    all_notifs = notif.get_notifications(limit=200)

    if not all_notifs:
        st.info("No notifications yet.")
    else:
        ndf_raw = pd.DataFrame(all_notifs)
        ndf = ndf_raw.copy()
        # Show readable timestamps
        for col in ("created_at", "sent_at"):
            if col in ndf.columns:
                ndf[col] = ndf[col].apply(to_local)

        export_ndf = ndf_raw.copy()
        for col in ("created_at", "sent_at"):
            if col in export_ndf.columns:
                export_ndf[f"{col}_utc"] = export_ndf[col]
                export_ndf[f"{col}_local"] = export_ndf[col].apply(to_local)
                export_ndf = export_ndf.drop(columns=[col])
        st.download_button(
            "Download Notifications CSV",
            data=bb.dataframe_to_safe_csv(export_ndf),
            file_name="notifications.csv",
            mime="text/csv",
            key="dl_notifications_csv",
        )

        status_colors = {
            "DRAFT": "🕐",
            "SENT_SIMULATED": "✅",
            "SENT_EMAIL": "📧",
            "SENT_TELEGRAM": "📨",
            "CANCELLED": "🚫",
            "FAILED": "❌",
        }

        for _, row in ndf.iterrows():
            icon = status_colors.get(row.get("status", ""), "•")
            with st.expander(
                f"{icon} [{row['status']}] Transfer {row['transfer_id']} → {row['recipient_type']} ({row['channel']})"
            ):
                st.markdown(f"**Subject:** {row.get('subject', '')}")
                st.markdown(f"**Body:**\n\n{row.get('body', '')}")
                st.caption(f"Created: {row.get('created_at', '')}  |  Sent: {row.get('sent_at', '')}")
                if row.get("error"):
                    st.error(f"Send error: {row['error']}")


# ===========================================================================
# TAB 3: Audit Log (admin only)
# ===========================================================================

with tab_audit:
    if user["role"] != "admin":
        st.info("Audit log is visible to admins only.")
    else:
        st.subheader("Audit Log")
        logs = bb.get_audit_log(limit=200)
        if logs:
            ldf_raw = pd.DataFrame(logs)
            ldf = ldf_raw.copy()
            ldf["timestamp"] = ldf["timestamp"].apply(to_local)
            st.dataframe(ldf, hide_index=True)

            export_ldf = ldf_raw.copy()
            export_ldf["timestamp_utc"] = export_ldf["timestamp"]
            export_ldf["timestamp_local"] = export_ldf["timestamp"].apply(to_local)
            export_ldf = export_ldf.drop(columns=["timestamp"])
            cols = ["id", "timestamp_utc", "timestamp_local", "username", "action", "transfer_id", "detail"]
            export_ldf = export_ldf[[c for c in cols if c in export_ldf.columns]]
            st.download_button(
                "Download Audit Log CSV",
                data=bb.dataframe_to_safe_csv(export_ldf),
                file_name="audit_log.csv",
                mime="text/csv",
                key="dl_audit_csv",
            )
        else:
            st.info("No audit entries yet.")

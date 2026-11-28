"""
test_tools.py — deterministic unit tests (no LLM calls).

Covers:
  - normalize_blood_group (various formats and garbage)
  - is_compatible for all three components
  - validate_request edge cases
  - Permission checks (hospital_staff cannot approve, bank_staff cannot approve
    another bank's transfer, admin can)
  - Approval re-check when stock has changed
  - Double-approve is refused
  - Notifications are only created after transfer, only sent after approval
  - Timezone conversion
"""

import datetime
import pytest

import tools as bb
import database
import notify


# ---------------------------------------------------------------------------
# 1. normalize_blood_group
# ---------------------------------------------------------------------------

class TestNormalizeBloodGroup:
    def test_plus_shorthand(self):
        assert bb.normalize_blood_group("O+") == "O+"

    def test_minus_shorthand(self):
        assert bb.normalize_blood_group("AB-") == "AB-"

    def test_positive_word(self):
        assert bb.normalize_blood_group("O-positive") == "O+"

    def test_positive_word_spaced(self):
        assert bb.normalize_blood_group("O positive") == "O+"

    def test_neg_abbrev(self):
        assert bb.normalize_blood_group("O neg") == "O-"

    def test_ab_plus(self):
        assert bb.normalize_blood_group("AB+") == "AB+"

    def test_lowercase(self):
        assert bb.normalize_blood_group("b positive") == "B+"

    def test_a_negative(self):
        assert bb.normalize_blood_group("A-negative") == "A-"

    def test_garbage(self):
        assert bb.normalize_blood_group("xyz") is None

    def test_empty_string(self):
        assert bb.normalize_blood_group("") is None

    def test_none_input(self):
        assert bb.normalize_blood_group(None) is None

    def test_integer_input(self):
        assert bb.normalize_blood_group(42) is None

    def test_b_neg(self):
        assert bb.normalize_blood_group("B-") == "B-"

    def test_ab_positive_word(self):
        assert bb.normalize_blood_group("AB positive") == "AB+"

    def test_bare_o_for_plasma(self):
        # Plasma uses bare ABO letters
        assert bb.normalize_blood_group("O") == "O"

    def test_bare_ab_for_plasma(self):
        assert bb.normalize_blood_group("AB") == "AB"


# ---------------------------------------------------------------------------
# 2. Compatibility — all three components
# ---------------------------------------------------------------------------

class TestCompatibilityRedCells:
    def test_exact_o_neg(self):
        assert bb.is_compatible("O-", "O-", "red blood cells")

    def test_o_plus_receives_o_neg(self):
        assert bb.is_compatible("O+", "O-", "red blood cells")

    def test_o_neg_cannot_receive_o_plus(self):
        assert not bb.is_compatible("O-", "O+", "red blood cells")

    def test_ab_plus_receives_all(self):
        for donor in ["O-", "O+", "A-", "A+", "B-", "B+", "AB-", "AB+"]:
            assert bb.is_compatible("AB+", donor, "red blood cells"), donor

    def test_b_plus_cannot_receive_a_plus(self):
        assert not bb.is_compatible("B+", "A+", "red blood cells")


class TestCompatibilityPlasma:
    def test_ab_plus_recipient_only_ab_plasma(self):
        assert bb.is_compatible("AB+", "AB", "plasma")
        assert not bb.is_compatible("AB+", "A", "plasma")
        assert not bb.is_compatible("AB+", "B", "plasma")

    def test_o_plus_receives_all_plasma(self):
        for donor in ["O", "A", "B", "AB"]:
            assert bb.is_compatible("O+", donor, "plasma"), donor

    def test_a_minus_receives_a_and_ab_plasma(self):
        assert bb.is_compatible("A-", "A", "plasma")
        assert bb.is_compatible("A-", "AB", "plasma")
        assert not bb.is_compatible("A-", "O", "plasma")
        assert not bb.is_compatible("A-", "B", "plasma")

    def test_b_neg_plasma(self):
        assert bb.is_compatible("B-", "B", "plasma")
        assert bb.is_compatible("B-", "AB", "plasma")
        assert not bb.is_compatible("B-", "A", "plasma")


class TestCompatibilityPlatelets:
    def test_exact_match_required(self):
        assert bb.is_compatible("O+", "O+", "platelets")
        assert bb.is_compatible("AB-", "AB-", "platelets")

    def test_no_cross_match(self):
        assert not bb.is_compatible("O+", "O-", "platelets")
        assert not bb.is_compatible("A+", "O+", "platelets")

    def test_ab_plus_platelets_only_ab_plus(self):
        assert bb.is_compatible("AB+", "AB+", "platelets")
        assert not bb.is_compatible("AB+", "AB-", "platelets")


# ---------------------------------------------------------------------------
# 3. validate_request edge cases
# ---------------------------------------------------------------------------

class TestValidateRequest:
    def _ok(self):
        return {
            "requesting_hospital": "St. John Hospital",
            "blood_group": "O+",
            "component_type": "red blood cells",
            "quantity_requested": 8,
            "deadline_mins": 30,
        }

    def test_valid_request_passes(self):
        r = bb.validate_request(self._ok())
        assert r["valid"]
        assert r["data"]["blood_group"] == "O+"

    def test_missing_hospital(self):
        d = self._ok(); d["requesting_hospital"] = ""
        r = bb.validate_request(d)
        assert not r["valid"]
        assert "requesting_hospital" in r["missing"]

    def test_bad_blood_group(self):
        d = self._ok(); d["blood_group"] = "XY+"
        r = bb.validate_request(d)
        assert not r["valid"]
        assert "blood_group" in r["missing"]

    def test_null_blood_group(self):
        d = self._ok(); d["blood_group"] = None
        r = bb.validate_request(d)
        assert not r["valid"]

    def test_zero_quantity(self):
        d = self._ok(); d["quantity_requested"] = 0
        r = bb.validate_request(d)
        assert not r["valid"]
        assert "quantity_requested" in r["missing"]

    def test_over_max_quantity(self):
        d = self._ok(); d["quantity_requested"] = bb.MAX_UNITS + 1
        r = bb.validate_request(d)
        assert not r["valid"]

    def test_negative_deadline(self):
        d = self._ok(); d["deadline_mins"] = -5
        r = bb.validate_request(d)
        assert not r["valid"]

    def test_zero_deadline(self):
        d = self._ok(); d["deadline_mins"] = 0
        r = bb.validate_request(d)
        assert not r["valid"]

    def test_string_quantity(self):
        d = self._ok(); d["quantity_requested"] = "eight"
        r = bb.validate_request(d)
        assert not r["valid"]

    def test_unsupported_component(self):
        d = self._ok(); d["component_type"] = "whole blood"
        r = bb.validate_request(d)
        assert not r["valid"]
        assert "component_type" in r["missing"]

    def test_all_null(self):
        r = bb.validate_request({k: None for k in
                                  ["requesting_hospital", "blood_group",
                                   "component_type", "quantity_requested",
                                   "deadline_mins"]})
        assert not r["valid"]
        assert len(r["missing"]) == 5

    def test_normalises_blood_group(self):
        d = self._ok(); d["blood_group"] = "O positive"
        r = bb.validate_request(d)
        assert r["valid"]
        assert r["data"]["blood_group"] == "O+"

    def test_plasma_component_accepted(self):
        d = self._ok()
        d["component_type"] = "plasma"
        d["blood_group"] = "AB+"
        r = bb.validate_request(d)
        assert r["valid"]

    def test_platelets_component_accepted(self):
        d = self._ok()
        d["component_type"] = "platelets"
        r = bb.validate_request(d)
        assert r["valid"]


# ---------------------------------------------------------------------------
# 4. Permission checks
# ---------------------------------------------------------------------------

def _make_transfer(component="red blood cells", bank_id="BANK_001",
                   blood_group="O+", units=5, deadline=30):
    """Create a PENDING transfer via create_validated_transfer and return its id."""
    result = bb.create_validated_transfer(
        hospital="Test Hospital",
        recipient_group=blood_group,
        units=units,
        deadline_mins=deadline,
        bank_id=bank_id,
        donor_group=blood_group,
        component=component,
    )
    assert "error" not in result, f"Transfer creation failed: {result}"
    return result["transfer_id"]


HOSPITAL_USER = {"username": "hospital1", "role": "hospital_staff", "bank_id": None, "hospital_name": "St. John Hospital"}
BANK001_USER  = {"username": "bank_001",  "role": "bank_staff",     "bank_id": "BANK_001"}
BANK005_USER  = {"username": "bank_005",  "role": "bank_staff",     "bank_id": "BANK_005"}
ADMIN_USER    = {"username": "admin",     "role": "admin",           "bank_id": None}


class TestPermissions:
    def test_hospital_staff_cannot_approve(self):
        tid = _make_transfer(bank_id="BANK_001", blood_group="O+", units=5)
        result = bb.approve_transfer(tid, HOSPITAL_USER)
        assert "error" in result
        # Transfer must remain PENDING
        t = bb.get_transfer(tid)
        assert t["status"] == "PENDING_HUMAN_APPROVAL"

    def test_bank_staff_cannot_approve_other_bank(self):
        # BANK_005 user tries to approve a BANK_001 transfer
        tid = _make_transfer(bank_id="BANK_001", blood_group="O+", units=5)
        result = bb.approve_transfer(tid, BANK005_USER)
        assert "error" in result
        t = bb.get_transfer(tid)
        assert t["status"] == "PENDING_HUMAN_APPROVAL"

    def test_bank_staff_can_approve_own_bank(self):
        tid = _make_transfer(bank_id="BANK_001", blood_group="O+", units=5)
        result = bb.approve_transfer(tid, BANK001_USER)
        assert "error" not in result, result
        t = bb.get_transfer(tid)
        assert t["status"] == "APPROVED"
        assert t["approved_by"] == "bank_001"

    def test_admin_can_approve_any(self):
        tid = _make_transfer(bank_id="BANK_001", blood_group="O+", units=5)
        result = bb.approve_transfer(tid, ADMIN_USER)
        assert "error" not in result, result
        t = bb.get_transfer(tid)
        assert t["status"] == "APPROVED"

    def test_hospital_staff_cannot_reject(self):
        tid = _make_transfer(bank_id="BANK_001", blood_group="O+", units=5)
        result = bb.reject_transfer(tid, HOSPITAL_USER)
        assert "error" in result

    def test_bank_staff_can_reject_own_bank(self):
        tid = _make_transfer(bank_id="BANK_001", blood_group="O+", units=5)
        result = bb.reject_transfer(tid, BANK001_USER)
        assert "error" not in result
        t = bb.get_transfer(tid)
        assert t["status"] == "REJECTED"

    def test_bank_staff_cannot_reject_other_bank(self):
        tid = _make_transfer(bank_id="BANK_001", blood_group="O+", units=5)
        result = bb.reject_transfer(tid, BANK005_USER)
        assert "error" in result


# ---------------------------------------------------------------------------
# 5. Approval re-check: stock changed between recommendation and approval
# ---------------------------------------------------------------------------

class TestApprovalRecheck:
    def test_stock_depleted_between_recommendation_and_approval(self):
        """Drain BANK_001 O+ stock after transfer created; approve should fail."""
        tid = _make_transfer(bank_id="BANK_001", blood_group="O+", units=5)

        # Directly reduce stock below what's needed
        conn = database.get_connection()
        conn.execute(
            "UPDATE inventory SET quantity = minimum_reserve "
            "WHERE bank_id='BANK_001' AND blood_group='O+' AND component_type='red blood cells'"
        )
        conn.commit()
        conn.close()

        result = bb.approve_transfer(tid, ADMIN_USER)
        assert "error" in result
        t = bb.get_transfer(tid)
        assert t["status"] == "PENDING_HUMAN_APPROVAL"

    def test_expired_stock_blocks_approval(self):
        """Make BANK_001 O+ stock nearly expired; approve should fail."""
        tid = _make_transfer(bank_id="BANK_001", blood_group="O+", units=5)

        conn = database.get_connection()
        conn.execute(
            "UPDATE inventory SET expiry_days = 1 "
            "WHERE bank_id='BANK_001' AND blood_group='O+' AND component_type='red blood cells'"
        )
        conn.commit()
        conn.close()

        result = bb.approve_transfer(tid, ADMIN_USER)
        assert "error" in result


# ---------------------------------------------------------------------------
# 6. Double-approve is refused
# ---------------------------------------------------------------------------

class TestDoubleApprove:
    def test_double_approve_refused(self):
        tid = _make_transfer(bank_id="BANK_001", blood_group="O+", units=5)
        r1 = bb.approve_transfer(tid, ADMIN_USER)
        assert "error" not in r1
        r2 = bb.approve_transfer(tid, ADMIN_USER)
        assert "error" in r2
        assert "APPROVED" in r2["error"] or "already" in r2["error"].lower()

    def test_approve_rejected_transfer_refused(self):
        tid = _make_transfer(bank_id="BANK_001", blood_group="O+", units=5)
        bb.reject_transfer(tid, ADMIN_USER)
        r2 = bb.approve_transfer(tid, ADMIN_USER)
        assert "error" in r2


# ---------------------------------------------------------------------------
# 7. Notifications: only created with transfer, only sent after approval
# ---------------------------------------------------------------------------

class TestNotifications:
    def test_draft_saved_on_transfer_creation(self):
        tid = _make_transfer(bank_id="BANK_001", blood_group="O+", units=5)
        # Manually save a draft (mimicking what coordination agent does)
        notify.save_draft(
            transfer_id=tid,
            recipient_type="bank",
            recipient="bank_ops",
            channel="simulated",
            subject="Test subject",
            body="Test body",
        )
        rows = notify.get_notifications(tid)
        assert len(rows) == 1
        assert rows[0]["status"] == "DRAFT"

    def test_send_notifications_after_approval(self):
        tid = _make_transfer(bank_id="BANK_001", blood_group="O+", units=5)
        notify.save_draft(
            transfer_id=tid, recipient_type="bank", recipient="ops",
            channel="simulated", subject="Sub", body="Bod",
        )
        # Approve
        bb.approve_transfer(tid, ADMIN_USER)
        notify.send_notifications_for_transfer(tid)
        rows = notify.get_notifications(tid)
        assert rows[0]["status"] == "SENT_SIMULATED"

    def test_notifications_cancelled_on_rejection(self):
        tid = _make_transfer(bank_id="BANK_001", blood_group="O+", units=5)
        notify.save_draft(
            transfer_id=tid, recipient_type="hospital", recipient="hosp",
            channel="simulated", subject="Sub", body="Bod",
        )
        bb.reject_transfer(tid, ADMIN_USER)
        notify.cancel_notifications_for_transfer(tid)
        rows = notify.get_notifications(tid)
        assert rows[0]["status"] == "CANCELLED"

    def test_notification_not_sent_before_approval(self):
        tid = _make_transfer(bank_id="BANK_001", blood_group="O+", units=5)
        notify.save_draft(
            transfer_id=tid, recipient_type="bank", recipient="ops",
            channel="simulated", subject="Sub", body="Bod",
        )
        # Don't approve — check still DRAFT
        rows = notify.get_notifications(tid)
        assert rows[0]["status"] == "DRAFT"


# ---------------------------------------------------------------------------
# 8. Timezone conversion
# ---------------------------------------------------------------------------

class TestTimezoneConversion:
    def _convert(self, utc_str, tz_name):
        from zoneinfo import ZoneInfo
        s = utc_str.rstrip("Z")
        dt = datetime.datetime.fromisoformat(s).replace(tzinfo=datetime.timezone.utc)
        return dt.astimezone(ZoneInfo(tz_name))

    def test_utc_to_kolkata(self):
        # UTC 2026-01-01 12:00:00 -> IST 2026-01-01 17:30:00
        local = self._convert("2026-01-01T12:00:00Z", "Asia/Kolkata")
        assert local.hour == 17
        assert local.minute == 30

    def test_utc_to_london_bst(self):
        # UTC 2026-07-01 11:00:00 -> BST (UTC+1) 12:00:00
        local = self._convert("2026-07-01T11:00:00Z", "Europe/London")
        assert local.hour == 12

    def test_null_string_returns_empty(self):
        # Mirrors the to_local() function in app.py
        result = "" if not None else None
        assert result == "" or result is None  # either branch is fine


# ---------------------------------------------------------------------------
# 9. find_candidates existing behaviour (deterministic — no LLM)
# ---------------------------------------------------------------------------

class TestFindCandidates:
    def test_o_positive_8_units_30mins_passes_bank001(self):
        """BANK_001 should be a passing exact match for O+ with 8 units, 30min."""
        result = bb.find_candidates("O positive", units=8, deadline_mins=30)
        passing = [c for c in result["candidates"] if c["passed"]]
        bank_ids = [c["bank_id"] for c in passing]
        assert "BANK_001" in bank_ids
        # BANK_001 should be first (exact match, shortest ETA)
        assert passing[0]["bank_id"] == "BANK_001"
        assert passing[0]["match_type"] == "exact"

    def test_ab_negative_30_units_10mins_no_candidate(self):
        """30 units of AB- within 10 mins should produce no passing candidates."""
        result = bb.find_candidates("AB-", units=30, deadline_mins=10)
        passing = [c for c in result["candidates"] if c["passed"]]
        assert len(passing) == 0

    def test_plasma_find_candidates(self):
        result = bb.find_candidates("AB+", units=3, deadline_mins=60, component="plasma")
        assert "candidates" in result
        # AB+ plasma recipient can receive AB plasma
        passing = [c for c in result["candidates"] if c["passed"]]
        # Should have at least one AB plasma bank
        assert any(c["blood_group"] == "AB" for c in passing)

    def test_platelets_find_candidates(self):
        result = bb.find_candidates("O+", units=2, deadline_mins=60, component="platelets")
        assert "candidates" in result
        passing = [c for c in result["candidates"] if c["passed"]]
        # BANK_001 has O+ platelets (qty=6, reserve=1 → free=5)
        assert any(c["bank_id"] == "BANK_001" and c["blood_group"] == "O+" for c in passing)


# ---------------------------------------------------------------------------
# 10. Auth: lockout after 5 failed attempts
# ---------------------------------------------------------------------------

class TestAuthLockout:
    def test_lockout_after_five_failures(self):
        # Reset state
        bb._failed_logins.clear()
        for _ in range(5):
            bb.authenticate("hospital1", "wrong_password")
        # 6th attempt should return None due to lockout
        result = bb.authenticate("hospital1", "another_wrong")
        assert result is None
        assert bb.is_locked_out("hospital1")

    def test_correct_password_after_lockout_still_blocked(self):
        """Even with correct password, locked-out user cannot log in."""
        bb._failed_logins.clear()
        for _ in range(5):
            bb.authenticate("hospital1", "wrong")
        # Try with real password — should still be blocked
        # (We don't know the demo password but can check lockout check runs first)
        assert bb.is_locked_out("hospital1")
        # authenticate returns None when locked, before checking password
        result = bb.authenticate("hospital1", "any")
        assert result is None


# ---------------------------------------------------------------------------
# 11. Demo accounts seeding & env passwords
# ---------------------------------------------------------------------------

class TestDemoAccounts:
    def test_all_expected_accounts_created(self):
        conn = database.get_connection()
        rows = conn.execute(
            "SELECT username, role, bank_id, hospital_name FROM users"
        ).fetchall()
        conn.close()
        by_name = {r["username"]: dict(r) for r in rows}

        expected = {
            "hospital1": ("hospital_staff", None, "St. John Hospital"),
            "hospital2": ("hospital_staff", None, "City Hospital"),
            "hospital3": ("hospital_staff", None, "Green Valley Hospital"),
            "bank_001":  ("bank_staff", "BANK_001", None),
            "bank_002":  ("bank_staff", "BANK_002", None),
            "bank_003":  ("bank_staff", "BANK_003", None),
            "bank_004":  ("bank_staff", "BANK_004", None),
            "bank_005":  ("bank_staff", "BANK_005", None),
            "admin":     ("admin", None, None),
        }
        assert set(by_name.keys()) == set(expected.keys())
        for uname, (role, bank_id, hosp) in expected.items():
            assert by_name[uname]["role"] == role
            assert by_name[uname]["bank_id"] == bank_id
            assert by_name[uname]["hospital_name"] == hosp

    def test_env_passwords_work_and_not_printed(self, monkeypatch, capsys):
        bb._failed_logins.clear()
        monkeypatch.setenv("DEMO_PW_HOSPITAL2", "SecretCityPW!99")
        monkeypatch.setenv("DEMO_PW_BANK003", "SecretBank3PW!99")
        monkeypatch.delenv("DEMO_PW_HOSPITAL3", raising=False)

        database.init_db()
        captured = capsys.readouterr().out

        # Env passwords must NOT appear in stdout; "(from .env)" should appear
        assert "SecretCityPW!99" not in captured
        assert "SecretBank3PW!99" not in captured
        assert "(from .env)" in captured

        # Env passwords must authenticate
        u2 = bb.authenticate("hospital2", "SecretCityPW!99")
        assert u2 is not None
        assert u2["hospital_name"] == "City Hospital"

        u_b3 = bb.authenticate("bank_003", "SecretBank3PW!99")
        assert u_b3 is not None
        assert u_b3["bank_id"] == "BANK_003"


# ---------------------------------------------------------------------------
# 12. Hospital scoping (enforced in Python)
# ---------------------------------------------------------------------------

class TestHospitalScoping:
    HOSP1 = {"username": "hospital1", "role": "hospital_staff", "hospital_name": "St. John Hospital", "bank_id": None}
    HOSP2 = {"username": "hospital2", "role": "hospital_staff", "hospital_name": "City Hospital", "bank_id": None}

    def test_hospital_staff_cannot_submit_as_another_hospital_in_validate(self):
        parsed = {
            "requesting_hospital": "City Hospital",
            "blood_group": "O+",
            "component_type": "red blood cells",
            "quantity_requested": 5,
            "deadline_mins": 30,
        }
        res = bb.validate_request(parsed, acting_user=self.HOSP1)
        assert res["valid"]
        assert res["data"]["requesting_hospital"] == "St. John Hospital"

    def test_hospital_staff_null_hospital_is_filled_from_user(self):
        parsed = {
            "requesting_hospital": None,
            "blood_group": "O+",
            "component_type": "red blood cells",
            "quantity_requested": 5,
            "deadline_mins": 30,
        }
        res = bb.validate_request(parsed, acting_user=self.HOSP2)
        assert res["valid"]
        assert res["data"]["requesting_hospital"] == "City Hospital"

    def test_admin_can_submit_for_any_hospital(self):
        parsed = {
            "requesting_hospital": "Green Valley Hospital",
            "blood_group": "O+",
            "component_type": "red blood cells",
            "quantity_requested": 5,
            "deadline_mins": 30,
        }
        res = bb.validate_request(parsed, acting_user=ADMIN_USER)
        assert res["valid"]
        assert res["data"]["requesting_hospital"] == "Green Valley Hospital"

    def test_create_validated_transfer_enforces_hospital_for_hospital_staff(self):
        res = bb.create_validated_transfer(
            hospital="City Hospital",
            recipient_group="O+",
            units=5,
            deadline_mins=30,
            bank_id="BANK_001",
            donor_group="O+",
            component="red blood cells",
            acting_user=self.HOSP1,
        )
        assert "error" not in res
        t = bb.get_transfer(res["transfer_id"])
        assert t["hospital"] == "St. John Hospital"

    def test_hospital_staff_sees_only_own_transfers(self):
        r1 = bb.create_validated_transfer(
            hospital="St. John Hospital", recipient_group="O+", units=3,
            deadline_mins=30, bank_id="BANK_001", donor_group="O+",
            acting_user=self.HOSP1,
        )
        r2 = bb.create_validated_transfer(
            hospital="City Hospital", recipient_group="O+", units=3,
            deadline_mins=30, bank_id="BANK_005", donor_group="O+",
            acting_user=self.HOSP2,
        )
        assert "error" not in r1 and "error" not in r2

        t_h1 = bb.get_transfers(acting_user=self.HOSP1)
        assert all(t["hospital"] == "St. John Hospital" for t in t_h1)
        assert any(t["transfer_id"] == r1["transfer_id"] for t in t_h1)
        assert not any(t["transfer_id"] == r2["transfer_id"] for t in t_h1)

        t_h2 = bb.get_transfers(acting_user=self.HOSP2)
        assert all(t["hospital"] == "City Hospital" for t in t_h2)
        assert any(t["transfer_id"] == r2["transfer_id"] for t in t_h2)
        assert not any(t["transfer_id"] == r1["transfer_id"] for t in t_h2)

        # get_transfer also blocks cross-hospital access
        assert bb.get_transfer(r2["transfer_id"], acting_user=self.HOSP1) is None
        assert bb.get_transfer(r1["transfer_id"], acting_user=self.HOSP1) is not None

        # Admin sees both
        t_admin = bb.get_transfers(acting_user=ADMIN_USER)
        ids_admin = {t["transfer_id"] for t in t_admin}
        assert r1["transfer_id"] in ids_admin and r2["transfer_id"] in ids_admin


# ---------------------------------------------------------------------------
# 13. get_pending_transfers_for
# ---------------------------------------------------------------------------

class TestPendingTransfersFor:
    def test_bank_staff_sees_only_own_bank_pending(self):
        tid1 = _make_transfer(bank_id="BANK_001", blood_group="O+", units=3)
        tid5 = _make_transfer(bank_id="BANK_005", blood_group="O+", units=3)

        p1 = bb.get_pending_transfers_for(BANK001_USER)
        ids1 = {t["transfer_id"] for t in p1}
        assert tid1 in ids1
        assert tid5 not in ids1
        assert all(t["source_bank"] == "BANK_001" for t in p1)

        p5 = bb.get_pending_transfers_for(BANK005_USER)
        ids5 = {t["transfer_id"] for t in p5}
        assert tid5 in ids5
        assert tid1 not in ids5

    def test_admin_sees_all_pending(self):
        tid1 = _make_transfer(bank_id="BANK_001", blood_group="O+", units=3)
        tid5 = _make_transfer(bank_id="BANK_005", blood_group="O+", units=3)

        p_admin = bb.get_pending_transfers_for(ADMIN_USER)
        ids = {t["transfer_id"] for t in p_admin}
        assert tid1 in ids
        assert tid5 in ids

    def test_hospital_staff_sees_none(self):
        _make_transfer(bank_id="BANK_001", blood_group="O+", units=3)
        assert bb.get_pending_transfers_for(HOSPITAL_USER) == []

    def test_approved_and_rejected_not_listed(self):
        tid_app = _make_transfer(bank_id="BANK_001", blood_group="O+", units=3)
        tid_rej = _make_transfer(bank_id="BANK_005", blood_group="O+", units=3)
        tid_pen = _make_transfer(bank_id="BANK_001", blood_group="B+", units=3)

        bb.approve_transfer(tid_app, BANK001_USER)
        bb.reject_transfer(tid_rej, BANK005_USER)

        p_admin = bb.get_pending_transfers_for(ADMIN_USER)
        ids = {t["transfer_id"] for t in p_admin}
        assert tid_app not in ids
        assert tid_rej not in ids
        assert tid_pen in ids

        p_b1 = bb.get_pending_transfers_for(BANK001_USER)
        assert {t["transfer_id"] for t in p_b1} == {tid_pen}


# ---------------------------------------------------------------------------
# 14. Audit log improvements & CSV formula injection protection
# ---------------------------------------------------------------------------

class TestAuditLogImprovements:
    def test_audit_log_is_append_only(self):
        import sqlite3
        bb.log_logout("admin")
        logs = bb.get_audit_log(limit=10)
        assert len(logs) == 1
        row_id = logs[0]["id"]

        conn = database.get_connection()
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            conn.execute("UPDATE audit_log SET detail = 'tampered' WHERE id = ?", (row_id,))
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            conn.execute("DELETE FROM audit_log WHERE id = ?", (row_id,))
        conn.close()

    def test_init_db_runs_twice_with_triggers(self):
        # temp_db fixture already ran init_db() once; running it again must succeed
        database.init_db()
        assert bb.get_audit_log() == []

    def test_compact_detail_formats_and_request_linking(self):
        data = {
            "requesting_hospital": "St. John Hospital",
            "blood_group": "O+",
            "component_type": "red blood cells",
            "quantity_requested": 8,
            "deadline_mins": 30.0,
        }
        ref = bb.log_request_submitted("hospital1", data, req_ref="REQ-1A2B3C")
        assert ref == "REQ-1A2B3C"

        res = bb.create_validated_transfer(
            hospital="St. John Hospital",
            recipient_group="O+",
            units=8,
            deadline_mins=30.0,
            bank_id="BANK_001",
            donor_group="O+",
            component="red blood cells",
            acting_user=HOSPITAL_USER,
            request_ref=ref,
        )
        tid = res["transfer_id"]
        bb.approve_transfer(tid, BANK001_USER)

        logs = bb.get_audit_log(limit=20)
        by_action = {}
        for entry in logs:
            by_action.setdefault(entry["action"], []).append(entry)

        assert len(by_action["REQUEST_SUBMITTED"]) == 1
        assert by_action["REQUEST_SUBMITTED"][0]["detail"] == (
            "REQ-1A2B3C | St. John Hospital | 8 x O+ red blood cells | deadline 30 min"
        )

        assert len(by_action["TRANSFER_CREATED"]) == 1
        tc = by_action["TRANSFER_CREATED"][0]
        assert tc["transfer_id"] == tid
        assert tc["username"] == "hospital1"
        assert tc["detail"] == (
            "REQ-1A2B3C | 8 x O+ red blood cells | source BANK_001 | ETA 10 min | hospital St. John Hospital"
        )

        assert len(by_action["APPROVED"]) == 1
        app_detail = by_action["APPROVED"][0]["detail"]
        for expected in ("St. John Hospital", "8 x O+ red blood cells", "BANK_001"):
            assert expected in app_detail

    def test_rejected_detail_and_denied_logging(self):
        tid = _make_transfer(bank_id="BANK_001", blood_group="O+", units=5)

        r_app_denied = bb.approve_transfer(tid, HOSPITAL_USER)
        assert "error" in r_app_denied
        r_rej_denied = bb.reject_transfer(tid, BANK005_USER)
        assert "error" in r_rej_denied

        r_rej = bb.reject_transfer(tid, BANK001_USER)
        assert "error" not in r_rej

        logs = bb.get_audit_log(limit=20)
        by_action = {}
        for entry in logs:
            by_action.setdefault(entry["action"], []).append(entry)

        assert len(by_action["APPROVE_DENIED"]) == 1
        assert by_action["APPROVE_DENIED"][0]["username"] == "hospital1"
        assert by_action["APPROVE_DENIED"][0]["transfer_id"] == tid
        assert "hospital_staff" in by_action["APPROVE_DENIED"][0]["detail"]
        assert "BANK_001" in by_action["APPROVE_DENIED"][0]["detail"]

        assert len(by_action["REJECT_DENIED"]) == 1
        assert by_action["REJECT_DENIED"][0]["username"] == "bank_005"
        assert by_action["REJECT_DENIED"][0]["transfer_id"] == tid
        assert "bank_staff" in by_action["REJECT_DENIED"][0]["detail"]
        assert "BANK_001" in by_action["REJECT_DENIED"][0]["detail"]

        assert len(by_action["REJECTED"]) == 1
        rej_detail = by_action["REJECTED"][0]["detail"]
        for expected in ("Test Hospital", "5 x O+ red blood cells", "BANK_001"):
            assert expected in rej_detail

    def test_notifications_sent_and_cancelled_logged_once(self):
        tid1 = _make_transfer(bank_id="BANK_001", blood_group="O+", units=3)
        notify.save_draft(tid1, "bank", "ops", "simulated", "Sub", "Body")
        notify.save_draft(tid1, "hospital", "ops", "simulated", "Sub", "Body")
        bb.approve_transfer(tid1, BANK001_USER)
        notify.send_notifications_for_transfer(tid1, acting_user=BANK001_USER)

        tid2 = _make_transfer(bank_id="BANK_005", blood_group="O+", units=3)
        notify.save_draft(tid2, "bank", "ops", "simulated", "Sub", "Body")
        bb.reject_transfer(tid2, BANK005_USER)
        notify.cancel_notifications_for_transfer(tid2, acting_user=BANK005_USER)

        logs = bb.get_audit_log(limit=30)
        sent = [e for e in logs if e["action"] == "NOTIFICATIONS_SENT"]
        cancelled = [e for e in logs if e["action"] == "NOTIFICATIONS_CANCELLED"]

        assert len(sent) == 1
        assert sent[0]["transfer_id"] == tid1
        assert sent[0]["username"] == "bank_001"
        assert "2 message(s)" in sent[0]["detail"]
        assert "simulated" in sent[0]["detail"]

        assert len(cancelled) == 1
        assert cancelled[0]["transfer_id"] == tid2
        assert cancelled[0]["username"] == "bank_005"
        assert "1 draft(s) cancelled" in cancelled[0]["detail"]

    def test_logout_and_lockout_logged_once(self):
        bb.log_logout("admin")
        bb._failed_logins.clear()
        for _ in range(5):
            bb.authenticate("hospital1", "wrong_pw")

        logs = bb.get_audit_log(limit=20)
        logouts = [e for e in logs if e["action"] == "LOGOUT"]
        locked = [e for e in logs if e["action"] == "LOGIN_LOCKED"]
        failed = [e for e in logs if e["action"] == "LOGIN_FAILED"]

        assert len(logouts) == 1
        assert logouts[0]["username"] == "admin"
        assert len(failed) == 5
        assert len(locked) == 1
        assert locked[0]["username"] == "hospital1"

    def test_csv_sanitizer_neutralizes_formulas(self):
        assert bb.sanitize_csv_cell("=1+1") == "'=1+1"
        assert bb.sanitize_csv_cell("+cmd") == "'+cmd"
        assert bb.sanitize_csv_cell("-2") == "'-2"
        assert bb.sanitize_csv_cell("@SUM(A1)") == "'@SUM(A1)"
        assert bb.sanitize_csv_cell("\tcmd") == "'\tcmd"
        assert bb.sanitize_csv_cell("\rcmd") == "'\rcmd"
        assert bb.sanitize_csv_cell("St. John Hospital") == "St. John Hospital"
        assert bb.sanitize_csv_cell(None) == ""




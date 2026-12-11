# 🩸 BloodBridge — AI-Powered Blood Supply Coordination

[![Streamlit App](https://img.shields.io/badge/Live%20Demo-Streamlit%20Cloud-FF4B4B?logo=streamlit&logoColor=white)](https://bloodbridge1.streamlit.app/)
[![Python](https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![CrewAI](https://img.shields.io/badge/Orchestration-CrewAI-000000)](https://www.crewai.com/)

**Live Demo:** **[https://bloodbridge1.streamlit.app/](https://bloodbridge1.streamlit.app/)**

BloodBridge is a human-in-the-loop multi-agent blood supply coordination prototype. A hospital submits an urgent request in natural language, six specialized AI agents analyze inventory, compatibility, and logistics across connected blood banks, and the system recommends an optimal transfer. **An authorized human approver must approve every transfer before any stock is reserved or any notification is sent.**

> **Academic & Clinical Disclaimer:** This project is an academic prototype using sample data. It is a decision-support tool only—not a medical device. Compatibility rules for red blood cells (ABO+Rh only, no antibody screen), plasma, and platelets are **simplified and must be verified against a current clinical transfusion medicine reference before any real-world use.**

---

## Key Features

- **Two-Phase Hybrid AI Architecture:**
  - **Phase 1 (Request Analysis):** Extracts structured fields (`requesting_hospital`, `blood_group`, `component_type`, `quantity_requested`, `deadline_mins`) from untrusted free text into JSON without guessing. Missing or ambiguous fields trigger an editable clarification form before downstream agents run.
  - **Phase 2 (Five-Agent Analysis):** Runs Inventory, Compatibility, Location & Logistics, Priority, and Coordination agents sequentially using validated inputs.
- **Deterministic Safety Rules in Python:** Compatibility, shelf-life minimums, minimum bank reserves, delivery ETAs, and authorization are enforced in plain Python ([`tools.py`](tools.py))—never left to the LLM. Exact blood group matches are prioritized to conserve universal-donor `O-` stock.
- **Multi-Component Support:** Supports **red blood cells** (≥3 days expiry), **plasma** (reverse ABO, Rh ignored, ≥1 day expiry), and **platelets** (conservative identical ABO+Rh, ≥1 day expiry).
- **Role-Based Access Control (RBAC):**
  - `hospital_staff`: Submits requests strictly scoped to their own hospital and views their hospital's transfers read-only.
  - `bank_staff`: Reviews and approves/rejects pending transfers **only** for their assigned blood bank.
  - `admin`: Full access across all hospitals, banks, and the audit log.
  - PBKDF2-SHA256 password hashing (per-user salt, 260,000 iterations) and a 5-failure login lockout.
- **Session-Independent Approvals & Stock Re-Check:** Pending transfers are persisted in SQLite (`PENDING_HUMAN_APPROVAL`). When a bank staff member approves, live inventory and expiry are re-checked before deducting stock.
- **Safe Notifications:** Drafts are saved on transfer creation (`DRAFT`) and only dispatched after human approval (`SENT_SIMULATED` by default, or SMTP email / Telegram Bot when configured). Failures never roll back an approval.
- **Tamper-Evident Audit Log & Safe Exports:** SQLite `BEFORE UPDATE` and `BEFORE DELETE` triggers enforce an append-only `audit_log` linking requests (`REQ-XXXXXX`) to transfers (`TRF-XXXXXX`), approvals, denials, logins, lockouts, logouts, and notifications. CSV exports include both UTC and local timestamps and neutralize spreadsheet formula injection (`=`, `+`, `-`, `@`, `\t`, `\r`).

---

## How It Works

| # | Agent | Responsibility |
|---|-------|----------------|
| 1 | **Request Analysis Agent** | Parses hospital text into structured JSON (Phase 1) |
| 2 | **Inventory Agent** | Reads live stock, minimum reserves, and expiry across banks |
| 3 | **Compatibility Agent** | Applies component-specific compatibility rules |
| 4 | **Location & Logistics Agent** | Computes delivery ETAs and filters against the deadline |
| 5 | **Priority Agent** | Ranks passing candidates (exact match → shortest ETA → freshest stock) |
| 6 | **Coordination Agent** | Re-validates the selection, creates a pending transfer, and drafts notifications |

---

## Tech Stack

- **Language:** Python 3.13
- **Multi-Agent Framework:** CrewAI (`1.15.44`)
- **LLM:** Google Gemini API (`MODEL_NAME` configured via `.env`, e.g., `gemini-3.5-flash-lite`)
- **Database:** SQLite (WAL mode, foreign keys enabled, append-only audit triggers)
- **Web UI:** Streamlit (`1.67.0`) & Pandas
- **Testing:** `pytest` (`9.2.0`)

---

## Project Structure

```text
bloodbridge/
├── agents.py          # Six CrewAI agents, two-phase run_phase1 / run_phase2
├── app.py             # Streamlit UI (login, Requests, Notifications, Audit Log)
├── database.py        # SQLite schema, triggers, and demo data seeding
├── notify.py          # Notification dispatch (simulated + optional SMTP/Telegram)
├── tools.py           # Deterministic safety rules, RBAC, audit logging, CSV sanitizer
├── tests/
│   ├── conftest.py    # Pytest temporary SQLite database fixture
│   └── test_tools.py  # 84 deterministic unit tests (no LLM calls)
├── requirements.txt   # Pinned Python dependencies
├── .env.example       # Environment variable template (copy to .env)
├── CONTRIBUTING.md    # Team Git workflow and editing guidelines
├── TEAM_TASKS.md      # Open feature and extension tasks
└── README.md
```

---

## Local Setup

### 1. Clone the repository
```bash
git clone <your-repository-url>
cd bloodbridge
```

### 2. Create and activate a virtual environment

**Windows (PowerShell):**
```powershell
python -m venv venv
venv\Scripts\activate
```
*(If PowerShell blocks script activation, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once.)*

**macOS / Linux:**
```bash
python3 -m venv venv
source venv/bin/activate
```

### 3. Install dependencies
```bash
pip install -r requirements.txt
```

### 4. Configure environment variables
1. Create a Gemini API key at [aistudio.google.com](https://aistudio.google.com).
2. Copy `.env.example` to `.env` and set your `GEMINI_API_KEY` (never commit `.env`):
   ```env
   GEMINI_API_KEY=your_key_here
   MODEL_NAME=gemini-3.5-flash-lite
   TIMEZONE=Asia/Kolkata
   ```

### 5. Initialize the database
```bash
python database.py
```
Creates `bloodbridge.db` with 5 blood banks, 20 stock rows, and 9 demo accounts. **Re-running resets all stock, transfers, and logs.**

### 6. Run the app
```bash
streamlit run app.py
```
Opens at `http://localhost:8501`. *(On Streamlit Cloud, `app.py` automatically initializes `bloodbridge.db` on first boot if the `users` table is missing.)*

---

## Demo Accounts

> **DEMO ONLY — do not use in production.**

When `python database.py` runs, passwords come from `DEMO_PW_*` environment variables (printing `(from .env)`), or are randomly generated and printed once to the terminal if unset:

| Env Variable | Username | Role | Scope |
|---|---|---|---|
| `DEMO_PW_HOSPITAL` | `hospital1` | `hospital_staff` | St. John Hospital |
| `DEMO_PW_HOSPITAL2` | `hospital2` | `hospital_staff` | City Hospital |
| `DEMO_PW_HOSPITAL3` | `hospital3` | `hospital_staff` | Green Valley Hospital |
| `DEMO_PW_BANK001` | `bank_001` | `bank_staff` | BANK_001 (Central Blood Bank) |
| `DEMO_PW_BANK002` | `bank_002` | `bank_staff` | BANK_002 (Metro Health Depot) |
| `DEMO_PW_BANK003` | `bank_003` | `bank_staff` | BANK_003 (St. Jude Reserve) |
| `DEMO_PW_BANK004` | `bank_004` | `bank_staff` | BANK_004 (City West Blood Center) |
| `DEMO_PW_BANK005` | `bank_005` | `bank_staff` | BANK_005 (Lakeside Blood Bank) |
| `DEMO_PW_ADMIN` | `admin` | `admin` | All banks, hospitals & audit log |

---

## Notifications & Timezone

- **Notifications:** Defaults to the **simulated** provider (`SENT_SIMULATED` in the Notifications tab, zero credentials needed). Optional real providers activate when `SMTP_HOST`/`SMTP_USER`/`SMTP_PASSWORD` or `TELEGRAM_BOT_TOKEN`/`TELEGRAM_CHAT_ID` are set.
- **Timezone:** All timestamps are stored in UTC (`YYYY-MM-DDTHH:MM:SSZ`) and converted for display using `TIMEZONE` (default `Asia/Kolkata`) via Python `zoneinfo` + `tzdata`.

---

## Running Tests

The deterministic test suite uses a temporary SQLite database and makes **no** Gemini API calls:

```bash
python -m pytest tests/ -v
```

Coverage includes blood group normalization, compatibility across all three components, `validate_request` edge cases, RBAC permissions, hospital scoping, session-independent pending approvals, stock re-checks, double-approve refusal, notification lifecycle, lockout after 5 failures, append-only audit triggers, and CSV formula sanitization.

---

## Current Status

- **Deterministic logic:** Covered by 84 automated unit tests (`python -m pytest tests/ -v`).
- **Live six-agent run:** Has **not** been re-verified since the latest audit-log updates because the Gemini free-tier quota was exhausted.
- **Open verification item:** Confirming in a live six-agent run that the `TRANSFER_CREATED` audit row records the expected `username` and `REQ-` reference end-to-end remains open.

---

## Known Limitations

- Compatibility rules are simplified for an academic prototype (no antibody screen or crossmatching).
- Delivery ETAs use fixed average speeds (`dist_km / speed_kmh`) rather than live traffic.
- Each request is fulfilled from a single bank (multi-bank split orders are not yet supported).
- Login lockout state is held in memory and resets on app restart.
- Free-tier Gemini API rate limits (`429`/`503`) can affect live agent runs.

---

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for branch/PR rules and [TEAM_TASKS.md](TEAM_TASKS.md) for open teammate tasks.

# BloodBridge: AI-Powered Blood Supply Coordination Agent

BloodBridge helps hospitals find blood quickly. A hospital sends an urgent request, six AI agents check stock across connected blood banks, and the system recommends the best transfer. **An authorized person must approve every transfer before any stock changes.**

> **Disclaimer:** This is an academic prototype using sample data. It is decision support only, not a medical device. Real blood compatibility, crossmatching and release decisions must be made by qualified clinical staff.
>
> **Clinical disclaimer:** The plasma and platelet compatibility rules in this prototype are **simplified and must be verified against a current clinical transfusion medicine reference before any real use.** Red blood cell rules are also simplified (ABO only, no antibody screen).

---

## How it works

A request such as *"St. John Hospital urgently needs 8 units of O-positive red blood cells within 30 minutes"* passes through two phases:

**Phase 1 — Request Analysis:** A single agent parses the request into structured fields. Missing or unclear fields are returned to the user for completion before the analysis runs. This prevents the agents from guessing.

**Phase 2 — Five-agent analysis:** Only runs after all fields are validated.

| # | Agent | Responsibility |
|---|-------|----------------|
| 1 | Request Analysis Agent | Extracts hospital, blood group, component, quantity and deadline |
| 2 | Inventory Agent | Reads stock levels across all blood banks |
| 3 | Compatibility Agent | Applies compatibility rules for the requested component |
| 4 | Location and Logistics Agent | Checks which banks can deliver before the deadline |
| 5 | Priority Agent | Ranks the options that passed every check |
| 6 | Coordination Agent | Creates the transfer request and drafts messages, pending approval |

**Safety design:** the medical and logistics rules (compatibility, expiry, minimum reserve, delivery time) are plain Python functions in `tools.py`. The agents call them as tools, so the rules cannot be changed by the model. The transfer-creation tool also re-validates the chosen bank, so a bank that failed a safety check cannot be turned into a transfer. Stock is deducted only when a human clicks **Approve**, and stock is checked again at that moment.

### Rules enforced in code
- ABO red cell compatibility (for example, O+ can receive O+ and O−)
- Plasma: reverse ABO (Rh irrelevant); recipient AB+ can only use AB plasma, etc.
- Platelets: conservative identical ABO+Rh match only
- Each bank keeps a **minimum reserve**, which is never offered
- Blood expiring sooner than the component's minimum is rejected (3d for red cells, 1d for plasma/platelets)
- Delivery time (distance / speed) must meet the hospital's deadline
- Exact blood group matches are preferred, to save universal-donor O− stock

---

## Tech stack

- **Python** 3.12 or 3.13
- **CrewAI** for the multi-agent orchestration
- **Google Gemini** (free API tier) as the language model
- **SQLite** for banks, inventory and transfers
- **Streamlit** for the web interface
- **pytest** for the test suite

---

## Project structure

```
bloodbridge/
├── agents.py          # six CrewAI agents, two-phase run_phase1 / run_phase2
├── app.py             # Streamlit interface (login, tabs, Approve / Reject)
├── database.py        # creates the SQLite database with sample data
├── notify.py          # notification dispatch (simulated + optional SMTP/Telegram)
├── tools.py           # safety rules, stock search, transfer approval, auth
├── tests/
│   ├── conftest.py    # pytest fixtures (temp DB)
│   └── test_tools.py  # ~50 unit tests (no LLM calls)
├── requirements.txt   # Python packages
├── .env.example       # template for your API key (copy to .env)
├── .gitignore
└── README.md
```

`bloodbridge.db` is created when you run `database.py`. It is not committed to Git.

---

## Setup

### 1. Get the code
```
git clone <your-repository-url>
cd bloodbridge
```

### 2. Create and activate a virtual environment

**Windows**
```
python -m venv venv
venv\Scripts\activate
```
If PowerShell says scripts are disabled, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once and try again.

**Mac / Linux**
```
python3 -m venv venv
source venv/bin/activate
```

You should see `(venv)` at the start of your terminal line.

### 3. Install the packages
```
pip install -r requirements.txt
```
This can take several minutes.

### 4. Add your Gemini API key
1. Go to [aistudio.google.com](https://aistudio.google.com) and sign in with a personal Google account.
2. Click **Get API key**, then **Create API key**, and copy it.
3. Copy `.env.example` to a new file named `.env` and fill it in:
   ```
   GEMINI_API_KEY=your_key_here
   MODEL_NAME=gemini-3.5-flash-lite
   ```

**Never commit `.env` or share your key.** Each team member should use their own key. If a key leaks, delete it in AI Studio and create a new one.

### 5. Create the database
```
python database.py
```
This creates `bloodbridge.db` with five sample blood banks and prints the stock table and the demo account credentials. **Running it again resets all stock and deletes all transfers.**

### 6. Run the tests (optional but recommended)
```
pip install pytest
python -m pytest tests/ -v
```

### 7. Run the app
```
streamlit run app.py
```
The app opens at `http://localhost:8501`. Press Ctrl+C in the terminal to stop it.

---

## Demo accounts

> **DEMO ONLY — do not use in production. These accounts exist for testing.**

When you run `python database.py`, the terminal prints the generated passwords. You can fix them across resets by setting environment variables in `.env`:

| Variable | Username | Role | Scope |
|----------|----------|------|-------|
| `DEMO_PW_HOSPITAL` | `hospital1` | hospital_staff | St. John Hospital |
| `DEMO_PW_HOSPITAL2` | `hospital2` | hospital_staff | City Hospital |
| `DEMO_PW_HOSPITAL3` | `hospital3` | hospital_staff | Green Valley Hospital |
| `DEMO_PW_BANK001` | `bank_001` | bank_staff | BANK_001 (Central Blood Bank) |
| `DEMO_PW_BANK002` | `bank_002` | bank_staff | BANK_002 (Metro Health Depot) |
| `DEMO_PW_BANK003` | `bank_003` | bank_staff | BANK_003 (St. Jude Reserve) |
| `DEMO_PW_BANK004` | `bank_004` | bank_staff | BANK_004 (City West Blood Center) |
| `DEMO_PW_BANK005` | `bank_005` | bank_staff | BANK_005 (Lakeside Blood Bank) |
| `DEMO_PW_ADMIN` | `admin` | admin | All banks and transfers |

**Role permissions:**
- `hospital_staff` — submit requests, view their hospital's transfers
- `bank_staff` — approve or reject transfers from their bank only
- `admin` — full access including audit log

After 5 failed login attempts within 5 minutes, the account is temporarily locked.

---

## Notification providers

BloodBridge sends two draft messages (one to the blood bank, one to the hospital) when a transfer is created. By default these use the **simulated** provider, which marks them `SENT_SIMULATED` in the UI without sending anything — no credentials required.

Optional real providers (enabled when the env vars are present):
- **SMTP email:** set `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`
- **Telegram bot:** set `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`

Notification failures do **not** roll back an approval; errors are shown in the Notifications tab.

---

## Timezone

All timestamps are stored in UTC and displayed in the timezone set by the `TIMEZONE` env var (default: `Asia/Kolkata`). On Windows, `tzdata` must be installed (it is listed in `requirements.txt`).

---

## Using BloodBridge

1. Log in with one of the demo accounts (passwords printed by `python database.py`).
2. Type or paste a hospital request into the box (an example is pre-filled).
3. Click **Find blood**. Phase 1 parses the request; if any field is unclear, an editable form appears.
4. After Phase 2, review the recommended transfer and expand each agent's panel.
5. An authorised approver (bank_staff for that bank, or admin) clicks **Approve** to reserve stock, or **Reject** to cancel with no change.
6. After approval, notifications are sent (simulated by default).
7. The **Notifications** tab shows all messages and their status.
8. The **Audit Log** tab (admin only) records every login, approval and rejection.

### Try these scenarios
- `St. John Hospital urgently needs 8 units of O-positive red blood cells, delivery needed within 30 minutes.` → Central Blood Bank (exact match).
- Run the same request again after approving. Central no longer has enough free units, so Lakeside Blood Bank is chosen.
- `City Hospital needs 30 units of AB-negative red blood cells within 10 minutes.` → No bank qualifies; manual-review warning.
- Try submitting a request with the quantity missing to see the clarification form.
- Try approving as `hospital1` — permission is denied.

To restore the original demo data at any time, run `python database.py`.

---

## Running the tests

```
pip install pytest
python -m pytest tests/ -v
```

The test suite covers (all without LLM calls):
- `normalize_blood_group`: 15 cases including "O-positive", "O positive", "O neg", "AB+", garbage
- Compatibility for red blood cells, plasma and platelets
- `validate_request`: 14 edge cases including null fields, wrong types, out-of-range quantities
- Permission checks: hospital_staff cannot approve; bank_staff cannot approve another bank's transfer; admin can approve any
- Approval re-check: blocked when stock was depleted or expired between recommendation and approval
- Double-approve refused; approve-after-reject refused
- Notifications: saved as DRAFT on creation, sent after approval, cancelled after rejection
- Timezone conversion: UTC → IST, UTC → BST

---

## Current status

- **Deterministic logic:** Covered by automated unit tests (`python -m pytest tests/ -v`), including safety rules, permissions, hospital scoping, notifications, append-only audit triggers, and CSV export sanitization.
- **Live six-agent run:** Has **not** been re-verified since the latest audit-log changes because the Gemini free-tier quota was exhausted.
- **Open verification item:** Confirming in a live six-agent run that the `TRANSFER_CREATED` audit row records the expected `username` and `REQ-` reference end-to-end is still open.

---

## Troubleshooting

| Problem | What to do |
|---------|-----------|
| Error mentioning **503** or "high demand" | The model is busy. Wait a minute and retry, or update `MODEL_NAME` in `.env`. |
| Error mentioning **429** | Free-tier limit reached. Wait a minute and retry. |
| Error mentioning **404** or "model no longer available" | Model names change often. Update `MODEL_NAME` in `.env`. |
| Request hangs for more than 5 minutes | Press Ctrl+C, check your internet connection (turn off any VPN), and try again. |
| `No key found` or authentication errors | Check that `.env` is in the project root and has no spaces around the key. |
| `(venv)` is missing from the terminal | Activate the virtual environment again (step 2). |
| Streamlit asks for an email on first run | Press Enter to skip. |
| Login page appears blank | Try a hard refresh (Ctrl+Shift+R). |

---

## Known limitations and simplifications

- **Compatibility rules are simplified:** ABO only for red cells (no antibody screen), simplified plasma and platelet rules. See clinical disclaimer above.
- Uses sample data and fixed average speeds — not live traffic.
- A request is fulfilled from a single bank; cannot yet combine stock from multiple banks.
- Lockout is in-memory and resets when the app restarts.
- The free Gemini tier has rate limits and occasional outages.

## Possible extensions
- Split a large order across two or more banks
- Real travel times through a maps API
- Dashboard with expiry alerts and transfer charts
- Antibody screen and crossmatch tracking
- Shortage forecasting from past usage

---

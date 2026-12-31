<div align="center">

# 🌉 TallyBridge AI (`Tally-Agent`)
### Any accounting entries → review-ready Tally vouchers, plus money-to-recover across clients


[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![TallyPrime Compatibility](https://img.shields.io/badge/TallyPrime-2.0%20%7C%203.0%20%7C%204.0%20%7C%205.0+-orange.svg)](https://tallysolutions.com/)
[![OCR Engine](https://img.shields.io/badge/OCR-Baidu%20PP--OCRv4%20(100%25%20Offline)-brightgreen.svg)](#-dual-ocr--extraction-engines)
[![Double Entry](https://img.shields.io/badge/Accounting-Strict%20Double--Entry%20(Dr%20%3E%20Cr)-emerald.svg)](#-stage-2-smart-staging--entity-normalization)
[![Safe Staging](https://img.shields.io/badge/Ingestion-Optional%20Vouchers%20(Zero--Risk)-amber.svg)](#-safe-staging-optional-vouchers-in-tallyprime)

<p align="center">
  <b>Turn any accounting entries — bank, sales, purchase, journal, payment or receipt documents — into balanced, review-ready Tally vouchers, and rank blocked money across clients by rupees × deadline.</b><br>
  Runs 100% locally on CPU with zero cloud costs, or scales with Multimodal AI.
</p>

[Quick Start](#-quick-start) •
[Web Studio](#-executive-web-studio) •
[CLI Pipeline](#-cli-usage--examples) •
[Supported Banks](#-supported-banks--formats) •
[Tally Setup](#%EF%B8%8F-tallyprime-configuration) •
[Architecture](#-architecture--workflow)

---

</div>

## Hosted platform, mobile app, connectors & admin console

The same server also runs the hosted product (see `DEPLOY.md`):

```
 Mobile app ──Bearer──┐
 Web ──session────────┤  ┌─────────────────────────────────┐
 Admin ──token────────┴─▶│ web/server.py                   │
                         │  /  web app   /admin  console   │
                         │  /api/platform/*  control plane │
                         │  /api/mobile/v1/* mobile API    │
                         │  platform/ SQLite: users,       │
                         │  workspaces, credits-only       │
                         │  credits ledger, usage, audit,  │
                         │  provider-bound cloud consent,  │
                         │  signed job queue               │
                         └───────────────┬─────────────────┘
                            signed jobs  │ ▲ outbound poll only
                                         ▼ │
                              connector_agent (Tally PC,
                              --executor tally) ──▶ TallyPrime
                              connectors/ ──▶ Odoo / Zoho Books /
                              QuickBooks / Xero (live APIs) and
                              Busy / Marg / Vyapar / Excel / GST
                              portal (honest file import/export)
```

- **Admin console** at `/admin` (token from `PLATFORM_ADMIN_TOKEN`,
  fail-closed without it): view users/workspaces, grant credits,
  suspend/reactivate, pairing-code minting, agents, usage/audit,
  masked Cloud AI key slot, connector table. Signup is self-serve
  and active immediately with 100 starter credits (one grant per
  mailbox; disposable domains refused, IP/device caps) — no approval,
  no trial; checkout is an honest `payments_not_live` placeholder.
  Privacy/terms/support pages at `/privacy`, `/terms`, `/support`
  (support email is an honest not-yet-published placeholder unless
  `SUPPORT_EMAIL` is set).
- **Mobile API** implements `mobile/API_CONTRACT.md`: self-serve
  email/password or web-session exchange → bearer tokens, credits,
  pending/completed vouchers, local-parse uploads, idempotent approve
  that enqueues a signed Tally job, connector list + pairing.
- **Enforcement**: parsing/review/AI drafting are included for
  registered hosted workspaces; the only charge is 1 credit per
  voucher posted to Tally (held when queued, refunded on fail/cancel/
  72h queue expiry). Provider-bound consent grants are needed before
  cloud egress; demo and local single-user mode are exempt. Ledger
  masters sync via the connector (`tally.masters` job, cached and
  shown in Connect Tally/review); auto-create missing ledgers is OFF
  by default.
- **Deploy**: `Dockerfile` + `docker-compose.yml` + `.env.example`;
  TLS, backup and onboarding steps in `DEPLOY.md`.


## 📌 Overview

**TallyBridge AI** is an open-source, production-ready document ingestion pipeline and executive Web Studio designed to bridge the gap between unstructured financial documents (bank statements, vendor invoices, credit card bills, receipt scans) and **TallyPrime / Tally.ERP 9**.

Traditional automation tools struggle with messy payment rail descriptions (`UPI/`, `NEFT CR-`, `IMPS/`, `ACH/`), encrypted PDFs, inverted debit/credit ordering, and false fuzzy matching collisions. TallyBridge AI solves these challenges through:

1. **Dual Extraction Engines**: Instant on-device execution via **Baidu PP-OCRv4** (100% offline, zero cloud tokens, complete financial privacy) or **Multimodal Cloud LLMs** (OpenRouter / OpenAI / Claude) for unstructured multi-page documents.
2. **Indian Banking Entity Cleaner**: Cleans 31+ transaction patterns, eliminates IFSC/rail noise, and prevents merchant-to-bank collisions.
3. **Strict Double-Entry Enforcement**: Guarantees Debits precede Credits (`ISDEEMEDPOSITIVE` compliance) with ₹0.00 balance discrepancy verification.
4. **Zero-Risk Staging via Optional Vouchers**: Ingests vouchers into Tally's **Optional Register**, allowing accountants to audit and convert them via `Ctrl + A` without premature trial-balance impact.

---

## 🏗 Architecture & Workflow

```
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                                   DOCUMENT INGESTION                                   │
│  PDF (e-Statements) • Excel (.xlsx/.xls) • CSV / TSV • Scanned Images (.png/.jpg)      │
└───────────────────────────────────────────┬────────────────────────────────────────────┘
                                            │
                                            ▼
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                                DUAL EXTRACTION ENGINES                                 │
│  ⚡ Baidu PP-OCRv4 (100% Offline / CPU)      ☁️ Multimodal Cloud LLM (OpenRouter/OpenAI)│
│  ↳ Instant on-device table extraction        ↳ Complex multi-page invoices & layouts   │
└───────────────────────────────────────────┬────────────────────────────────────────────┘
                                            │
                                            ▼
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                        INDIAN BANKING NORMALIZATION & STAGING                          │
│  • Strip IFSC codes & rail prefixes (UPI, NEFT, IMPS, EDC, POS, ACH, BIL)              │
│  • Anti-Collision Fuzzy Matcher (guarantees merchants never match bank masters)         │
│  • Double-Entry Order: Debits (<AMOUNT < 0>) strictly precede Credits (<AMOUNT > 0>)   │
│  • Auto-balancing & mathematical balance validation (Δ = ₹0.00)                        │
└───────────────────────────────────────────┬────────────────────────────────────────────┘
                                            │
                                            ▼
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                              TALLY XML GATEWAY (PORT 9000)                             │
│  • Auto-provision missing Master Ledgers (Sundry Debtors, Creditors, Expenses, Loans)  │
│  • Post as Safe Optional Vouchers (<ISOPTIONAL>Yes</ISOPTIONAL>)                       │
│  • Line-item audit narration injection into <ALLLEDGERENTRIES.LIST>                    │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

---

## ✨ Key Features

### ⚡ Dual OCR & Extraction Engines
* **Baidu PP-OCRv4 (100% Offline)**: Runs on local CPU via ONNX Runtime. Zero cloud API calls, zero credit costs, and 100% privacy for sensitive financial statements.
* **Multimodal Cloud AI**: Supports OpenRouter, OpenAI (`gpt-4o`, `gpt-4o-mini`), Meta Llama 3.3, and Google Gemini for dense invoices.
* **Deterministic Tabular & PDF Fallback**: Mathematical verification of running balances (`prev_bal ± amt == closing`) with automatic blank-password decryption for encrypted Indian bank PDFs.

### 🧠 Indian Banking & Entity Cleaner
* **Strips Payment Rail Noise**: Cleans prefixes like `EDC/POS SWIPE/AMAZON INDIA` $\rightarrow$ `Amazon India`, `NEFT CR-HDFC0001-Salary` $\rightarrow$ `Salary`, and `TP ACH ICICI BANK` $\rightarrow$ `ICICI Loan EMI`.
* **Bank Collision Guard**: Prevents corporate name stop-word collisions (e.g. `Amazon India` will never erroneously fuzzy-match `State Bank of India`).
* **Cash & Contra Auto-Detection**: Correctly classifies ATM withdrawals and cash deposits (`BY CASH CDM DEP`, `MICRO ATM`) into `Contra` vouchers.
* **Masters sync, safe by default**: ledger masters sync from Tally through the connector and are cached for matching. Auto-create missing ledgers is **off by default** (near-duplicates pollute real books); when explicitly enabled, names matching an existing master map to that master instead of creating a twin.

### 🛡 Safe Staging: Optional Vouchers in TallyPrime
* **Non-Destructive Ingestion**: Vouchers are ingested with `<ISOPTIONAL>Yes</ISOPTIONAL>`. They land in Tally's **Optional Voucher Register** under *Exception Reports*.
* **Zero Impact on Financials**: Optional vouchers do not alter the Day Book, Profit & Loss, or Balance Sheet until approved.
* **1-Keystroke Conversion**: In TallyPrime, press `Alt + G` $\rightarrow$ `Optional Vouchers` $\rightarrow$ press `Ctrl + A` on any voucher to make it a regular transaction.

---

## 🏦 Supported Banks & Formats

TallyBridge AI is tested and verified across major Indian banking rails:

| Bank / Institution | Statement Format | Rail / Detection Type | Status |
| :--- | :--- | :--- | :---: |
| **State Bank of India (SBI)** | `.csv` | NetBanking Metadata Header | ✔ Verified |
| **HDFC Bank** | `.pdf` (Password/Plain) | Scanned e-Statement (5-page running bal) | ✔ Verified |
| **HDFC Bank** | `.xlsx` | NetBanking Export Format | ✔ Verified |
| **ICICI Bank** | `.xlsx` | Detailed Transaction Remarks | ✔ Verified |
| **Axis Bank** | `.csv` | Split Debit / Credit Columns | ✔ Verified |
| **Kotak Mahindra Bank** | `.csv` | Single Amount + Dr/Cr Suffix | ✔ Verified |
| **Punjab National Bank (PNB)** | `.csv` | Retail Banking Statement | ✔ Verified |
| **Bank of Baroda (BOB)** | `.csv` | Passbook Export | ✔ Verified |
| **Scanned Passbooks / Invoices** | `.png`, `.jpg`, `.webp` | Baidu PP-OCRv4 Optical Inspection | ✔ Verified |

---

## 🚀 Quick Start

### 1. One-click start (recommended)

```bash
git clone https://github.com/somitmittal/Tally-Agent.git
cd Tally-Agent
./start.sh        # macOS / Linux — creates .venv, installs once, launches
# Windows: double-click start.bat
```

Then open http://127.0.0.1:8080 and choose **Explore the demo — no sign-in** to see the
money-to-recover queue with invented sample data, or connect TallyPrime from the
guided setup in the top bar (demo Tally is available for safe practice posting).

Manual setup, if you prefer:
```bash
python3 -m venv .venv
source .venv/bin/activate

# Install dependencies
pip install -r requirements.txt
```

### 2. Configure Environment (Optional for Cloud AI)

If using Cloud LLMs, create a `.env` file in the project root:

```bash
# .env
LLM_BASE_URL="https://openrouter.ai/api/v1"
LLM_API_KEY="sk-or-v1-..."
LLM_MODEL="meta-llama/llama-3.3-70b-instruct"

# Or for direct OpenAI:
# OPENAI_API_KEY="sk-..."
```
*(If you only use the offline Baidu PP-OCRv4 engine or deterministic parsers, no API key is required!)*

### AI engine for Ask AI / one-line entries (Ollama local, OpenRouter free, or Gemini free)

The copilot and natural-language entry intake parse English/Hinglish with an
LLM into strict JSON slots; **every figure is computed and validated locally**
— the model never supplies amounts, tax or answers. Provider priority:

1. **Ollama local (recommended, private)** — one step:
   ```bash
   ollama pull qwen2.5:7b   # ~4.7 GB, ~6-8 GB RAM; weak PCs: qwen2.5:3b + OLLAMA_MODEL=qwen2.5:3b
   ```
   Keep Ollama running; TallyBridge detects it automatically
   (`OLLAMA_HOST` default `http://localhost:11434`, `OLLAMA_MODEL` to change
   model). Nothing leaves the computer.
2. **OpenRouter free API** — get a free key from openrouter.ai, set it in
   the server environment and restart:
   ```bash
   OPENROUTER_API_KEY=...        # never paste into chat or code
   TALLYBRIDGE_OPENROUTER_CONSENT=yes
   # optional: OPENROUTER_MODEL=nvidia/nemotron-3.5-super-vl:free (default; a specific free
   # model with structured outputs, chosen over the openrouter/free random
   # router for reproducibility — verify availability on openrouter.ai/models)
   ```
   OpenRouter is used only after explicit consent — BOTH
   `TALLYBRIDGE_OPENROUTER_CONSENT=yes` on the server AND the consent box
   ticked in the AI engine card (either one off = nothing sent): the typed
   sentence — client names/amounts included — goes to OpenRouter and the
   upstream provider serving the model, and free-model data policies vary
   by provider (some may retain/train). Free limits are about 20
   requests/minute and 50/day without purchased credits. Prefer Ollama
   local for real client data.
3. **Gemini free API (key can be added later)** — get a free key from
   Google AI Studio, set it in the server environment and restart:
   ```bash
   GEMINI_API_KEY=<your key>   # never commit or paste into chat
   # optional: GEMINI_MODEL=gemini-3.5-flash-lite (default; gemini-2.0-flash is shut down)
   ```
   Gemini is used only after explicit free-tier consent — BOTH
   `TALLYBRIDGE_GEMINI_CONSENT=yes` on the server AND the consent box ticked
   in the AI engine card (either one off = nothing sent; ticking the box
   alone does nothing): Google may use
   free-tier sentences — client names/amounts included — to improve its
   products, with possible human review. Prefer Ollama local or a paid tier
   for real client data. Amounts, tax and answers are computed locally.
   Total LLM budget is ~8s across providers (`TALLYBRIDGE_LLM_TIMEOUT`).
4. **Offline rules** — always available when none is configured; the UI
   pill and every answer disclose which engine parsed it and any fallback
   reason. Use **Test connection** in the AI engine card to verify setup.

> **Grammar freeze (critic round 9, 23 Dec 2026).** The deterministic
> Hinglish grammar + validator are frozen after the round-9 safety fixes.
> More synonym whack-a-mole against invented sentences is diminishing
> returns and overfits the test corpus. **The next AI verdict must come
> from a live model**: supervised test on sample/demo data only, bulk
> approve off, nothing auto-posted — Ollama local (`qwen2.5:7b`), OpenRouter
> free (`nvidia/nemotron-3.5-super-vl:free`) or Gemini, each cloud route with consent AND +
> key via secure server env. Protocol: 60 held-out
> fresh CA-staff sentences (entries + copilot), zero silent wrong
> direction/amount-role/operator, ≥90% correct scope/legs, no wrong draft
> at ≥75% confidence, p50 ≤3s / p95 ≤8s, plus fallback drills (model down,
> cancel, consent off). Only live failures — not new invented synonyms —
> reopen grammar work.

---

## 🖥 Executive Web Studio

The web app supports light and dark themes. Use Ctrl/⌘ K to ask the agent and Ctrl/⌘ Shift K to jump between desks.

The Python server and Tauri use the checked-in static assets. For UI changes, run `npm ci` and `npm run build:ui`. Edit the React components in `web/ui` and Tailwind v4 tokens in `web/global.css`. The build updates the marked regions across the HTML pages in `web/static` and compiles `web/static/css/global.css`. Existing desk layouts stay in a lower cascade layer. Run the build before refreshing the demo captures with `scripts/make_demo_storyboard.py`.

The [Cross UI Kit button](https://github.com/crossuikit/crossuikit/tree/3d58055a3655124aa506f5a47d97a8259e0ee33f/packages/core/src/components/Button) and its MIT license are in `web/ui/cross-ui`. The build renders components to static HTML and templates, so the browser needs no React runtime.

```bash
# Launch the Web Studio (default port 8080)
./run_ui.sh

# Or launch on a custom port
python app.py --port 8080
```

Open **`http://localhost:8080`** in your browser.

<div align="center">
  ![TallyBridge AI UI](sample_data/hdfc_bank_statement.png){width=750 style="border-radius:12px; box-shadow:0 10px 30px rgba(0,0,0,0.5);"}
</div>

### Features of the Web Studio:
* **Interactive 3-Step Stepper**: `1. Upload File` $\rightarrow$ `2. Review & Edit` $\rightarrow$ `3. Post to Tally`.
* **Engine Switcher**: Toggle between `⚡ Baidu PP-OCRv4 (100% Offline)` and `☁️ Multimodal AI`.
* **Live Double-Entry Validator**: Instant green `100% BALANCED` pill confirming debits equal credits.
* **Chart of Accounts Autocomplete**: Live search against active Tally master ledgers.
* **Tally Gateway Connection Hub**: Live ping to Tally XML Gateway (`localhost:9000`) with a built-in Mock Server toggle.

---

## 💻 CLI Usage & Examples

### Basic Ingestion

```bash
# Post an Excel bank statement into live Tally
python pipeline.py --file sample_data/hdfc_statement.xlsx

# Post multi-page encrypted/plain PDF bank statement
python pipeline.py --file sample_data/hdfc-bank.pdf

# Auto-approve without interactive prompts
python pipeline.py --file sample_data/sbi_statement.csv --auto-approve
```

### Offline & Privacy-First Execution (Baidu PP-OCRv4)

```bash
# Extract and preview an image/passbook using 100% offline CPU OCR
python pipeline.py --file sample_data/hdfc_bank_statement.png --use-baidu --dry-run

# Run standalone Baidu OCR inspection tool
python test_baidu_direct.py sample_data/hdfc_bank_statement.png
```

### Dry-Run & Staging Preview

```bash
# Validate extraction and double-entry balance without modifying Tally
python pipeline.py --file sample_data/axis_statement.csv --dry-run
```

### Tally Educational Mode

```bash
# Snap voucher dates to valid Educational Mode days (1st, 2nd, 31st of active month)
python pipeline.py --file sample_data/sbi_statement.csv --edu-mode
```

### Mock Tally Mode (Testing Without Live Tally)

```bash
# Uses the built-in XML Gateway simulator on port 9000
python pipeline.py --file sample_data/icici_statement.xlsx --mock
```

### Command Line Reference

| Flag | Description | Default |
| :--- | :--- | :---: |
| `--file <path>` | Input document (PDF, Excel, CSV, PNG, JPG, TXT) | *Required* |
| `--company <name>`| Target company name in Tally | Active Company |
| `--host <url>` | Tally XML Gateway Host | `http://localhost` |
| `--port <num>` | Tally XML Gateway Port | `9000` |
| `--use-baidu` | Force 100% offline Baidu PP-OCRv4 engine | `False` |
| `--dry-run` | Extract and balance transactions without posting | `False` |
| `--auto-approve` | Commit vouchers directly without prompt | `False` |
| `--direct-commit` | Post as Regular Vouchers instead of Optional | `False` (Optional) |
| `--edu-mode` | Auto-adjust dates for Tally Educational Mode | `False` |
| `--mock` | Spin up built-in mock Tally server | `False` |
| `--pdf-password` | Password for encrypted bank statement PDFs | `None` |
| `--max-pdf-pages`| Maximum PDF pages to process | `150` |

---

## ⚙️ TallyPrime Configuration

To enable TallyPrime to accept vouchers via its native XML Gateway:

1. Open **TallyPrime** and select your company.
2. Press **`F1` (Help)** $\rightarrow$ **Settings** $\rightarrow$ **Connectivity**.
3. Under **Client/Server configuration**:
   * Set **TallyPrime acts as**: `Both` or `Server`.
   * Set **Port**: `9000`.
4. Press **`Ctrl + A`** to save settings and restart TallyPrime if prompted.

### How to Inspect Ingested Vouchers in Tally:
1. In TallyPrime, press **`Alt + G`** ("Go To").
2. Type **`Optional Vouchers`** and select it under **Exception Reports**.
3. Review your staged vouchers in the **Optional Voucher Register**.
4. Press **`Enter`** to open any voucher, and press **`Ctrl + A`** to save it as a live regular voucher.

---

## 🧪 Testing & Verification

Run the comprehensive test suite verifying all 8 Indian bank statement formats:

```bash
# Run comprehensive bank test matrix
python test_all_banks.py
```

Expected output:
```
====================================================================
 RUNNING COMPREHENSIVE TEST SUITE FOR ALL MAJOR INDIAN BANKS 
====================================================================
State Bank of India (SBI)    [CSV]   : 8 Vouchers  | 100% Balanced | PASS
HDFC Bank                    [XLSX]  : 5 Vouchers  | 100% Balanced | PASS
ICICI Bank                   [XLSX]  : 4 Vouchers  | 100% Balanced | PASS
Axis Bank                    [CSV]   : 4 Vouchers  | 100% Balanced | PASS
Kotak Mahindra Bank          [CSV]   : 4 Vouchers  | 100% Balanced | PASS
Punjab National Bank (PNB)   [CSV]   : 3 Vouchers  | 100% Balanced | PASS
Bank of Baroda (BOB)         [CSV]   : 3 Vouchers  | 100% Balanced | PASS
HDFC Bank (Passbook Scan)    [PNG]   : 7 Vouchers  | 100% Balanced | PASS
====================================================================
✔ All 8 bank formats verified and passed!
```

---

## 📂 Project Structure

```
Tally-Agent/
├── app.py                     # Web Studio application launcher
├── run_ui.sh                  # One-click startup shell script for Web Studio
├── pipeline.py                # Core ingestion pipeline CLI & orchestrator
├── ai_parser.py               # Universal AI Parser, Baidu PP-OCRv4, & Indian entity cleaners
├── tally_client.py            # Tally XML Gateway client (XML generation & HTTP transport)
├── mock_tally_server.py       # In-memory mock Tally server for testing without Tally
├── test_all_banks.py          # Regression test suite for Indian bank formats
├── test_baidu_direct.py       # Direct diagnostic tool for Baidu PP-OCRv4
├── requirements.txt           # Python dependencies
├── sample_data/               # Sample bank statements (HDFC PDF, Axis CSV, SBI, Scans)
└── web/
    ├── server.py              # Lightweight HTTP backend for Web Studio
    └── static/
        ├── index.html         # Executive dark-themed UI
        ├── css/style.css      # Design system & responsive layout
        └── js/app.js          # Client-side reactivity, autocomplete & balance validator
```

## 💰 Stuck-Money Desk & 🚦 Month-Close Gate (ecosystem modules)

Beyond voucher entry, two offline modules work across a CA firm's client base:

- **Stuck-Money Desk** (`stuck_money.py`): one ranked queue for GST ITC blocked by supplier non-filing, TDS credit missing in 26AS/AIS, MSME receivables past the 15/45-day limit, AP Sec 43B(h) risk, and export incentives/refunds in query. Items are ranked by rupees × deadline urgency, with an evidence checklist, a chase draft for human approval, status tracking and a recovered-rupees report. Nothing is sent or filed automatically.
- **Month-Close Gate** (`intake_gate.py`): before posting a client-month, checks expected-document completeness, duplicate files/vouchers, wrong-entity GSTIN, wrong/partial period, bank-statement continuity from last month's close, and statement arithmetic. Blocking exceptions stop the Tally push unless a reviewer records an override reason.

**Phase 2 — Import Centre + Contacts & Follow-ups** (`ecosystem_phase2.py`): import real exports with preview, column mapping, per-row errors and re-import deduplication — Tally bill-wise outstanding (XML/Excel/CSV), receivables ageing (invoice-level and bucket matrix), purchase register matched against GSTR-2B JSON for blocked ITC, TDS books vs Form 26AS (TRACES caret text/CSV/JSON) and AIS (decrypted grid JSON or category CSV; the encrypted portal download must be opened in the official AIS Utility first). A counterparty contact master (GSTIN/PAN/TAN/email/WhatsApp, CSV import/export) is matched to exceptions with unmatched counterparties surfaced, and reply tracking records human-approved chases, replies, promises, partial/full recovery with evidence notes, follow-ups due and recovered-rupees attribution. The software sends nothing and files nothing.

**Phase 3 — GST monthly close pack** (`gst_close.py`, backend/API): per client + period workspace over an ITC lifecycle register (IGST/CGST/SGST/cess, supplier/invoice/payment dates, 180-day countdown) covering Rule 37 proportionate reversal + labelled Sec 50 interest estimate + reclaim on payment, Rule 37A supplier-GSTR-3B reversal/reclaim, Sec 16(4) deadline, IMS accept/reject/pending ageing with human decision recording, GSTR-3B Table 4 readiness (4A/4B/4C/4D by head with drilldown and variances), close checklist with readiness score/blockers, supplier chase drafts matched to Phase 2 contacts and shaped for the Stuck-Money queue, CSV/JSON exports, persistence with re-import dedupe, and an adapter over Phase 2 purchase-register/GSTR-2B/payables imports. Screening aid only — no auto-filing, no portal actions, no messages sent. API + payloads: `sample_data/phase3/README.md`.

**Phase 4 — Income Tax / TDS desk** (`income_tax.py`, primary sidebar section): per client + FY workspace with readiness checklist/blockers/sign-off; TDS receivable lifecycle (books vs Form 26AS/AIS/Form 16A: matched, short/missing/excess credit, wrong PAN/TAN/section/quarter) with deductor correction tracker, evidence checklist and human-approved chase drafts linked to Phase 2 contacts/Stuck-Money; AIS/TIS feedback evidence desk (duplicate/wrong-amount/not-mine/already-offered/exempt/missing categories, feedback drafts, manual status — taxpayer submits on the portal); TDS payable ageing as deductor (deposit due dates incl. March rule, challan mapping, quarterly statement readiness 24Q/26Q/27Q/27EQ, PAN errors, lower-deduction certificate expiry, Form 16/16A tracker, labelled Sec 201/234E interest/late-fee screening estimates); advance-tax planner (15/45/75/100% instalments, presumptive single instalment, shortfall/next due, 234B/234C screening estimates with assumptions, reminder draft). FY 2026-27 is a tax year under the Income-tax Act, 2025 (forms 138/140/143/144, 130/131; sections 424/425/427/398); earlier years stay under the 1961 Act. Screening aid only, not tax advice — no auto-filing, no portal submission, no messages sent. API + payloads: `sample_data/phase4/README.md`.

**Phase 5 — Balance Sheet / Audit readiness + premium UI** (`close_audit.py`, primary sidebar section): per client + FY close workspace with entity type, close checklist, weighted readiness, blockers/warnings, preparer/reviewer sign-off and lock/reopen with reason + audit trail; trial-balance import/mapping to schedules with unmapped/abnormal/suspense-ageing/prior-year-variance flags; 12 schedule areas with evidence checklists; MSME 43B(h) / Sec 37(2)(g) evidence pack (micro/small screening, acceptance-based due dates, disallowance + labelled interest screening); confirmations tracker (debtors/creditors/loans/bank/related party, differences, alternative procedures, human-sent draft letters); bill-wise allocation repair suggestions with confidence/reasons and human approve/reject (never auto-posts); audit/PBC query desk; tax-audit clause-ready workpapers (Form 3CD clauses / Form 26 under the Income-tax Act, 2025). Screening/workpapers only — not an audit opinion, certified balance sheet or tax advice; nothing filed or sent. API + payloads: `sample_data/phase5/README.md`. The Web Studio also gained a premium design system: navy gradient Home command centre with money-at-stake hero and GST/TDS/Balance-Sheet readiness rings, grouped SVG-icon sidebar, glass topbar, KPI/quick-action cards, elegant tables/pills, light + dark themes and mobile navigation.

**Phase 6 — Export Desk** (`export_desk.py`, primary sidebar section): per client + FY + IEC workspace with 12-item checklist, weighted readiness/blockers and sign-off; shipment/shipping-bill reconciliation (invoice/FOB vs GSTR-1, IGST vs GSTR-3B, LEO/EGM, GSTIN); incentives/refunds tracker (RoDTEP continued till 31 Dec 2026 per DGFT Notification 41/2026-27, duty drawback, IGST Rule 96 refund, LUT/RFD-01 Rule 89 refund) with e-scrip 2-year expiry — expected amounts are inputs, no rates/caps computed; RFD deficiency desk (reply-due is a configurable internal target, human files fresh RFD-01); FEMA realisation ageing (9 months, 12 if INR invoiced/settled, extension/write-off screening, >1yr caution risk, e-BRC/FIRA tracking, buyer + AD-bank draft letters); obligations (LUT, IEC Apr–Jun update, AD code, EPCG/Advance Authorisation EO); ranked exception queue (₹ × urgency) with a non-overlapping stuck total. Screening only — not customs/FEMA/GST advice; nothing filed, transferred or sent. API + payloads: `sample_data/phase6/README.md`.

Try them in the Web Studio tabs (**Import Centre → Load synthetic Phase 2 demo**), or run the tests (synthetic data only):

```bash
python -m unittest test_ecosystem_modules test_phase2_modules test_phase3_modules test_phase4_modules test_phase5_modules test_phase6_modules -v
```

Demo datasets: `sample_data/stuck_money_demo.json`, `sample_data/intake_gate_demo.json`, `sample_data/phase2/`, `sample_data/phase3/`, `sample_data/phase4/`, `sample_data/phase5/`, `sample_data/phase6/` (synthetic fixtures mimicking real export structures).

---

## 🤝 Contributing

Contributions are warmly welcomed! To contribute:

1. Fork the Project.
2. Create your Feature Branch (`git checkout -b feature/AmazingFeature`).
3. Commit your Changes (`git commit -m 'Add some AmazingFeature'`).
4. Push to the Branch (`git push origin feature/AmazingFeature`).
5. Open a Pull Request.

---



<div align="center">
  <sub>Built with ❤️ for Indian Chartered Accountants, CFOs, and Accounting Automation Engineers.</sub>
</div>


## AI-native operating model

TallyBridge is agent-first, human-approved:

- **Cmd-K copilot** — ask in plain language ("money to recover for Sharma", "GST blockers", "why is the top item critical?"). Answers are computed from your local data only; figures are never invented by a model.
- **Agent inbox** — Extract, Recon, Chaser and Close agents prepare ranked proposals with confidence, reasons and drafts. You approve, edit or reject; every decision is audit-logged. Nothing posts or sends automatically.
- **Any-entries intake** — type one line ("Paid rent 45000 from HDFC yesterday", "Sold goods 118000 to Acme with 18% GST") to get a balanced, review-ready voucher draft with ledger suggestions and GST flags.
- **Visible learning** — corrections become rules ("Swiggy → Staff Welfare") and are shown when applied.
- **Honest AI** — deterministic/offline by default. A cloud model, only if you configure one, is used for phrasing, never for figures.

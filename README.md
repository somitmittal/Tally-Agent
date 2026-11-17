<div align="center">

# 🌉 TallyBridge AI (`Tally-Agent`)
### Intelligent Document Ingestion & Double-Entry Voucher Automation Suite for TallyPrime

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![TallyPrime Compatibility](https://img.shields.io/badge/TallyPrime-2.0%20%7C%203.0%20%7C%204.0%20%7C%205.0+-orange.svg)](https://tallysolutions.com/)
[![OCR Engine](https://img.shields.io/badge/OCR-Baidu%20PP--OCRv4%20(100%25%20Offline)-brightgreen.svg)](#-dual-ocr--extraction-engines)
[![Double Entry](https://img.shields.io/badge/Accounting-Strict%20Double--Entry%20(Dr%20%3E%20Cr)-emerald.svg)](#-stage-2-smart-staging--entity-normalization)
[![Safe Staging](https://img.shields.io/badge/Ingestion-Optional%20Vouchers%20(Zero--Risk)-amber.svg)](#-safe-staging-optional-vouchers-in-tallyprime)

<p align="center">
  <b>Turn multi-page bank statements, Excel sheets, and scanned invoices into verified, balanced Tally vouchers in seconds.</b><br>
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
* **Auto-Provisioning of Masters**: Auto-creates missing party ledgers under their correct parent groups (`Sundry Debtors`, `Sundry Creditors`, `Loans (Liability)`, `Indirect Expenses`, `Indirect Incomes`).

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

### 1. Clone & Set Up Environment

```bash
# Clone the repository
git clone https://github.com/somitmittal/Tally-Agent.git
cd Tally-Agent

# Create and activate virtual environment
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

---

## 🖥 Executive Web Studio

TallyBridge AI includes an interactive, executive dark-themed Web Studio.

```bash
# Launch the Web Studio (default port 8080)
./run_ui.sh

# Or launch on a custom port
python app.py --port 8080
```

Open **`http://localhost:8080`** in your browser.

<div align="center">
  <img src="https://raw.githubusercontent.com/somitmittal/Tally-Agent/main/sample_data/hdfc_bank_statement.png" alt="TallyBridge AI UI" width="750" style="border-radius: 12px; box-shadow: 0 10px 30px rgba(0,0,0,0.5);" />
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

---

## 🤝 Contributing

Contributions are warmly welcomed! To contribute:

1. Fork the Project.
2. Create your Feature Branch (`git checkout -b feature/AmazingFeature`).
3. Commit your Changes (`git commit -m 'Add some AmazingFeature'`).
4. Push to the Branch (`git push origin feature/AmazingFeature`).
5. Open a Pull Request.

---

## 📄 License

Distributed under the **MIT License**. See `LICENSE` for more information.

---

<div align="center">
  <sub>Built with ❤️ for Indian Chartered Accountants, CFOs, and Accounting Automation Engineers.</sub>
</div>

# Tally AI Ingestion Bridge

Production-ready pipeline & executive web studio to extract accounting records from multi-format files (Excel, CSV, TSV, PDF, Scanned Images, TXT) and ingest them into TallyPrime / Tally.ERP 9 via Tally's XML Gateway.

---

## 🚀 Web Frontend Studio (New)

A modern, executive dark-themed Web UI with live balance checking, fuzzy ledger autocomplete against your Tally chart of accounts, interactive voucher editor, and 1-click **Optional Voucher** generation.

### Launch the Web UI:
```bash
./run_ui.sh
# Or specify a custom port:
./run_ui.sh 8080

# Or via Python directly:
python app.py --port 8080
```
Open **`http://localhost:8080`** in your browser.

### Key Features:
1. **Universal Multi-format Drag-and-Drop**: Upload PDF (including password-protected bank e-statements), Excel (`.xlsx`, `.xls`), CSV, TSV, Scanned passbooks/receipts (`.png`, `.jpg`, `.jpeg`, `.webp`), or text.
2. **Instant Sample Starters**: 1-click load for verified HDFC Bank Statement (PDF), Axis Bank CSV, ICICI XLSX, Invoices XLSX, or Passbook PNG.
3. **Interactive Voucher Staging**:
   - Live double-entry balance check: Debits & Credits strictly balance to `0.00` with instant visual indicators.
   - 1-click **Auto-Balance**: automatically recalculates and balances rounding discrepancies.
   - Editable Voucher Types (`Payment`, `Receipt`, `Contra`, `Purchase`, `Sales`, `Journal`).
   - Real-time Ledger Autocomplete: live search against active Tally master ledgers.
   - Add/Remove Entry Lines, Split Vouchers, and Delete/Add new vouchers.
3. **Dual OCR & AI Engines (Direct & Offline)**:
   - **⚡ Baidu PP-OCRv4 (100% Offline Engine)**: Instant on-device CPU execution, zero cloud calls, zero token costs, complete privacy for sensitive bank statements.
   - **☁️ Multimodal Cloud LLM**: Uses OpenRouter / OpenAI for complex multi-page invoices.
   - Toggle directly on the UI or via CLI flag `--use-baidu`.
4. **Tally Connection Hub & Mock Switch**:
   - Real-time status indicator of Tally XML Gateway (`localhost:9000`).
   - 1-click **Mock Server switch** to test end-to-end ingestion even if physical Tally isn't running on your Mac.
5. **Auditable Ingestion Options**:
   - **Create as Optional Vouchers** (Default & Recommended): Postings land safely in Tally's Optional Register for verification without immediately impacting financial statements.
   - **Auto-create Missing Ledgers**: Registers new parties under Sundry Creditors/Debtors or Incomes/Expenses.
   - **Educational Mode Compliance**: Auto-adjusts dates to 1st/2nd/31st of the month if using Tally in Educational Mode.
   - Downloadable audit log JSON upon completion.

---

## 💻 CLI Usage

1. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
2. Enable XML Server in Tally:
   * Open TallyPrime -> Press **F1** (Help) -> **Settings** -> **Connectivity**.
   * Set **Client/Server Configuration** to **Both** or **Server**.
   * Ensure Port is set to **9000**.
3. Set your API Key in `.env` (automatically loaded):
   ```bash
   LLM_BASE_URL="https://openrouter.ai/api/v1"
   LLM_API_KEY="sk-or-v1-..."
   LLM_MODEL="meta-llama/llama-3.3-70b-instruct"
   # Or for OpenAI:
   # OPENAI_API_KEY="sk-..."
   ```
4. Run Ingestion:
   ```bash
   # Live Tally ingestion:
   python pipeline.py --file sample_data/sample_invoices.xlsx

   # Live Tally ingestion with Tally Educational Mode (snaps dates to 1st of month):
   python pipeline.py --file sample_data/sample_invoices.xlsx --edu-mode

   # Test with built-in Mock Tally Server (no live Tally required):
   python pipeline.py --file sample_data/sample_invoices.xlsx --mock

   # Preview AI extraction & double-entry balance validation only:
   python pipeline.py --file sample_data/sample_invoices.xlsx --dry-run

   # Test Baidu PP-OCRv4 directly on images / bank statements (100% offline):
   python pipeline.py --file sample_data/hdfc_bank_statement.png --use-baidu --dry-run
   
   # Or run direct standalone Baidu OCR inspection tool:
   python test_baidu_direct.py sample_data/hdfc_bank_statement.png
   ```

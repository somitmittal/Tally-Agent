# Tally AI Ingestion Bridge

Production-ready pipeline to extract accounting records from multi-format files (Excel, CSV, PDF, Images, TXT) and ingest them into TallyPrime/Tally.ERP 9 via Tally's XML Gateway.

## Quick Start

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
   ```

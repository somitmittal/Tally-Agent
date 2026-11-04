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
3. Set your API Key:
   ```bash
   export OPENAI_API_KEY="sk-..."
   ```
4. Run Ingestion:
   ```bash
   python pipeline.py --file sample_data/sample_invoices.xlsx
   ```

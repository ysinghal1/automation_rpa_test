# Amazon Seller Central – All Orders Report Download

Playwright (Sync API) automation to log in to Amazon Seller Central Report Central, request the **All Orders** report for the last 30 days, wait for generation, and download the CSV.

- **Python:** 3.10+
- **Browser:** Chromium (headless supported for AWS EC2 Linux)

## Setup

### 1. Install dependencies

```bash
pip install playwright
```

Or with a virtual environment:

```bash
python -m venv .venv
.venv\Scripts\activate   # Windows
# source .venv/bin/activate   # Linux/macOS
pip install playwright
```

### 2. Install browser (Chromium)

```bash
playwright install
```

On EC2 Linux, install system dependencies if needed:

```bash
playwright install-deps
```

## Run the script

**Headless (default, for EC2):**

```bash
python amazon_report_download.py
```

**With browser window (debugging):**

```bash
python amazon_report_download.py --no-headless
```

**Custom credentials:**

```bash
python amazon_report_download.py --email your@email.com --password YourPassword
```

**Other options:**

- `--no-screenshot` – do not save a screenshot on failure

## OTP

When the script reaches the OTP step, it prints:

```
Enter OTP in the browser then press ENTER in terminal
```

Enter the OTP in the browser, then press **Enter** in the terminal so the script can continue.

## Output

- Reports are saved under `./downloads/` (e.g. `allorders_10-02-2026_12-03-2026.csv`).
- On failure, a screenshot is saved as `./downloads/failure_screenshot.png`.
- The final line prints the full path of the downloaded file.

## Seller Flex – Warehouse reports

Script `sellerflex_warehouse_download.py` downloads **Customer order** reports for all configured warehouses (last 30 days each).

**Run (headless, all warehouses):**

```bash
python sellerflex_warehouse_download.py
```

**Run for specific warehouses:**

```bash
python sellerflex_warehouse_download.py --warehouses HNAP RWOE KWZS
```

**With browser visible:**

```bash
python sellerflex_warehouse_download.py --no-headless
```

Files are saved as `./downloads/sellerflex_orders_<WAREHOUSE>.csv` (e.g. `sellerflex_orders_HNAP.csv`). Requires an existing session (log in to Seller Flex in the same browser or run after auth).

---

## Requirements

- `playwright>=1.40.0` (see `requirements.txt`)

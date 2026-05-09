# ERP Order Automation

Python-based local automation project for ERP order collection, storage, export, and downstream delivery.

## Features

- Collect order data from ERP pages through browser automation or Tampermonkey scripts
- Store and query orders locally with FastAPI + SQLite
- Export orders to Excel with Pandas
- Push batched orders to an external API with signature support
- Prevent duplicate processing through local record tracking

## Tech Stack

- Python
- FastAPI
- SQLite / SQLAlchemy
- Pandas / OpenPyXL
- Requests
- Playwright
- Tampermonkey

## Project Structure

```text
main.py                    Basic FastAPI order service
run_system.py              Integrated local automation service
fetch_erp_orders.py        Playwright-based ERP scraping script
push_to_miniprogram.py     Batch push script for downstream API
mock_data.py               Local mock order generator
tampermonkey_script_5_9.js Browser-side helper script
index.html                 Frontend page
requirements.txt           Python dependencies
```

## Setup

1. Create and activate a virtual environment.
2. Install dependencies:

```bash
pip install -r requirements.txt
playwright install
```

3. Copy `.env.example` to `.env` and fill in your own values.

## Environment Variables

The project uses environment variables instead of hard-coded credentials.

```env
ORDER_API_TOKEN=
ORDER_DB_URL=sqlite:///./orders.db

MINIPROGRAM_API_URL=
MINIPROGRAM_SECRET_KEY=
PENDING_EXCEL_PATH=./待推送订单.xlsx
PUSHED_RECORDS_FILE=./pushed_orders.txt

ERP_URL=
ERP_USERNAME=
ERP_PASSWORD=
ERP_SHOP_NAME=

FRONTEND_URL=http://127.0.0.1:8000
ORDER_EXPORT_PATH=订单数据.xlsx
SCRAPE_INTERVAL=30
MOCK_API_URL=http://127.0.0.1:8000/api/order
```

## Run

Start the basic API service:

```bash
python main.py
```

Start the integrated automation service:

```bash
python run_system.py
```

Generate mock data:

```bash
python mock_data.py
```

Push orders from Excel:

```bash
python push_to_miniprogram.py
```

## Notes

- Do not commit real browser profiles, databases, Excel exports, or API secrets.
- This repository is intended as a sanitized project showcase version.
- If you want to publish the Tampermonkey workflow, document the browser setup separately.

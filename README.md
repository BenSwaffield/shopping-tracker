# shopping-tracker

A self-hosted Flask webapp for tracking shared shopping costs. Photograph an
Aldi receipt, upload it, and it is OCR'd into a receipt with line items
(stored in SQLite). Housemates can view and edit the results.

## Setup

```bash
pip install -r requirements.txt
python app.py            # http://0.0.0.0:5000
```

Or containerised (needs a `.env` file to exist — copy `.env.example`):

```bash
docker compose up --build
```

## Environment variables

Set these in `.env` (see `.env.example`):

- `AZURE_FORM_RECOGNIZER_ENDPOINT` / `AZURE_FORM_RECOGNIZER_KEY` — credentials
  for the default OCR provider (Azure AI Document Intelligence, used with the
  `prebuilt-receipt` model).
- `OCR_PROVIDER` — which OCR engine to use: `azure` (default), `tesseract` or
  `rapidocr`.

Card → purchaser mapping lives in `data/config.yaml`.

## OCR providers

- **azure** (default): Azure AI Document Intelligence. Requires the
  credentials above and a network call per upload (billed per page).
- **tesseract**: fully self-hosted. Needs the `tesseract-ocr` system package
  (the Docker image installs it automatically; on a bare host, install the
  package and `pip install -r requirements.txt` covers pytesseract/Pillow).
- **rapidocr**: fully self-hosted PP-OCR models. Extra install:
  `pip install rapidocr-onnxruntime`. Not enabled by default — the
  benchmark (see `scripts/benchmark_ocr.py`) showed a small accuracy gap
  versus Azure on real receipt photos.

### Rollback

`OCR_PROVIDER=azure` keeps everything on the original Azure path. If a
self-hosted provider ever misbehaves, set `OCR_PROVIDER=azure` and restart —
no other changes needed.

## Using on a phone

The UI is mobile-first and dependency-free (server-rendered Flask + htmx):

- The upload form opens the phone's rear camera directly (`capture="environment"`,
  `accept="image/*"`); on desktop it is a normal file picker. The submit button
  disables itself and shows "Reading receipt…" while the OCR round-trip runs.
- Below 640 px viewport width, data tables collapse into stacked cards (CSS only —
  the htmx edit-in-place row behaviour is unchanged). Between 640–1024 px wide
  tables scroll horizontally inside their container.
- All inputs use a 16 px font size (prevents iOS focus-zoom) and interactive
  elements are at least 44 px tall. Price and quantity fields use
  `type=number`/`inputmode` so numeric keypads appear on mobile.
- The app is "Add to Home Screen"-able: a web app manifest and icon are served
  from `/static/`, and dark mode follows the OS `prefers-color-scheme`.
- The receipt date field stays free text in the format parsed from receipts
  (`dd.mm.yy HH:MM`) — enter dates in that format when editing manually.

## Development

Run the tests (no Azure credentials or tesseract needed):

```bash
pip install -r requirements-dev.txt
pytest
```

`scripts/benchmark_ocr.py` benchmarks the OCR engines against the Azure
baseline and prints a markdown table; see `python scripts/benchmark_ocr.py --help`.

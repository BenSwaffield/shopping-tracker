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

Nav includes Home, Receipts and Balances.

<!-- balances feature (Task C) — keep this section delimited when editing other parts of the README -->
## Weekly balances and settle-up

The Balances page (`/balances`) shows, for each ISO week (Monday–Sunday, of the
receipt's shopping date), who owes who for that week's shared shopping.
Participants are the purchaser names configured in `data/config.yaml`; a
receipt's shared total is the sum of its `share_cost = 1` line items, the
purchaser fronted it, and every other participant owes an even split
(largest-remainder rounding in integer pence, so the parts always sum exactly).
Money is shown in GBP. Receipts with a missing/unknown purchaser appear in a
warning banner and undated receipts in an "Undated" bucket at the bottom — both
are excluded from the math until fixed, so money is never silently ignored.
Each week has a "Mark this week as settled" button: it flips `settled = 1` on
exactly that week's receipts (after a confirm). Settled receipts are greyed
out and excluded from outstanding balances, but the week's historical net stays
visible for reference; there is no partial settlement or per-item allocation.
<!-- end balances feature -->

## Development

Run the tests (no Azure credentials or tesseract needed):

```bash
pip install -r requirements-dev.txt
pytest
```

`scripts/benchmark_ocr.py` benchmarks the OCR engines against the Azure
baseline and prints a markdown table; see `python scripts/benchmark_ocr.py --help`.

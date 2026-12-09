# shopping-tracker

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

Nav includes Home, Receipts and Balances (`/balances` is served by a separate
feature).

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


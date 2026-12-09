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

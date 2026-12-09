"""Tests for the weekly who-owes-who balances page (Task C).

Covers: shared-total math ignoring personal items, largest-remainder splits
that sum back exactly, ISO-week (Mon-Sun) bucketing, exclusion of
unknown-purchaser / undated receipts (while still surfacing them), and the
settle endpoint touching only its own week's unsettled receipts.

Run with: pip install -r requirements.txt -r requirements-dev.txt && pytest
"""

import sqlite3

import pytest

import app as app_module
from data_templates import ReceiptItem


def seed_receipt(store_name, date, purchaser, items, settled=0):
    """Insert one receipt (plus items) directly into the test DB.

    items is a list of (quantity, price_per_item, share_cost) tuples.
    """
    conn = sqlite3.connect(app_module.DATABASE)
    cursor = conn.execute(
        "INSERT INTO receipts (store_name, date, purchaser_name, settled,"
        " uploaded_at) VALUES (?, ?, ?, ?, datetime('now'))",
        (store_name, date, purchaser, settled),
    )
    receipt_id = cursor.lastrowid
    for quantity, price_per_item, share_cost in items:
        conn.execute(
            "INSERT INTO receipt_items"
            " (receipt_id, share_cost, item_name, item_quantity, item_cost)"
            " VALUES (?, ?, ?, ?, ?)",
            (receipt_id, share_cost, "item", quantity, price_per_item),
        )
    conn.commit()
    conn.close()
    return receipt_id


def settled_by_id():
    """Map of receipt id -> settled flag from the test DB."""
    conn = sqlite3.connect(app_module.DATABASE)
    rows = {
        row[0]: row[1] for row in conn.execute("SELECT id, settled FROM receipts")
    }
    conn.close()
    return rows


# --- Pure arithmetic ---------------------------------------------------------


def test_shared_total_ignores_personal_items():
    items = [
        ReceiptItem(name="shared", quantity=2, price_per_item=1.25, share_cost=True),
        ReceiptItem(name="personal", quantity=1, price_per_item=3.0, share_cost=False),
    ]
    assert app_module.receipt_shared_total_pence(items) == 250


def test_shared_total_sums_line_totals_not_unit_prices():
    items = [
        ReceiptItem(name="a", quantity=3, price_per_item=0.33, share_cost=True),
    ]
    assert app_module.receipt_shared_total_pence(items) == 99


@pytest.mark.parametrize(
    "total, expected",
    [
        (602, {"Andy": 301, "Ben": 301}),
        # Odd penny: first participant in sorted-name order gets +1p.
        (603, {"Andy": 302, "Ben": 301}),
        (1, {"Andy": 1, "Ben": 0}),
    ],
)
def test_split_largest_remainder_sums_exactly(total, expected):
    shares = app_module.split_evenly(total, ["Ben", "Andy"])
    assert shares == expected
    assert sum(shares.values()) == total


def test_odd_penny_shared_total_in_summary(client):
    # £6.03 fronted by Ben: Andy owes £3.02 (first sorted name gets the
    # spare penny), and the parts still sum to exactly £6.03.
    seed_receipt("Aldi", "13.09.25 13:21", "Ben", [(1, 6.03, 1)])
    text = client.get("/balances?week=2025-W37").get_data(as_text=True)
    assert "Andy owes Ben" in text
    assert "£3.02" in text


# --- Week bucketing ----------------------------------------------------------


def test_week_bucketing_helper():
    moment = app_module.parse_receipt_date("13.09.25 13:21")
    assert moment.weekday() == 5  # Saturday
    assert app_module.iso_week_key(moment) == (2025, 37)


def test_week_buckets_respect_monday_to_sunday(client):
    # ISO week 2025-W37 spans Mon 8 Sep - Sun 14 Sep 2025.
    seed_receipt("Aldi", "13.09.25 13:21", "Ben", [(1, 6.02, 1)])  # Saturday
    seed_receipt("Aldi", "14.09.25 19:00", "Ben", [(1, 1.0, 1)])  # Sunday, in
    seed_receipt("Aldi", "15.09.25 08:00", "Ben", [(1, 2.0, 1)])  # Monday, out
    text = client.get("/balances?week=2025-W37").get_data(as_text=True)
    assert "13.09.25 13:21" in text
    assert "14.09.25 19:00" in text
    assert "15.09.25 08:00" not in text
    assert "£6.02" in text
    assert "£1.00" in text
    # Sunday's receipt is in this week's net, Monday's is not:
    # Ben fronted £7.02, so Andy owes £3.51.
    assert "Andy owes Ben" in text
    assert "£3.51" in text


def test_invalid_week_param_redirects_to_current_week(client):
    assert client.get("/balances?week=nonsense").status_code == 302
    assert client.get("/balances?week=2025-W53").status_code == 302  # no W53
    assert client.get("/balances?week=2025-W3").status_code == 302  # needs Wnn


# --- Exclusions (never silently ignore money) --------------------------------


def test_unknown_purchaser_and_undated_excluded_but_surfaced(client):
    seed_receipt("Aldi", "13.09.25 13:21", "Unknown", [(1, 9.99, 1)])
    seed_receipt("Aldi", "12.09.25 10:00", "", [(1, 2.5, 1)])  # empty purchaser
    seed_receipt("Aldi", "Unknown", "Ben", [(1, 4.0, 1)])
    seed_receipt("Aldi", "13.09.25 13:21", "Ben", [(1, 6.02, 1)])  # valid one
    text = client.get("/balances?week=2025-W37").get_data(as_text=True)
    # Only the valid receipt counts: Andy owes Ben half of £6.02.
    assert "Andy owes Ben" in text
    assert "£3.01" in text
    # The excluded receipts' money never appears anywhere.
    assert "£4.99" not in text  # half of £9.99
    assert "£1.25" not in text  # half of £2.50
    assert "£2.00" not in text  # half of £4.00
    # ...but they are surfaced, each with an edit link to the receipt page.
    assert "no recognised purchaser" in text
    assert "Undated receipts" in text
    assert text.count('href="/receipts/') >= 4  # rows + 3 excluded receipts


# --- Settle endpoint ---------------------------------------------------------


def test_settle_marks_only_that_weeks_unsettled_receipts(client):
    week_receipt = seed_receipt("Aldi", "08.09.25 12:00", "Ben", [(1, 2.0, 1)])
    already_settled = seed_receipt(
        "Aldi", "10.09.25 12:00", "Ben", [(1, 1.0, 1)], settled=1
    )
    other_week = seed_receipt("Aldi", "15.09.25 12:00", "Andy", [(1, 3.0, 1)])

    response = client.post("/balances/settle", data={"week": "2025-W37"})

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/balances?week=2025-W37")
    flags = settled_by_id()
    assert flags[week_receipt] == 1
    assert flags[already_settled] == 1
    assert flags[other_week] == 0


def test_settle_rejects_invalid_week(client):
    response = client.post("/balances/settle", data={"week": "nonsense"})
    assert response.status_code == 400


def test_settled_receipts_greyed_and_excluded_from_outstanding(client):
    seed_receipt("Aldi", "13.09.25 13:21", "Ben", [(1, 6.02, 1)], settled=1)
    text = client.get("/balances?week=2025-W37").get_data(as_text=True)
    # The receipt still shows in the table with the settled badge...
    assert "£6.02" in text
    assert "badge settled" in text
    assert 'tr class="settled"' in text
    # ...but nothing is outstanding for the week; the historical net is shown.
    assert "All settled" in text
    assert "Historical net including settled receipts" in text
    assert "Andy owes Ben" in text  # historical: £3.01
    # And the settle form is not offered when nothing is unsettled.
    assert "/balances/settle" not in text


# --- Page rendering ----------------------------------------------------------


def test_balances_page_structure(client):
    seed_receipt("Aldi", "13.09.25 13:21", "Ben", [(1, 6.02, 1)])
    response = client.get("/balances?week=2025-W37")
    text = response.get_data(as_text=True)
    # Week navigation with prev/next links and the human + ISO label.
    assert 'href="/balances?week=2025-W36"' in text
    assert 'href="/balances?week=2025-W38"' in text
    assert "Mon 8 Sep - Sun 14 Sep 2025 · 2025-W37" in text
    # Responsive table treatment: every cell carries a data-label.
    for label in ("Store", "Date", "Purchaser", "Shared total", "Split", "Status"):
        assert f'data-label="{label}"' in text
    # Rows link to the receipt page; settle form posts the week key.
    assert 'href="/receipts/1"' in text
    assert 'name="week" value="2025-W37"' in text


def test_empty_week_hint(client):
    text = client.get("/balances?week=2025-W37").get_data(as_text=True)
    assert "Nothing this week" in text
    assert "No receipts this week" in text


# --- Weeks overview table -----------------------------------------------------


def test_overview_data_covers_all_weeks_newest_first(client):
    seed_receipt("Aldi", "13.09.25 13:21", "Ben", [(1, 6.02, 1)])  # 2025-W37
    seed_receipt("Aldi", "10.09.25 12:00", "Ben", [(1, 1.0, 1)])   # 2025-W37 too
    seed_receipt("Aldi", "15.09.25 12:00", "Andy", [(1, 3.0, 1)])  # 2025-W38

    with app_module.app.app_context():
        rows = app_module.get_weeks_overview()

    assert [row["week_key"] for row in rows] == ["2025-W38", "2025-W37"]
    w38, w37 = rows
    assert w38["receipt_count"] == 1
    assert w37["receipt_count"] == 2
    # W37: Ben fronted £7.02 across two receipts -> Andy owes £3.51.
    assert w37["outstanding_summary"] == [{"text": "Andy owes Ben", "pence": 351}]
    assert w37["outstanding_pence"] == 351
    # W38: Andy fronted £3.00 -> Ben owes £1.50.
    assert w38["outstanding_summary"] == [{"text": "Ben owes Andy", "pence": 150}]
    assert w38["outstanding_pence"] == 150


def test_overview_renders_and_highlights_selected_week(client):
    seed_receipt("Aldi", "13.09.25 13:21", "Ben", [(1, 6.02, 1)])
    text = client.get("/balances?week=2025-W37").get_data(as_text=True)
    assert "All weeks" in text
    # The selected week's row links back to itself and is highlighted.
    assert 'href="/balances?week=2025-W37"' in text
    assert 'tr class="unsettled current"' in text
    assert "Andy owes Ben" in text
    assert "£3.01" in text


def test_overview_settled_week_and_unknown_purchases(client):
    seed_receipt("Aldi", "13.09.25 13:21", "Ben", [(1, 6.02, 1)], settled=1)
    seed_receipt("Aldi", "13.09.25 13:21", "Unknown", [(1, 9.99, 1)])
    text = client.get("/balances").get_data(as_text=True)
    # The week counts both receipts but flags the unrecognised one...
    assert "(1 unrecognised)" in text
    # ...is marked fully settled rather than showing a stale net...
    assert "All settled" in text
    # ...and never shows excluded money.
    assert "£3.01" not in text  # settled week's historical net
    assert "£4.99" not in text  # half of the unknown-purchaser receipt


def test_overview_excludes_undated_receipts(client):
    seed_receipt("Aldi", "Unknown", "Ben", [(1, 4.0, 1)])
    text = client.get("/balances").get_data(as_text=True)
    # No week rows exist, so the whole overview section is hidden; the
    # receipt is surfaced in the undated bucket instead.
    assert "All weeks" not in text
    assert "weeks-table" not in text
    assert "Undated receipts" in text

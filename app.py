import re
import sqlite3
from datetime import datetime, timedelta

import yaml
from flask import Flask, g, redirect, render_template, render_template_string, request

from data_templates import *
from ocr import OcrError, get_provider, log_ocr_text

DATABASE = 'data/database.db'
CONFIG_PATH = 'data/config.yaml'
LOG_PATH = 'data/log.txt'


app = Flask(__name__)

# Database connection management

def get_db():
    db = getattr(g, '_database', None)
    if db is None:
        db = g._database = sqlite3.connect(DATABASE)
    db.row_factory = sqlite3.Row
    return db

def query_db(query, args=(), one=False):
    cur = get_db().execute(query, args)
    rv = cur.fetchall()
    cur.close()
    return (rv[0] if rv else None) if one else rv

@app.teardown_appcontext
def close_connection(exception):
    db = getattr(g, '_database', None)
    if db is not None:
        db.close()

def init_db():
    """Initialize the database and create tables if they don't exist."""
    with app.app_context():
        db = get_db()
        with db:
            # Create receipts table
            db.execute('''
                CREATE TABLE IF NOT EXISTS receipts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    store_name TEXT,
                    date TEXT,
                    purchaser_name TEXT,
                    settled BOOLEAN DEFAULT 0,
                    uploaded_at DATETIME NOT NULL
                );
            ''')
            # Create receipt_items table
            db.execute('''
                CREATE TABLE IF NOT EXISTS receipt_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    receipt_id INTEGER NOT NULL,
                    share_cost BOOLEAN DEFAULT 1,
                    item_name TEXT,
                    item_quantity INTEGER,
                    item_cost FLOAT,
                    FOREIGN KEY (receipt_id) REFERENCES receipts (id)
                );
            ''')

# Endpoints

@app.route("/", methods=["GET", "POST"])
def home():
    if request.method == "POST":
        if "file" not in request.files:
            return "No file part", 400
        file = request.files["file"]
        if file.filename == "":
            return "No selected file", 400
        if file:
            image_data = file.read()
            try:
                provider = get_provider()
                lines = provider.extract_lines(image_data)
            except OcrError as e:
                print(f"Receipt processing failed: {e}")
                return render_ocr_error_page(
                    "Could not read this receipt — try a sharper, well-lit photo. "
                    f"({e})"
                )
            # save to log
            log_ocr_text(provider.name, lines, LOG_PATH)
            try:
                receipt_data = parse_receipt_data(lines)
            except (NotImplementedError, IndexError) as e:
                print(f"Receipt processing failed: {e}")
                if isinstance(e, NotImplementedError):
                    message = "Only Aldi receipts are supported at the moment."
                else:
                    message = "Could not read this receipt — try a sharper, well-lit photo."
                return render_ocr_error_page(message)
            print("Parsed receipt data:", receipt_data)
            receipt_id = add_receipt_to_db(receipt_data)
            return redirect(f"/receipts/{receipt_id}")

    return render_template("index.html")


OCR_ERROR_PAGE = """
<!doctype html>
<html>
  <head><title>Upload failed</title></head>
  <body>
    <h1>Could not process that receipt</h1>
    <p>{{ message }}</p>
    <p><a href="/">Try again</a></p>
  </body>
</html>
"""


def render_ocr_error_page(message):
    """Render a friendly upload-failure page instead of a 500.

    Kept as an inline template so package A does not touch templates/.
    """
    return render_template_string(OCR_ERROR_PAGE, message=message)

@app.route("/receipts", methods=["GET"])
def receipts_list():
    receipts = get_all_receipts()
    return render_template("receipts_list.html", receipts=receipts)

@app.route("/receipts/<id>", methods=["GET"])
def receipt_page(id):
    receipt_data = get_receipt_data(id)
    if receipt_data is None:
        return "Receipt not found", 404
    return render_template("receipt_view.html", receipt=receipt_data, items=receipt_data.items)

@app.route("/receipts-item/<receipt_id>/new", methods=["GET"])
def new_receipt_item(receipt_id):
    item = ReceiptItem(name="", quantity=1, price_per_item=0.0)
    item.id = add_receipt_item_to_db(receipt_id, item)
    return render_template("item.html", item=item)

@app.route("/receipt-item/<id>/edit", methods=["GET"])
def edit_receipt_item(id):
    item = get_receipt_item(id)
    if item is None:
        return "Receipt item not found", 404
    else:
        return render_template("edit_item.html", item=item)

@app.route("/receipt-item/<id>", methods=["GET", "PUT", "DELETE"])
def view_receipt_item(id):
    if request.method == "PUT":
        name = request.form.get("name")
        quantity = int(request.form.get("quantity"))
        price_per_item = float(request.form.get("price_per_item"))
        if request.form.get("share_cost"):
            share_cost = True
        else:
            share_cost = False
        item = ReceiptItem(
            id=int(id),
            name=name,
            quantity=quantity,
            price_per_item=price_per_item,
            share_cost=share_cost
        )
        update_receipt_item(item)
        return render_template("item.html", item=item)
    elif request.method == "DELETE":
        db = get_db()
        with db:
            db.execute('''
                DELETE FROM receipt_items WHERE id = ?
            ''', (id,))
        return ""
    print(id)
    if id == "new":
        return render_template("item.html", item=ReceiptItem(name="", quantity=1, price_per_item=0.0))
    item = get_receipt_item(id)
    if item is None:
        return "Receipt item not found", 404
    else:
        return render_template("item.html", item=item)

@app.route("/receipt-data/<id>/edit", methods=["GET"])
def edit_receipt_data(id):
    receipt = get_receipt_data(id)
    if receipt is None:
        return "Receipt not found", 404
    else:
        return render_template("edit_receipt_details.html", receipt=receipt)
    
@app.route("/receipt-data/<id>", methods=["GET", "PUT", "DELETE"])
def view_receipt_data(id):
    if id == "new":
        receipt_id = add_receipt_to_db(ReceiptData(store_name="", date="", items=[]))
        return render_template("receipt.html", receipt=ReceiptData(id=receipt_id, store_name="", date="", items=[]))
    if request.method == "PUT":
        store_name = request.form.get("store_name")
        date = request.form.get("date")
        purchaser = request.form.get("purchaser")
        receipt = get_receipt_data(id)
        receipt.store_name = store_name
        receipt.date = date
        receipt.purchaser = purchaser
        db = get_db()
        with db:
            db.execute('''
                UPDATE receipts
                SET store_name = ?, date = ?, purchaser_name = ?
                WHERE id = ?
            ''', (receipt.store_name, receipt.date, receipt.purchaser, receipt.id))
        return render_template("receipt.html", receipt=receipt)
    elif request.method == "DELETE":
        db = get_db()
        with db:
            db.execute('''
                DELETE FROM receipt_items WHERE receipt_id = ?
            ''', (id,))
            db.execute('''
                DELETE FROM receipts WHERE id = ?
            ''', (id,))
        return ""
    receipt = get_receipt_data(id)
    if receipt is None:
        return "Receipt not found", 404
    else:
        return render_template("receipt.html", receipt=receipt)
    
@app.route("/receipt-details/<id>/edit", methods=["GET"])
def edit_receipt_details(id):
    receipt = get_receipt_data(id)
    if receipt is None:
        return "Receipt not found", 404
    else:
        return render_template("edit_receipt_details.html", receipt=receipt)

@app.route("/receipt-details/<id>", methods=["GET", "PUT"])
def receipt_details(id):
    if request.method == "PUT":
        store_name = request.form.get("store_name")
        date = request.form.get("date")
        purchaser = request.form.get("purchaser")
        receipt = get_receipt_data(id)
        receipt.store_name = store_name
        receipt.date = date
        receipt.purchaser = purchaser
        db = get_db()
        with db:
            db.execute('''
                UPDATE receipts
                SET store_name = ?, date = ?, purchaser_name = ?
                WHERE id = ?
            ''', (receipt.store_name, receipt.date, receipt.purchaser, receipt.id))
        return render_template("receipt_details.html", receipt=receipt)
    receipt = get_receipt_data(id)
    if receipt is None:
        return "Receipt not found", 404
    else:
        return render_template("receipt_details.html", receipt=receipt)

def parse_receipt_data(lines: list[str]):
    text = "\n".join(lines)
    if "aldi" in text.lower():
        return parse_aldi_receipt_data(lines)
    else:
        raise NotImplementedError(
            "Receipt parser for this store is not implemented."
        )


def parse_aldi_receipt_data(lines: list[str]):
    content = lines
    receipt_items = []
    i = 0
    # Find start of items
    while content[i] != "GBP":
        print(f"Skipping line: {content[i]}")
        i += 1
    i += 1  # Move past "GBP"

    while i < len(content):
        try:
            print(f"Processing line: {content[i]}")
            if content[i] == "Subtotal" or content[i] == "Total":
                break
            if re.search(r"\d+x", content[i].replace(" ", "")):
                print("Multiple quantity format detected.")
                receipt_items.append(
                    ReceiptItem(
                        name=content[i + 2],
                        quantity=int(content[i].replace("x", "").strip()),
                        price_per_item=float(content[i + 1].replace(",", ".")),
                    )
                )
                i += 4
            else:
                receipt_items.append(
                    ReceiptItem(
                        name=content[i],
                        quantity=1,
                        price_per_item=float(content[i + 1].strip().split(" ")[0].replace(",", ".")),
                    )
                )
                i += 2
            print(f"Added item: {receipt_items[-1]}")
        except Exception as e:
            print(f"Error processing line '{content[i]}': {e}")
            break

    # Attempt to find purchaser by card last 4 digits
    purchaser = "Unknown"
    for line in content:
        if "********" in line:
            strp_line = line.replace(" ", "")
            i = strp_line.rfind("*")
            if i == -1:
                continue
            card_last4 = strp_line[i + 1 : i + 5]
            purchaser = match_purchaser_by_card_last4(card_last4)
            print(f"Matched purchaser: {purchaser} for card ending in {card_last4}")
            break
    
    # Find date
    date_pattern = re.compile(r"\d\d[.]\d\d[.]\d\d\s*\d\d[:]\d\d")
    date_found = False
    for line in content:
        match = date_pattern.search(line)
        if match:
            date_str = match.group(0)
            date_found = True
            break
    receipt_data = ReceiptData(
        store_name="Aldi",
        date=date_str if date_found else "Unknown",
        items=receipt_items,
        purchaser=purchaser
    )
    return receipt_data

def match_purchaser_by_card_last4(card_last4):
    with open(CONFIG_PATH, "r") as f:
        config = yaml.safe_load(f)
    for purchaser in config.get("purchasers", []):
        if purchaser.get("card_last4") == card_last4:
            return purchaser.get("name")
    return "Unknown"

def add_receipt_to_db(receipt_data):
    db = get_db()
    with db:
        cursor = db.execute('''
            INSERT INTO receipts (store_name, date, purchaser_name, uploaded_at)
            VALUES (?, ?, ?, datetime('now'))
        ''', (receipt_data.store_name, receipt_data.date, receipt_data.purchaser))
        receipt_id = cursor.lastrowid

        for item in receipt_data.items:
            db.execute('''
                INSERT INTO receipt_items (receipt_id, item_name, item_quantity, item_cost, share_cost)
                VALUES (?, ?, ?, ?, ?)
            ''', (receipt_id, item.name, item.quantity, item.price_per_item, item.share_cost))
    return receipt_id

def add_receipt_item_to_db(receipt_id, item: ReceiptItem):
    db = get_db()
    with db:
        cursor = db.execute('''
            INSERT INTO receipt_items (receipt_id, item_name, item_quantity, item_cost, share_cost)
            VALUES (?, ?, ?, ?, ?)
        ''', (receipt_id, item.name, item.quantity, item.price_per_item, item.share_cost))
        item_id = cursor.lastrowid
    return item_id

def get_receipt_item(item_id) -> ReceiptItem:
    item = query_db('''
        SELECT * FROM receipt_items WHERE id = ?
    ''', (item_id,))
    return ReceiptItem(
        id=item[0]['id'],
        name=item[0]['item_name'],
        quantity=item[0]['item_quantity'],
        price_per_item=item[0]['item_cost'],
        share_cost=item[0]['share_cost']
    ) if item else None

def update_receipt_item(item: ReceiptItem):
    db = get_db()
    with db:
        db.execute('''
            UPDATE receipt_items
            SET item_name = ?, item_quantity = ?, item_cost = ?, share_cost = ?
            WHERE id = ?
        ''', (item.name, item.quantity, item.price_per_item, item.share_cost, item.id))

def get_receipt_items(receipt_id) -> list:
    items = query_db('''
        SELECT * FROM receipt_items WHERE receipt_id = ?
    ''', (receipt_id,))
    return [
        ReceiptItem(
            id=item['id'],
            name=item['item_name'],
            quantity=item['item_quantity'],
            price_per_item=item['item_cost'],
            share_cost=item['share_cost']
        ) for item in items
    ]

def get_receipt_data(receipt_id) -> ReceiptData:
    receipt = query_db('''
        SELECT * FROM receipts WHERE id = ?
    ''', (receipt_id,), one=True)
    if receipt is None:
        return None
    items = get_receipt_items(receipt_id)
    return ReceiptData(
        id=receipt['id'],
        store_name=receipt['store_name'],
        date=receipt['date'],
        purchaser=receipt['purchaser_name'],
        items=items,
        uploaded_at=receipt['uploaded_at']
    )

def get_all_receipts() -> list:
    receipts = query_db('''
        SELECT * FROM receipts ORDER BY uploaded_at DESC
    ''')
    return [
        ReceiptData(
            id=receipt['id'],
            store_name=receipt['store_name'],
            date=receipt['date'],
            items=[],
            uploaded_at=receipt['uploaded_at'],
            purchaser=receipt['purchaser_name']
        ) for receipt in receipts
    ]

# --- Weekly balances (who owes who) -----------------------------------------

# Free-text shopping date format parsed off receipts. %y maps two-digit years
# 00-68 -> 2000-2068 and 69-99 -> 1969-1999; unambiguous for this app's
# lifetime, so we don't over-engineer it.
DATE_FORMAT = "%d.%m.%y %H:%M"

MONTH_ABBREVIATIONS = (
    "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
)


@app.template_filter("gbp")
def gbp(pence):
    """Format an integer amount of pence as pounds, e.g. 602 -> '£6.02'."""
    sign = "-" if pence < 0 else ""
    return f"{sign}£{abs(pence) // 100}.{abs(pence) % 100:02d}"


def get_participants():
    """Unique purchaser names from the config, sorted alphabetically.

    Names can repeat (one participant may own several cards) — dedupe by name.
    """
    with open(CONFIG_PATH, "r") as f:
        config = yaml.safe_load(f)
    return sorted({
        purchaser.get("name")
        for purchaser in config.get("purchasers", [])
        if purchaser.get("name")
    })


def parse_receipt_date(date_text):
    """Parse a receipt's free-text shopping date, or None when unusable.

    'Unknown', empty and unparseable dates all return None; such receipts are
    excluded from the week math and surfaced in an 'Undated' bucket.
    """
    if not date_text:
        return None
    try:
        return datetime.strptime(date_text.strip(), DATE_FORMAT)
    except ValueError:
        return None


def receipt_shared_total_pence(items):
    """A receipt's shared total, in integer pence.

    Only rows with share_cost = 1 count — share_cost = 0 items are the
    purchaser's personal items and never appear in balances. item_cost is a
    float (price per unit), so each line is converted to pence and rounded
    once per line total before summing: the receipt total is exact in pence.
    """
    total = 0
    for item in items:
        if item.share_cost:
            total += round(item.price_per_item * item.quantity * 100)
    return total


def split_evenly(total_pence, participants):
    """Split total_pence evenly across participants, in pence.

    Convention (largest-remainder method): the base share is total // N, and
    the first (total % N) participants in sorted-name order get +1p, so the
    parts always sum exactly to the total. Returns {name: share in pence}.
    """
    count = len(participants)
    base = total_pence // count
    remainder = total_pence % count
    return {
        name: base + (1 if index < remainder else 0)
        for index, name in enumerate(sorted(participants))
    }


def iso_week_key(moment):
    """The (ISO year, ISO week) a datetime falls into. Weeks run Mon-Sun."""
    iso = moment.isocalendar()
    return iso.year, iso.week


def format_week_key(year, week):
    """ISO week label, e.g. '2026-W50'."""
    return f"{year}-W{week:02d}"


def parse_week_key(text):
    """Strictly validate a 'YYYY-Wnn' ISO week label -> (year, week) or None."""
    match = re.fullmatch(r"(\d{4})-W(\d{2})", text or "")
    if not match:
        return None
    year, week = int(match.group(1)), int(match.group(2))
    try:
        # Rejects impossible weeks (e.g. 2025-W53) outright.
        datetime.fromisocalendar(year, week, 1)
    except ValueError:
        return None
    return year, week


def format_week_range(year, week):
    """Human week range plus ISO label,
    e.g. 'Mon 7 Dec - Sun 13 Dec 2026 · 2026-W50'."""
    start = datetime.fromisocalendar(year, week, 1)
    end = datetime.fromisocalendar(year, week, 7)
    start_label = f"Mon {start.day} {MONTH_ABBREVIATIONS[start.month - 1]}"
    if start.year != end.year:
        start_label += f" {start.year}"
    end_label = f"Sun {end.day} {MONTH_ABBREVIATIONS[end.month - 1]} {end.year}"
    return f"{start_label} - {end_label} · {format_week_key(year, week)}"


def apply_receipt_to_net(net, entry):
    """Fold one receipt into a per-person net of pence owed.

    The receipt's purchaser fronted the whole shared total, so every other
    participant owes them their even split. Positive net = is owed money,
    negative = owes money; nets always sum to zero across participants.
    """
    for name, share in entry["shares"].items():
        if name == entry["purchaser"]:
            net[name] += entry["shared_total"] - share
        else:
            net[name] -= share


def summarise_net(net):
    """Turn per-person nets into plain-language summary entries.

    With a single debtor and a single creditor (the normal two-person
    household) this is one 'X owes Y £n' line; otherwise it falls back to
    per-person lines ('X is owed £n' / 'X owes £n'). Each entry is
    {'text': ..., 'pence': positive int}.
    """
    debtors = sorted(name for name, pence in net.items() if pence < 0)
    creditors = sorted(name for name, pence in net.items() if pence > 0)
    if len(debtors) == 1 and len(creditors) == 1:
        debtor, creditor = debtors[0], creditors[0]
        owed = min(-net[debtor], net[creditor])
        return [{"text": f"{debtor} owes {creditor}", "pence": owed}]
    entries = []
    for name in sorted(net):
        if net[name] > 0:
            entries.append({"text": f"{name} is owed", "pence": net[name]})
        elif net[name] < 0:
            entries.append({"text": f"{name} owes", "pence": -net[name]})
    return entries


def get_week_balances(year, week):
    """Everything templates/balances.html needs for one ISO week.

    Receipt dates are free text, so bucketing happens in Python over a full
    scan of the receipts table (SQLite can't parse 'dd.mm.yy HH:MM' reliably
    and the table is small). Undated receipts and receipts with a
    missing/'Unknown'/non-config purchaser are excluded from all math and
    surfaced separately: balances must never silently ignore money.
    """
    participants = get_participants()
    week_start = datetime.fromisocalendar(year, week, 1)
    week_receipts = []
    undated_receipts = []
    unknown_purchaser_receipts = []
    outstanding_net = {name: 0 for name in participants}
    settled_net = {name: 0 for name in participants}
    overall_net = {name: 0 for name in participants}

    for row in query_db("SELECT * FROM receipts"):
        moment = parse_receipt_date(row["date"])
        if moment is None:
            undated_receipts.append(dict(row))
            continue
        purchaser = row["purchaser_name"]
        # None/''/'Unknown'/non-config names all fail this membership test.
        if purchaser not in participants:
            unknown_purchaser_receipts.append(dict(row))
            continue
        shared_total = receipt_shared_total_pence(get_receipt_items(row["id"]))
        entry = {
            "id": row["id"],
            "store_name": row["store_name"],
            "date": row["date"],
            "purchaser": purchaser,
            "settled": bool(row["settled"]),
            "shared_total": shared_total,
            "shares": split_evenly(shared_total, participants),
        }
        if not entry["settled"]:
            # Outstanding total across every unsettled week (any purchaser).
            apply_receipt_to_net(overall_net, entry)
        if iso_week_key(moment) == (year, week):
            week_receipts.append(entry)
            net = settled_net if entry["settled"] else outstanding_net
            apply_receipt_to_net(net, entry)

    week_receipts.sort(key=lambda entry: entry["date"])
    return {
        "week_key": format_week_key(year, week),
        "week_label": format_week_range(year, week),
        "prev_week": format_week_key(*iso_week_key(week_start - timedelta(days=7))),
        "next_week": format_week_key(*iso_week_key(week_start + timedelta(days=7))),
        "week_receipts": week_receipts,
        "outstanding_summary": summarise_net(outstanding_net),
        "settled_summary": summarise_net(settled_net),
        "overall_summary": summarise_net(overall_net),
        "has_settled_receipts": any(entry["settled"] for entry in week_receipts),
        "unsettled_count": sum(1 for entry in week_receipts if not entry["settled"]),
        "undated_receipts": undated_receipts,
        "unknown_purchaser_receipts": unknown_purchaser_receipts,
    }


def get_weeks_overview():
    """One summary row per ISO week that has receipts, newest first.

    Gives the /balances page an at-a-glance table across all weeks: receipt
    count, the week's outstanding who-owes-who (unsettled, participant-valid
    receipts only, same math as the single-week view), and the total money
    still owed for that week. Receipts with an unrecognised purchaser still
    count towards the week's receipt total (flagged) but never its net.
    """
    participants = get_participants()
    items_by_receipt = {}
    for item in query_db("SELECT * FROM receipt_items"):
        items_by_receipt.setdefault(item["receipt_id"], []).append(
            ReceiptItem(
                id=item["id"],
                name=item["item_name"],
                quantity=item["item_quantity"],
                price_per_item=item["item_cost"],
                share_cost=item["share_cost"],
            )
        )

    weeks = {}
    for row in query_db("SELECT * FROM receipts"):
        moment = parse_receipt_date(row["date"])
        if moment is None:
            continue  # undated receipts are surfaced separately on the page
        key = iso_week_key(moment)
        bucket = weeks.setdefault(key, {
            "receipt_count": 0,
            "unsettled_count": 0,
            "settled_count": 0,
            "unknown_count": 0,
            "outstanding_net": {name: 0 for name in participants},
        })
        bucket["receipt_count"] += 1
        purchaser = row["purchaser_name"]
        if purchaser not in participants:
            bucket["unknown_count"] += 1
            continue
        shared_total = receipt_shared_total_pence(
            items_by_receipt.get(row["id"], [])
        )
        entry = {
            "purchaser": purchaser,
            "shared_total": shared_total,
            "shares": split_evenly(shared_total, participants),
        }
        if row["settled"]:
            bucket["settled_count"] += 1
        else:
            bucket["unsettled_count"] += 1
            apply_receipt_to_net(bucket["outstanding_net"], entry)

    overview = []
    for key in sorted(weeks, reverse=True):
        bucket = weeks[key]
        year, week = key
        net = bucket["outstanding_net"]
        # Total money still owed for this week = the sum of the positive
        # (creditor) nets; equal to the debtors' total by construction.
        outstanding = sum(pence for pence in net.values() if pence > 0)
        overview.append({
            "week_key": format_week_key(year, week),
            "week_label": format_week_range(year, week),
            "receipt_count": bucket["receipt_count"],
            "unsettled_count": bucket["unsettled_count"],
            "settled_count": bucket["settled_count"],
            "unknown_count": bucket["unknown_count"],
            "outstanding_summary": summarise_net(net),
            "outstanding_pence": outstanding,
        })
    return overview


@app.route("/balances", methods=["GET"])
def balances():
    """Weekly who-owes-who view; ?week=YYYY-Wnn for a specific ISO week."""
    parsed_week = parse_week_key(request.args.get("week"))
    if parsed_week is None:
        if request.args.get("week"):
            # Strict validation: an unparseable/impossible week label
            # redirects to the current week instead of rendering nonsense.
            return redirect("/balances")
        iso = datetime.now().isocalendar()
        parsed_week = iso.year, iso.week
    year, week = parsed_week
    data = get_week_balances(year, week)
    data["weeks_overview"] = get_weeks_overview()
    return render_template("balances.html", **data)


@app.route("/balances/settle", methods=["POST"])
def settle_week():
    """Mark every receipt of one ISO week as settled.

    The receipt ids are recomputed server-side from the week label — never
    trust the client's list — and only unsettled receipts are updated.
    """
    parsed_week = parse_week_key(request.form.get("week", ""))
    if parsed_week is None:
        return "Invalid week", 400
    year, week = parsed_week
    receipt_ids = []
    for row in query_db("SELECT id, date FROM receipts"):
        moment = parse_receipt_date(row["date"])
        if moment is not None and iso_week_key(moment) == (year, week):
            receipt_ids.append(row["id"])
    if receipt_ids:
        placeholders = ", ".join("?" for _ in receipt_ids)
        db = get_db()
        with db:
            db.execute(
                f"UPDATE receipts SET settled = 1 "
                f"WHERE id IN ({placeholders}) AND settled = 0",
                receipt_ids,
            )
    return redirect(f"/balances?week={format_week_key(year, week)}")

if __name__ == "__main__":
    init_db()
    app.run(host='0.0.0.0', port=5000, debug=False)

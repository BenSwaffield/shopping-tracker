"""Golden-file tests for the receipt parser.

The fixture is recorded Aldi OCR text (extracted from data/log.txt) that the
live database.db row 1 was parsed from — the receipt
`628821 MILK SEMI 4 PINT ...` from 13.09.25 13:21, card 4350 (Ben).
One line was corrected to match the uploaded parse: the log run recorded
"1 09 B" where the uploaded run recorded "1.09 B" for CRINKLE CRISPS (Azure's
line text varies slightly between runs).

These tests run with no Azure credentials and no tesseract installed.
"""

import pytest

import app as app_module


def test_aldi_golden_file_parses_known_good_receipt(golden_lines):
    receipt = app_module.parse_receipt_data(golden_lines)

    assert receipt.store_name == "Aldi"
    assert receipt.date == "13.09.25 13:21"
    assert receipt.purchaser == "Ben"
    assert [(item.name, item.quantity, item.price_per_item) for item in receipt.items] == [
        ("628821 MILK SEMI 4 PINT", 1, 1.65),
        ("404749 AVOCADO SMASHED", 1, 1.35),
        ("387855 CRINKLE CRISPS", 1, 1.09),
        ("382689 CREAM CRACKERS", 1, 0.49),
        ("387849 ROLLS FINGER 6PK", 1, 0.75),
        ("386472 CROISSANT CHOC/HZL", 1, 0.69),
    ]


def test_multi_quantity_line_grammar_is_unchanged(golden_lines):
    """Documents the current 'N x' line grammar (name is taken from line i+2).

    The grammar looks odd (it pairs the price line with the following item's
    name) but it is the deployed behaviour; changing it is out of scope
    (AGENT_PLAN.md A.7).
    """
    lines = [
        "ALDI STORES",
        "GBP",
        "2 x",
        "0.37",
        "618715 XL GARLIC EACH",
        "0.74 A",
        "Total",
    ]
    receipt = app_module.parse_receipt_data(lines)
    assert [(item.name, item.quantity, item.price_per_item) for item in receipt.items] == [
        ("618715 XL GARLIC EACH", 2, 0.37),
    ]


def test_non_aldi_store_raises_not_implemented():
    with pytest.raises(NotImplementedError):
        app_module.parse_receipt_data(["TESCO", "GBP", "123 MILK", "0.99"])


def test_missing_gbp_marker_raises_index_error():
    with pytest.raises(IndexError):
        app_module.parse_receipt_data(["ALDI STORES", "132, 136, 140 High Street"])


def test_missing_date_becomes_unknown():
    lines = [
        "ALDI STORES",
        "GBP",
        "628821 MILK SEMI 4 PINT",
        "1.65 A",
        "Total",
        "Card Number : ************ 4350",
    ]
    receipt = app_module.parse_receipt_data(lines)
    assert receipt.date == "Unknown"
    assert receipt.purchaser == "Ben"


def test_unknown_card_maps_to_unknown_purchaser():
    lines = [
        "ALDI STORES",
        "GBP",
        "628821 MILK SEMI 4 PINT",
        "1.65 A",
        "Total",
        "Card Number : ************ 9999",
    ]
    receipt = app_module.parse_receipt_data(lines)
    assert receipt.purchaser == "Unknown"


def test_andy_card_last4(app_paths):
    lines = [
        "ALDI STORES",
        "GBP",
        "628821 MILK SEMI 4 PINT",
        "1.65 A",
        "Total",
        "Card Number : ************ 8197",
    ]
    receipt = app_module.parse_receipt_data(lines)
    assert receipt.purchaser == "Andy"

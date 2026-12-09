"""Tests for the upload flow: provider wiring, friendly failures, OCR log."""

import io

import app as app_module
from ocr import OcrError


def upload():
    return {
        "file": (io.BytesIO(b"fake image bytes"), "receipt.jpg"),
        "content_type": "multipart/form-data",
    }


class FakeProvider:
    def __init__(self, lines):
        self.name = "fakeprovider"
        self.lines = lines

    def extract_lines(self, image_bytes):
        return self.lines


class RaisingProvider:
    name = "fakeprovider"

    def extract_lines(self, image_bytes):
        raise OcrError("simulated OCR failure")


def test_upload_success_end_to_end(client, golden_lines, app_paths, monkeypatch):
    monkeypatch.setattr(app_module, "get_provider", lambda: FakeProvider(golden_lines))
    response = client.post("/", data=upload())
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/receipts/1")

    receipt = None
    with app_module.app.app_context():
        receipt = app_module.get_receipt_data(1)
    assert receipt.store_name == "Aldi"
    assert receipt.date == "13.09.25 13:21"
    assert receipt.purchaser == "Ben"
    assert len(receipt.items) == 6


def test_upload_writes_provider_tagged_log(client, golden_lines, app_paths, monkeypatch):
    monkeypatch.setattr(app_module, "get_provider", lambda: FakeProvider(golden_lines))
    client.post("/", data=upload())

    log_text = (app_paths / "log.txt").read_text(encoding="utf-8")
    assert log_text.startswith("=== fakeprovider ")
    assert "628821 MILK SEMI 4 PINT" in log_text


def test_upload_ocr_failure_is_friendly(client, monkeypatch):
    monkeypatch.setattr(app_module, "get_provider", lambda: RaisingProvider())
    response = client.post("/", data=upload())
    assert response.status_code == 200
    assert b"Could not read this receipt" in response.data
    assert b"simulated OCR failure" in response.data


def test_upload_non_aldi_receipt_is_friendly(client, monkeypatch):
    # Note: the fixture footer contains "Thanks for shopping at Aldi", so a
    # synthetic non-Aldi receipt is used here instead of editing one line.
    lines = ["TESCO STORES", "GBP", "123 MILK", "0.99"]
    monkeypatch.setattr(app_module, "get_provider", lambda: FakeProvider(lines))
    response = client.post("/", data=upload())
    assert response.status_code == 200
    assert b"Only Aldi receipts are supported" in response.data


def test_upload_missing_gbp_marker_is_friendly(client, monkeypatch):
    lines = ["ALDI STORES", "132, 136, 140 High Street", "Glasgow"]
    monkeypatch.setattr(app_module, "get_provider", lambda: FakeProvider(lines))
    response = client.post("/", data=upload())
    assert response.status_code == 200
    assert b"Could not read this receipt" in response.data


def test_upload_without_file(client):
    response = client.post("/", data={})
    assert response.status_code == 400

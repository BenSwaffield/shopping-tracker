"""Tests for the OCR provider abstraction (ocr.py)."""

import io

import pytest

import ocr


class TestGetProvider:
    def test_defaults_to_azure(self, monkeypatch):
        monkeypatch.delenv("OCR_PROVIDER", raising=False)
        assert isinstance(ocr.get_provider(), ocr.AzureProvider)

    def test_tesseract_selected(self, monkeypatch):
        monkeypatch.setenv("OCR_PROVIDER", "tesseract")
        provider = ocr.get_provider()
        assert isinstance(provider, ocr.TesseractProvider)

    def test_tesseract_psm_env(self, monkeypatch):
        monkeypatch.setenv("OCR_PROVIDER", "tesseract")
        monkeypatch.setenv("TESSERACT_PSM", "4")
        assert ocr.get_provider().psm == 4

    def test_unknown_provider_raises(self, monkeypatch):
        monkeypatch.setenv("OCR_PROVIDER", "brain")
        with pytest.raises(ocr.OcrError):
            ocr.get_provider()


class TestAzureProvider:
    def test_missing_credentials_raise_ocr_error(self, monkeypatch):
        monkeypatch.delenv("AZURE_FORM_RECOGNIZER_ENDPOINT", raising=False)
        monkeypatch.delenv("AZURE_FORM_RECOGNIZER_KEY", raising=False)
        with pytest.raises(ocr.OcrError):
            ocr.AzureProvider().extract_lines(b"not really an image")


class TestTesseractProvider:
    def test_blank_image_gives_no_lines_or_friendly_error(self):
        # No tesseract binary on this host -> a friendly OcrError mentioning
        # tesseract; where the binary exists, a blank image yields no lines.
        # Either way there is never an unrelated 500-style exception.
        from PIL import Image

        buffer = io.BytesIO()
        Image.new("L", (100, 100)).save(buffer, format="PNG")
        try:
            lines = ocr.TesseractProvider().extract_lines(buffer.getvalue())
            assert lines == []
        except ocr.OcrError as e:
            assert "tesseract" in str(e).lower()

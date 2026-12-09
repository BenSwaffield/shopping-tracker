"""OCR provider abstraction.

The app only ever uses the *plain text lines* of a receipt (the parser reads
ordered lines, not Azure's structured fields), so any engine that yields
reasonably ordered text lines is a drop-in candidate.

Providers are selected with the OCR_PROVIDER environment variable:

    azure      (default) Azure AI Document Intelligence, prebuilt-receipt
    tesseract  self-hosted Tesseract 5 (needs the tesseract binary)
    rapidocr   self-hosted RapidOCR (ONNX PP-OCR models, pure pip)

Every provider raises OcrError on failure so callers can render a friendly
error instead of a 500 (see app.home()).

All providers return lines shaped like Azure's output, which the receipt
parser depends on: one line per receipt row, with the item name line followed
by its price line (e.g. "628821 MILK SEMI 4 PINT" / "1.65 A").
"""

import io
import os
import re
from datetime import UTC, datetime
from typing import Protocol


class OcrError(Exception):
    """Raised when an OCR provider fails to extract text from an image."""


class OcrProvider(Protocol):
    name: str

    def extract_lines(self, image_bytes: bytes) -> list[str]:
        """Ordered plain-text lines of the receipt. Raises OcrError on failure."""
        ...


# --- line reconstruction helpers ---------------------------------------------
# Receipt photos are two-column rows (item name left, price right). Both
# engines return words/boxes, so rows are rebuilt by grouping on the vertical
# position, then split into the name-line / price-line pairs the parser needs.

# "109B"  -> the decimal point was not recognised, Aldi prices are < £100
# "1.65A" -> the price is glued to its VAT class letter (A = 0%, B = 20%)
# "2 X"   -> quantity marker; the parser's multi-quantity branch needs "2 x"
_MISSING_DOT_PRICE = re.compile(r"^(?P<whole>\d{1,2})(?P<frac>\d{2})(?P<vat>[AB])$")
GLUED_PRICE = re.compile(r"^(?P<whole>\d{1,4})(?P<sep>[.,\-])(?P<frac>\d{2})(?P<vat>[AB]?)$")
PLAIN_PRICE = re.compile(r"^(?P<whole>\d{1,4})[.,](?P<frac>\d{2})$")
QTY_X = re.compile(r"^(?P<qty>\d+)\s*[xX]$")


def _price_parts(token: str) -> tuple[str, str] | None:
    """Return (price, vat-letter) if the token looks like a receipt price."""
    match = _MISSING_DOT_PRICE.fullmatch(token)
    if match:
        return (f"{match['whole']}.{match['frac']}", match["vat"])
    match = GLUED_PRICE.fullmatch(token)
    if match:
        return (f"{match['whole']}.{match['frac']}", match["vat"])
    match = PLAIN_PRICE.fullmatch(token)
    if match:
        return (f"{match['whole']}.{match['frac']}", "")
    return None


def _normalise_token(token: str) -> str:
    match = QTY_X.fullmatch(token)
    if match:
        return f"{match['qty']} x"
    if token in ("X", "x"):
        return "x"
    return token


def _rows_to_lines(rows: list[list[str]]) -> list[str]:
    """Turn reconstructed receipt rows into parser-shaped lines.

    A row ending in a price token becomes two lines (name, price) — exactly
    the two-line format Azure's plain text uses per item.
    """
    lines = []
    for row in rows:
        tokens = []
        for chunk in row:
            tokens.extend(
                _normalise_token(token) for token in chunk.split() if token.strip()
            )
        if not tokens:
            continue
        price = _price_parts(tokens[-1]) if len(tokens) > 1 else None
        vat = ""
        if price is None and len(tokens) > 2 and tokens[-1] in ("A", "B"):
            # "0.49 A" — the VAT class letter came through as its own token
            price = _price_parts(tokens[-2])
            vat = tokens[-1]
        if price:
            lines.append(" ".join(tokens[: -2 if vat else -1]))
            lines.append(f"{price[0]} {vat or price[1]}".strip())
        else:
            lines.append(" ".join(tokens))
    return lines


def _group_rows(
    words: list[tuple[int, int, int, str]],
) -> list[list[str]]:
    """Group (top, left, height, text) words into visual rows, left-to-right."""
    words = sorted(words, key=lambda word: (word[0], word[1]))
    heights = sorted(word[2] for word in words)
    tolerance = max(1, heights[len(heights) // 2] // 2) if heights else 1
    rows: list[tuple[int, list[tuple[int, str]]]] = []
    for top, left, _height, text in words:
        if rows and top - rows[-1][0] <= tolerance:
            rows[-1][1].append((left, text))
        else:
            rows.append((top, [(left, text)]))
    return [
        [text for _, text in sorted(row_words, key=lambda item: item[0])]
        for _top, row_words in rows
    ]


def _load_image(image_bytes: bytes):
    from PIL import Image, ImageOps, UnidentifiedImageError

    try:
        image = Image.open(io.BytesIO(image_bytes))
        image = ImageOps.exif_transpose(image)  # phone photos are stored rotated
        image.load()
    except (UnidentifiedImageError, OSError) as e:
        raise OcrError(f"Could not read that image file: {e}") from e
    return image


# --- providers ---------------------------------------------------------------


class AzureProvider:
    """Azure AI Document Intelligence (`prebuilt-receipt`).

    The Azure SDK is imported lazily inside the methods so that deployments
    without OCR_PROVIDER=azure need neither the SDK nor credentials.
    """

    name = "azure"

    def extract_lines(self, image_bytes: bytes) -> list[str]:
        from azure.ai.documentintelligence import DocumentIntelligenceClient
        from azure.ai.documentintelligence.models import AnalyzeDocumentRequest
        from azure.core.credentials import AzureKeyCredential
        from azure.core.exceptions import HttpResponseError

        endpoint = os.environ.get("AZURE_FORM_RECOGNIZER_ENDPOINT")
        key = os.environ.get("AZURE_FORM_RECOGNIZER_KEY")
        if not endpoint or not key:
            raise OcrError(
                "Azure OCR is selected but AZURE_FORM_RECOGNIZER_ENDPOINT / "
                "AZURE_FORM_RECOGNIZER_KEY are not set. Set them in .env or "
                "choose a self-hosted provider with OCR_PROVIDER."
            )
        client = DocumentIntelligenceClient(
            endpoint=endpoint,
            credential=AzureKeyCredential(key),
        )
        try:
            poller = client.begin_analyze_document(
                "prebuilt-receipt",
                AnalyzeDocumentRequest(bytes_source=image_bytes),
            )
            result = poller.result()
        except HttpResponseError as e:
            raise OcrError(f"Azure Document Intelligence rejected the image: {e.message}") from e
        except Exception as e:
            raise OcrError(f"Azure Document Intelligence request failed: {e}") from e
        content = getattr(result, "content", None)
        if not content:
            raise OcrError("Azure Document Intelligence returned no text for this image.")
        return content.split("\n")


class TesseractProvider:
    """Self-hosted Tesseract 5 via pytesseract.

    Receipt photos get a Pillow-only preprocess (EXIF transpose, grayscale,
    upscale to at least 1000 px width, autocontrast; thresholding is
    available but hurt accuracy in the benchmark). Words come from
    image_to_data and are rebuilt into rows/lines (image_to_string cannot be
    trusted to keep the item/price line structure on receipt photos). The
    page segmentation mode can be tuned with TESSERACT_PSM.
    """

    name = "tesseract"

    def __init__(
        self,
        psm: int | None = None,
        min_width: int = 1000,
        threshold: int | None = None,
        min_confidence: float = 30,
    ):
        self.psm = psm if psm is not None else int(os.environ.get("TESSERACT_PSM", "4"))
        self.min_width = min_width
        self.threshold = threshold
        self.min_confidence = min_confidence

    def _preprocess(self, image):
        from PIL import Image, ImageOps

        image = image.convert("L")
        if image.width < self.min_width:
            scale = self.min_width / image.width
            image = image.resize(
                (self.min_width, round(image.height * scale)),
                Image.Resampling.LANCZOS,
            )
        image = ImageOps.autocontrast(image)
        if self.threshold is not None:
            image = image.point(lambda p: 255 if p > self.threshold else 0)
        return image

    def extract_lines(self, image_bytes: bytes) -> list[str]:
        import pytesseract

        image = _load_image(image_bytes)
        try:
            data = pytesseract.image_to_data(
                self._preprocess(image),
                config=f"--psm {self.psm}",
                output_type=pytesseract.Output.DICT,
            )
        except pytesseract.TesseractNotFoundError as e:
            raise OcrError(
                "The tesseract binary is not installed. Install the "
                "tesseract-ocr system package, or set OCR_PROVIDER=azure."
            ) from e
        except Exception as e:
            raise OcrError(f"Tesseract OCR failed: {e}") from e

        words = []
        for i in range(len(data["text"])):
            text = data["text"][i].strip()
            try:
                confidence = float(data["conf"][i])
            except (ValueError, TypeError):
                confidence = -1
            if not text or confidence < self.min_confidence:
                continue
            words.append(
                (int(data["top"][i]), int(data["left"][i]), int(data["height"][i]), text)
            )
        return _rows_to_lines(_group_rows(words))


class RapidOCRProvider:
    """Self-hosted RapidOCR (ONNX PP-OCR models, bundled with the package).

    Detection boxes are grouped into visual rows and rebuilt into the
    name-line / price-line structure the parser expects. Models ship inside
    the rapidocr-onnxruntime wheel, so there is no first-run download.
    """

    name = "rapidocr"

    def __init__(self, min_confidence: float = 0.0):
        try:
            from rapidocr_onnxruntime import RapidOCR
        except ImportError as e:
            raise OcrError(
                "rapidocr-onnxruntime is not installed "
                "(pip install rapidocr-onnxruntime), or set OCR_PROVIDER=azure."
            ) from e
        self._engine = RapidOCR()
        self.min_confidence = min_confidence

    def extract_lines(self, image_bytes: bytes) -> list[str]:
        import numpy as np

        image = _load_image(image_bytes)
        try:
            result, _ = self._engine(np.asarray(image.convert("RGB")))
        except Exception as e:
            raise OcrError(f"RapidOCR failed: {e}") from e
        if not result:
            raise OcrError("RapidOCR returned no text for this image.")
        # result rows are [box(4 corners), text, confidence]
        words = []
        for box, text, confidence in result:
            if float(confidence) < self.min_confidence:
                continue
            top = min(point[1] for point in box)
            left = min(point[0] for point in box)
            height = max(point[1] for point in box) - top
            words.append((int(top), int(left), int(height), text))
        return _rows_to_lines(_group_rows(words))


def get_provider() -> OcrProvider:
    """Return the OCR provider selected by OCR_PROVIDER (default: azure)."""
    name = os.environ.get("OCR_PROVIDER", "azure").strip().lower()
    if name == "azure":
        return AzureProvider()
    if name == "tesseract":
        return TesseractProvider()
    if name == "rapidocr":
        return RapidOCRProvider()
    raise OcrError(
        f"Unknown OCR_PROVIDER '{name}'. Valid values: azure, tesseract, rapidocr."
    )


def log_ocr_text(provider_name: str, lines: list[str], log_path: str = "data/log.txt") -> None:
    """Append the raw OCR text to the log, prefixed with a provider header."""
    timestamp = datetime.now(UTC).astimezone().isoformat(timespec="seconds")
    try:
        with open(log_path, "a") as log_file:
            log_file.write(f"=== {provider_name} {timestamp} ===\n")
            log_file.write("\n".join(lines) + "\n\n")
    except OSError as e:
        print(f"Could not write OCR log {log_path}: {e}")

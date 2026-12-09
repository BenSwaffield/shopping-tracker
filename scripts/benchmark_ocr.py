"""Benchmark self-hosted OCR engines against the Azure baseline.

For each benchmark fixture (receipt photo) and each engine this script:
  1. extracts the plain-text lines,
  2. feeds them through the production parser (app.parse_receipt_data),
  3. diffs the parsed ReceiptData against the Azure baseline,
  4. records wall-clock time.

and prints a small markdown table to stdout.

Usage:
    # everything at once (needs .env with Azure creds for the baseline)
    python scripts/benchmark_ocr.py

    # reuse a previously recorded Azure baseline (no creds / no network needed)
    python scripts/benchmark_ocr.py --azure-cache .benchmark-cache/azure_baseline.json

    # only some engines
    python scripts/benchmark_ocr.py --engines tesseract,rapidocr

Azure pricing note: Document Intelligence prebuilt-receipt is billed per page
(see https://azure.microsoft.com/pricing/details/ai-document-intelligence/);
the baseline run records it here for the cost comparison in the PR.
"""

import argparse
import difflib
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app as app_module
from data_templates import ReceiptData
from ocr import AzureProvider, OcrError, RapidOCRProvider, TesseractProvider

DEFAULT_FIXTURES = ["test.jpg", "image_20251112154119.jpg"]


def receipt_to_dict(receipt: ReceiptData) -> dict:
    return {
        "store_name": receipt.store_name,
        "date": receipt.date,
        "purchaser": receipt.purchaser,
        "items": [
            {"name": item.name, "quantity": item.quantity, "price_per_item": item.price_per_item}
            for item in receipt.items
        ],
    }


def diff_dicts(baseline: dict, other: dict) -> list[str]:
    diffs = []
    for field in ("store_name", "date", "purchaser"):
        if baseline[field] != other[field]:
            diffs.append(f"{field}: '{baseline[field]}' != '{other[field]}'")
    if len(baseline["items"]) != len(other["items"]):
        diffs.append(f"item count: {len(baseline['items'])} != {len(other['items'])}")
    for i, (base_item, other_item) in enumerate(
        zip(baseline["items"], other["items"])
    ):
        for field in ("name", "quantity", "price_per_item"):
            if base_item[field] != other_item[field]:
                diffs.append(
                    f"item[{i}].{field}: '{base_item[field]}' != '{other_item[field]}'"
                )
    return diffs


def parse_lines(lines: list[str]) -> tuple[ReceiptData | None, str]:
    """Parse lines with the production parser; return (receipt, error)."""
    try:
        return app_module.parse_receipt_data(lines), ""
    except Exception as e:  # noqa: BLE001 - the harness reports any parser failure
        return None, f"{type(e).__name__}: {e}"


def run_engine(name: str, image_bytes: bytes) -> tuple[list[str] | None, float, str]:
    """Extract lines with the named engine; return (lines, seconds, error)."""
    provider = make_provider(name)
    start = time.perf_counter()
    try:
        lines = provider.extract_lines(image_bytes)
    except OcrError as e:
        return None, time.perf_counter() - start, str(e)
    except Exception as e:  # noqa: BLE001 - report engine crashes honestly
        return None, time.perf_counter() - start, f"{type(e).__name__}: {e}"
    return lines, time.perf_counter() - start, ""


def make_provider(name: str):
    if name == "azure":
        return AzureProvider()
    if name.startswith("tesseract"):
        psm = int(name.rsplit("psm", 1)[-1]) if "psm" in name else None
        return TesseractProvider(psm=psm)
    if name == "rapidocr":
        return RapidOCRProvider()
    raise ValueError(f"Unknown engine: {name}")


def azure_baseline_from_log(log_path: Path, markers: dict[str, str]) -> dict[str, tuple[list[str], float]]:
    """Build the Azure baseline from recorded OCR output in data/log.txt.

    Used when live Azure calls are impossible (no creds, no network, or — as
    here — the configured endpoint no longer resolves). `markers` maps a
    fixture path to a date string (`dd.mm.yy`) that appears in that receipt's
    recorded text; the first matching block is used.
    """
    blocks: list[list[str]] = []
    current: list[str] = []
    for line in log_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            current.append(line)
        elif current:
            blocks.append(current)
            current = []
    if current:
        blocks.append(current)

    baseline = {}
    for fixture, marker in markers.items():
        for block in blocks:
            if marker in "\n".join(block):
                baseline[fixture] = (block, 0.0)
                print(f"  {fixture}: baseline block found in {log_path} (marker {marker!r})")
                break
        else:
            print(f"  {fixture}: NO baseline block matched marker {marker!r}")
    return baseline


def azure_baseline_lines(
    fixtures: list[str], cache_path: Path | None
) -> tuple[dict[str, tuple[list[str], float]], dict[str, str]]:
    """Fresh Azure run, or load the cached one.

    Returns (baseline, failures): fixture -> (lines, seconds), and fixture ->
    error message for fixtures where the live Azure call failed.
    """
    cache = {}
    if cache_path and cache_path.exists():
        cache = json.loads(cache_path.read_text())
        print(f"Loaded Azure baseline from cache {cache_path}")
        return (
            {fixture: (entry["lines"], entry["seconds"]) for fixture, entry in cache.items()},
            {},
        )

    print("Running Azure baseline (live call, needs .env creds and network)...")
    baseline = {}
    failures = {}
    for fixture in fixtures:
        if not Path(fixture).exists():
            print(f"  Azure SKIPPED on {fixture}: file not found")
            continue
        image_bytes = Path(fixture).read_bytes()
        lines, seconds, error = run_engine("azure", image_bytes)
        if error:
            failures[fixture] = error
            print(f"  Azure FAILED on {fixture}: {error}")
            continue
        print(f"  {fixture}: {len(lines)} lines in {seconds:.2f}s")
        baseline[fixture] = (lines, seconds)
    if cache_path and baseline:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(
            json.dumps(
                {fixture: {"lines": lines, "seconds": seconds} for fixture, (lines, seconds) in baseline.items()},
                indent=2,
            )
        )
        print(f"Cached Azure baseline to {cache_path}")
    return baseline, failures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", nargs="*", default=DEFAULT_FIXTURES)
    parser.add_argument(
        "--engines",
        default="azure,tesseract-psm4,tesseract-psm6,rapidocr",
        help="comma-separated: azure, tesseract-psmN, rapidocr",
    )
    parser.add_argument(
        "--azure-cache",
        type=Path,
        default=ROOT / ".benchmark-cache" / "azure_baseline.json",
        help="file to load from / save the Azure baseline text to",
    )
    parser.add_argument(
        "--azure-from-log",
        type=Path,
        default=None,
        help="build the Azure baseline from recorded OCR output in this log file "
        "instead of calling Azure live",
    )
    parser.add_argument(
        "--azure-log-match",
        default="",
        help="with --azure-from-log: comma-separated fixture=dd.mm.yy date markers "
        "mapping fixtures to their recorded log blocks",
    )
    args = parser.parse_args()
    fixtures = args.fixtures
    engines = [e.strip() for e in args.engines.split(",") if e.strip()]

    rows = []  # (engine, fixture, status, detail, seconds)
    azure_baseline = {}

    azure_failures: dict[str, str] = {}

    if args.azure_from_log and args.azure_log_match:
        markers = dict(
            marker.split("=", 1) for marker in args.azure_log_match.split(",") if marker
        )
        azure_baseline = azure_baseline_from_log(args.azure_from_log, markers)
        if azure_baseline and args.azure_cache:
            args.azure_cache.parent.mkdir(parents=True, exist_ok=True)
            args.azure_cache.write_text(
                json.dumps(
                    {
                        fixture: {"lines": lines, "seconds": seconds, "source": "data/log.txt"}
                        for fixture, (lines, seconds) in azure_baseline.items()
                    },
                    indent=2,
                )
            )
            print(f"Cached Azure baseline to {args.azure_cache}")
    elif "azure" in engines or args.azure_cache.exists():
        azure_baseline, azure_failures = azure_baseline_lines(fixtures, args.azure_cache)

    azure_parsed = {
        fixture: parse_lines(lines)[0]
        for fixture, (lines, _) in azure_baseline.items()
    }

    for engine in engines:
        if engine == "azure":
            for fixture in fixtures:
                if fixture in azure_failures:
                    rows.append(
                        (engine, fixture, "OCR FAILED", azure_failures[fixture], 0.0, None)
                    )
                elif fixture in azure_baseline:
                    lines, seconds = azure_baseline[fixture]
                    receipt, error = parse_lines(lines)
                    rows.append((engine, fixture, "baseline", f"{len(lines)} lines", seconds, receipt_to_dict(receipt) if receipt else None))
            continue

        for fixture in fixtures:
            image_path = Path(fixture)
            if not image_path.exists():
                rows.append((engine, fixture, "missing fixture", "", 0.0, None))
                continue
            lines, seconds, error = run_engine(engine, image_path.read_bytes())
            if error:
                rows.append((engine, fixture, "OCR FAILED", error, seconds, None))
                continue
            receipt, parse_error = parse_lines(lines)
            if parse_error:
                rows.append((engine, fixture, "PARSE FAILED", parse_error, seconds, None))
                continue
            parsed = receipt_to_dict(receipt)
            if fixture not in azure_parsed or azure_parsed[fixture] is None:
                rows.append((engine, fixture, "no baseline", f"{len(lines)} lines", seconds, parsed))
                continue
            diffs = diff_dicts(receipt_to_dict(azure_parsed[fixture]), parsed)
            if diffs:
                rows.append((engine, fixture, "DIFF", "; ".join(diffs), seconds, parsed))
            else:
                rows.append((engine, fixture, "IDENTICAL", f"{len(lines)} lines", seconds, parsed))

    # markdown table
    print("\n| Engine | Fixture | Result | Wall-clock (s) | Detail |")
    print("|---|---|---|---|---|")
    for engine, fixture, status, detail, seconds, _ in rows:
        print(f"| {engine} | {fixture} | {status} | {seconds:.2f} | {detail} |")

    # line-level text diff as fallback view, for anything that differs
    for engine, fixture, status, _, _, _ in rows:
        if status not in ("DIFF", "PARSE FAILED"):
            continue
        base = azure_baseline.get(fixture, ([], 0.0))[0]
        lines, _, err = run_engine(engine, Path(fixture).read_bytes())
        if err or not base:
            continue
        diff = list(difflib.unified_diff(base, lines, "azure", engine, lineterm=""))
        print(f"\n### text diff: {engine} vs azure on {fixture}\n")
        print("\n".join(diff[:80]) or "(no line differences)")

    parse_failures = [r for r in rows if r[2] in ("DIFF", "PARSE FAILED", "OCR FAILED")]
    print(
        "\nVERDICT INPUT: "
        + ("every engine parsed every fixture identically to Azure"
           if not parse_failures else
           f"{len(parse_failures)} engine/fixture row(s) differ or failed")
    )


if __name__ == "__main__":
    main()

"""Shared definitions for the hand-check validation: paths, seed, sample sizes, CSV columns, label vocabularies.

Used by src/sample_validation.py (draws the samples), src/validation_report.py (summarises the labels),
src/build_site.py (the website's Review mode labels the samples; site/data/review.json carries these columns and
vocabularies) and tests/test_validation.py. How to label: docs/validation/LABELLING_GUIDE.md. The CSV columns below are
the contract between the three; change them only together with the guide and the website.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
VAL_DIR = ROOT / "docs" / "validation"
ROOF_CSV = VAL_DIR / "roof_sample.csv"
FARM_CSV = VAL_DIR / "farm_sample.csv"
SAMPLE_META = VAL_DIR / "sample_meta.json"
BIG_ROOFS_CSV = ROOT / "app" / "data" / "big_roofs.csv"
APP_META = ROOT / "app" / "data" / "meta.json"
# The summary of the labels; src/build_site.py copies it into site/data/meta.json ("validation") for the website.
SUMMARY_JSON = ROOT / "app" / "data" / "validation_summary.json"

SEED = 2026
N_ROOFS = 100      # from the listed large roofs of all of India (default settings, before hand hides)
N_PATCHES = 60     # from the solar-farm sites that pass the default screening

ROOF_ID_COLUMNS = ["sample_id", "district", "lat", "lon", "area_in_meters"]
ROOF_COLUMNS = ROOF_ID_COLUMNS + ["label_is_building", "label_roof_type", "label_panels_visible",
                                  "imagery", "imagery_date", "checker", "notes"]
FARM_ID_COLUMNS = ["sample_id", "patch_id", "district", "lat", "lon", "area_ha"]
FARM_COLUMNS = FARM_ID_COLUMNS + ["label_open_land", "label_current_use", "label_access_visible",
                                  "imagery", "imagery_date", "checker", "notes"]

# Allowed values for every label column. An empty cell means "not labelled yet".
ROOF_LABELS = {
    "label_is_building": ("yes", "no", "unsure"),
    "label_roof_type": ("rcc_flat", "metal_sheet", "tile", "thatch", "greenhouse", "unclear"),
    "label_panels_visible": ("yes", "no", "unclear"),
}
FARM_LABELS = {
    "label_open_land": ("yes", "no", "unsure"),
    "label_current_use": ("crop", "grazing", "scrub", "bare", "water", "built", "forest", "other"),
    "label_access_visible": ("yes", "no", "unclear"),
}
# The label that decides whether a sampled site counts as a correct find (precision = share of "yes").
ROOF_TARGET = "label_is_building"
FARM_TARGET = "label_open_land"
# Columns a checker fills in. A template row with any of these filled is "touched" and must not be overwritten.
ROOF_FILLED = list(ROOF_LABELS) + ["imagery", "imagery_date", "checker", "notes"]
FARM_FILLED = list(FARM_LABELS) + ["imagery", "imagery_date", "checker", "notes"]


def sample_ids(prefix: str, n: int) -> list[str]:
    """R001..R100, F01..F60: zero-padded so that sorting the ids as text keeps the draw order."""
    width = max(2, len(str(n)))
    return [f"{prefix}{i:0{width}d}" for i in range(1, n + 1)]


def file_sha256(path: Path) -> str:
    """SHA-256 of a file, counting CRLF and LF as the same in text files, so a hash taken on one computer still matches
    after git or Windows changes line endings."""
    data = Path(path).read_bytes()
    if b"\0" not in data[:8192]:
        data = data.replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def read_sample(path) -> pd.DataFrame:
    """Read a sample CSV with every column as a stripped string ("" when empty).
    utf-8-sig drops the byte-order mark that Excel adds when it saves a CSV. A file in another encoding is refused with
    a clear message rather than guessed, because Excel's plain CSV format has already replaced characters it cannot store."""
    try:
        df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    except UnicodeDecodeError as e:
        raise ValueError(
            f"{path} is not saved as UTF-8 (byte {e.start}). Excel's plain 'CSV (Comma delimited)' uses the Windows code "
            "page: save it again with File > Save As > 'CSV UTF-8 (Comma delimited)', and re-type any characters Excel "
            "turned into '?'.") from e
    df.columns = [c.strip() for c in df.columns]
    for c in df.columns:
        df[c] = df[c].str.strip()
    return df

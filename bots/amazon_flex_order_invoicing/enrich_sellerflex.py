#!/usr/bin/env python3
"""
Step 20 — Enrich Seller Flex dataset with Seller Central data (Pincode).

Loads Seller Flex merged CSV and Seller Central All Orders CSV, joins on order ID,
adds Pincode column from ship-postal-code, then outputs with exact column order.

Used as the 3rd step in the main pipeline (main.py). After MSKU mapping, main.py keeps
only rows whose ExSD date is today (local date); see filter_csv_exsd_today.
"""

import logging
from datetime import date
from pathlib import Path

import pandas as pd

# Do not configure logging here when imported by main; main.py configures root logger
logger = logging.getLogger(__name__)

# Final output columns in exact order (as required)
FINAL_COLUMNS = [
    "Shipment Creation Date",
    "Shipment ID",
    "shipmentType",
    "SKU",
    "MSKU",
    "ASIN",
    "Custom ID",
    "Title",
    "Shipment Tracking ID",
    "Customer Order ID",
    "Units",
    "Status",
    "Order Value",
    "ExSD",
    "Assigned to picklist",
    "Packed",
    "Actual Shipout Date",
    "Hazmat",
    "SerialNumber",
    "EXpiry",
    "giftmsg",
    "gift wrap",
    "isFastTrack",
    "WarehouseCode",
    "Pincode",
]


def filter_dataframe_exsd_today(df: pd.DataFrame) -> pd.DataFrame:
    """
    Keep rows whose ExSD calendar date is today (local machine date).

    Time of day is ignored (e.g. ``06-Apr-2026 02:00 PM`` matches if today is 6 Apr 2026).
    Rows with missing or unparseable ExSD are dropped.
    """
    if "ExSD" not in df.columns:
        logger.warning("ExSD column missing; skipping ExSD=today filter")
        return df
    # Mixed formats: date-only, or datetime strings like "06-Apr-2026 02:00 PM"
    parsed = pd.to_datetime(df["ExSD"], errors="coerce", format="mixed", dayfirst=True)
    today = date.today()
    mask = parsed.dt.date == today
    n_before = len(df)
    unparseable = int(parsed.isna().sum())
    if unparseable:
        logger.warning(
            "ExSD filter: %d row(s) had missing/unparseable ExSD (excluded from output)",
            unparseable,
        )
    out = df.loc[mask].copy()
    logger.info(
        "ExSD filter: kept %d of %d rows (ExSD date == %s; time ignored)",
        len(out),
        n_before,
        today.isoformat(),
    )
    return out


def filter_csv_exsd_today(path: str | Path) -> bool:
    """Read CSV, keep only rows with ExSD date == today, write back. Returns True on success."""
    path = Path(path)
    if not path.exists():
        logger.error("ExSD filter: file not found: %s", path)
        return False
    try:
        df = pd.read_csv(path, low_memory=False)
    except Exception as e:
        logger.exception("ExSD filter: failed to load %s: %s", path, e)
        return False
    out = filter_dataframe_exsd_today(df)
    try:
        out.to_csv(
            path,
            index=False,
            encoding="utf-8",
            na_rep="",
            date_format="%Y-%m-%d",
        )
    except Exception as e:
        logger.exception("ExSD filter: failed to save %s: %s", path, e)
        return False
    logger.info("ExSD filter: saved %s", path.resolve())
    return True


def run(sellerflex_path: str | Path, central_path: str | Path) -> bool:
    """
    Enrich Seller Flex CSV with Pincode from Seller Central.
    Join: amazon-order-id (central) = Customer Order ID (flex).
    Adds column Pincode from ship-postal-code; missing matches get blank.
    Overwrites sellerflex_path. Returns True on success.
    """
    sellerflex_path = Path(sellerflex_path)
    central_path = Path(central_path)

    logger.info("Enrich: loading Seller Flex file: %s", sellerflex_path)
    logger.info("Enrich: loading Seller Central file: %s", central_path)

    if not sellerflex_path.exists():
        logger.error("Enrich: Seller Flex file not found: %s", sellerflex_path)
        return False
    if not central_path.exists():
        logger.error("Enrich: Seller Central file not found: %s", central_path)
        return False

    try:
        central_df = pd.read_csv(central_path, low_memory=False)
        flex_df = pd.read_csv(sellerflex_path, low_memory=False)
    except Exception as e:
        logger.exception("Enrich: failed to load CSVs: %s", e)
        return False

    required_central = {"amazon-order-id", "ship-postal-code"}
    if not required_central.issubset(central_df.columns):
        missing = required_central - set(central_df.columns)
        logger.error("Enrich: Seller Central missing columns: %s", missing)
        return False
    if "Customer Order ID" not in flex_df.columns:
        logger.error("Enrich: Seller Flex missing column: Customer Order ID")
        return False

    logger.info("Enrich: joining on Customer Order ID = amazon-order-id (left join)")
    merged_df = flex_df.merge(
        central_df[["amazon-order-id", "ship-postal-code"]],
        left_on="Customer Order ID",
        right_on="amazon-order-id",
        how="left",
    )
    merged_df.rename(columns={"ship-postal-code": "Pincode"}, inplace=True)
    merged_df.drop(columns=["amazon-order-id"], inplace=True)
    merged_df["Pincode"] = merged_df["Pincode"].fillna("").astype(str)

    # Normalize warehouse column name (we write WarehouseCode from sellerflex)
    if "warehouse_code" in merged_df.columns and "WarehouseCode" not in merged_df.columns:
        merged_df.rename(columns={"warehouse_code": "WarehouseCode"}, inplace=True)

    # Reorder to final column list; add missing columns as empty, drop extras
    for col in FINAL_COLUMNS:
        if col not in merged_df.columns:
            merged_df[col] = ""
    out_df = merged_df[FINAL_COLUMNS].copy()
    out_df = out_df.fillna("")

    matched = out_df["Pincode"].ne("").sum()
    total = len(out_df)
    logger.info("Enrich: matched Pincode for %d of %d rows", matched, total)
    logger.info("Enrich: output columns (%d): %s", len(FINAL_COLUMNS), FINAL_COLUMNS)

    # Write with explicit encoding and no NaN markers so editors open the file reliably
    out_df.to_csv(
        sellerflex_path,
        index=False,
        encoding="utf-8",
        na_rep="",
        date_format="%Y-%m-%d",
    )
    logger.info("Enrich: saved to %s", sellerflex_path.resolve())
    return True


if __name__ == "__main__":
    import argparse
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        force=True,
    )
    parser = argparse.ArgumentParser(description="Enrich Seller Flex CSV with Pincode from Seller Central.")
    parser.add_argument("sellerflex_csv", type=Path, help="Path to merged sellerflex-*.csv")
    parser.add_argument("central_csv", type=Path, help="Path to Seller Central allorders_*.csv")
    args = parser.parse_args()
    ok = run(args.sellerflex_csv, args.central_csv)
    if ok:
        filter_csv_exsd_today(args.sellerflex_csv)
    exit(0 if ok else 1)

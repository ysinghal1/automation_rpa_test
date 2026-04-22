import re
import time
import logging
import pandas as pd
from abc import ABC, abstractmethod
from typing import Tuple


logger = logging.getLogger(__name__)


class BaseHandler(ABC):

    def __init__(self):
        self._df_ref = None

    @abstractmethod
    def identify(self, full_text: str) -> bool:
        """Return True if this handler owns the PDF"""
        ...

    @abstractmethod
    def extract_metadata(self, full_text: str, pdf_path: str) -> Tuple[str, str]:
        """Return (site_code/dc_code, po_number)."""
        ...

    @property
    @abstractmethod
    def company_name(self) -> str:
        """Human-readable company name, e.g. 'Infiniti Retail Limited'"""
        ...

    @property
    @abstractmethod
    def portal_name(self) -> str:
        """Portal label used in ERP output, e.g. 'Infiniti'"""
        ...

    @property
    @abstractmethod
    def reference_sheet(self) -> str:
        """Sheet name in RC_Portal_Details.xlsx for this vendor."""
        ...

    @property
    @abstractmethod
    def text_end_marker(self) -> str:
        """
        Phrase that marks the END of useful content.
        Everything after this phrase is discarded.
        Return '' to skip tail-trimming.
        """
        ...

    @property
    @abstractmethod
    def text_start_marker(self) -> str:
        """
        Phrase that marks the START of useful content.
        Everything before this phrase is discarded.
        Return '' to skip head-trimming.
        """
        ...



    # ── Main extraction — must be implemented per vendor ───────────────────
    @abstractmethod
    def extract_table(self, pdf_path: str, full_text: str) -> pd.DataFrame:
        """Parse the PDF and return a DataFrame with columns [Article Code, Qty, Price]."""
        ...

    # ── Preprocessing — shared by all vendors ────────────────────────────────

    def preprocess(self, items: pd.DataFrame, po_num: str, dc_code: str, ref_path: str) -> pd.DataFrame:
        """

        input items: DataFrame with columns [Article Code, Qty, Price]

        Merge extracted items against the reference sheet and return an
        ERP-ready DataFrame.

        Merge strategy:
          1. Join items → ref on Article Code  (gets KENT SKU per line item)
          2. Join result → ref on dc_code / facility_name 2  (gets site metadata)
        """
        try:
            if self._df_ref is None:
                self._df_ref = pd.read_excel(
                    ref_path, sheet_name=self.reference_sheet, dtype=object
                )
                logger.info(f"Loaded reference sheet: {self.reference_sheet}")

            items = items.copy()
            items["po_num"]  = po_num
            items["dc_code"] = dc_code

            items["Article Code"]        = items["Article Code"].astype(str).str.strip()
            self._df_ref["Article code"] = self._df_ref["Article code"].astype(str).str.strip()

            # Join 1 — article code → KENT SKU
            merged_df = pd.merge(
                items,
                self._df_ref,
                left_on="Article Code",
                right_on="Article code",
                how="left",
            )
            merged_df = merged_df[["Qty", "Price", "po_num", "dc_code", "KENT SKU"]]

            # Join 2 — dc_code → site metadata
            final_merged = pd.merge(
                merged_df,
                self._df_ref,
                left_on="dc_code",
                right_on="facility_name 2",
                how="left",
            )

            final_merged["Portal"]        = self.portal_name
            final_merged["Customer Name"] = self.company_name

            final_merged["Qty"]   = final_merged["Qty"].fillna(0)
            final_merged["Price"] = final_merged["Price"].fillna(0)

            str_cols = ["Portal", "Customer Name", "BP CODE", "Address Code"]
            final_merged[str_cols] = final_merged[str_cols].fillna("")

            return final_merged[[
                "Portal",
                "po_num",
                "BP CODE",
                "Address Code",
                "KENT SKU_x",
                "Qty",
                "Price",
                "Emp Code",
                "Customer Name",
                "W/H Code",
            ]]

        except KeyError as e:
            logger.error(
                f"Mapping failed for PO {po_num}. Missing column in Reference Excel: {e}"
            )
            return pd.DataFrame()
        except Exception as e:
            logger.error(
                f"Error preprocessing data for PO {po_num} — {e}", exc_info=True
            )
            return pd.DataFrame()
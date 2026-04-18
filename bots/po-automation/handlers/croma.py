import re
import pandas as pd
import logging

from base_handler import BaseHandler



logger = logging.getLogger(__name__)


class CromaHandler(BaseHandler):

    def __init__(self):
        super().__init__()

    @property
    def company_name(self):
        return "Infiniti Retail Limited"
    
    @property
    def portal_name(self):
        return "Infiniti"
    
    @property
    def reference_sheet(self):
        return "Croma_Details"

    
    @property
    def text_end_marker(self):
        return "This is system generated"
    
    @property
    def text_start_marker(self) -> str:
        # Items table always follows this line
        return "PLEASE SUPPLY IN GOOD ORDER AND CONDITION"
    

    def identify(self, full_text: str):
        return 'infiniti retail limited' in full_text.lower()
    

    def extract_metadata(self, full_text: str, pdf_path: str):
        """
        Output: (DC code, PO number)
        """
        try:

            # Extract DC code and PO number using regex
            dc_match  = re.search(r"\bD\d{3}\b", full_text)
            po_match  = re.search(r"PURCHASE\s*ORDER\s*:?\s*(\d+)", full_text)
    
            dc_code = dc_match.group(0)  if dc_match else ""
            po_num  = po_match.group(1)  if po_match else ""

            if not dc_code:
                logger.warning(f"No DC code found in: {pdf_path}")
                return "", ""

            if not po_num:
                logger.warning(f"No PO number found in: {pdf_path}")
                return "", ""
            
            logger.info(f"DC code: {dc_code}, PO number: {po_num}")

            return dc_code, po_num
        
        except Exception as e:
            logger.error(f"Error extracting DC or PO Number: {pdf_path} — {e}", exc_info=True)
            return "", ""


    def extract_table(self, pdf_path: str, full_text: str) -> pd.DataFrame:
        """
        Trim the raw PDF text using vendor-specific markers, call the LLM,
        and return a clean DataFrame with columns [Article Code, Qty, Price].

        Subclasses control trimming via text_end_marker / text_start_marker.
        Override _call_llm() to use a different LLM backend per vendor.
        """

        # 1. Trim the end (keep everything BEFORE the first occurrence of end_marker)
        if self.text_end_marker and self.text_end_marker.lower() in full_text.lower():
            full_text = re.split(
                re.escape(self.text_end_marker), full_text, flags=re.IGNORECASE, maxsplit=1
            )[0]

        # 2. Trim the start (keep everything AFTER the first occurrence of start_marker)
        if self.text_start_marker and self.text_start_marker.lower() in full_text.lower():
            parts = re.split(
                re.escape(self.text_start_marker), full_text, flags=re.IGNORECASE, maxsplit=1
            )
            full_text = parts[-1]

        # 3. Remove leading and trailing whitespace
        full_text = full_text.strip()

        cleaned = re.sub(r'\s+', ' ', full_text)

        pattern = re.compile(
            r'\b(\d{6})\b'
            r'\s+\d{8}\s+'
            r'\S+\s+'
            r'[^0-9]*?'
            r'(\d+\.\d{3})\s+'
            r'(\d+\.\d{2})\s+'
            r'EA',
            re.IGNORECASE
        )

        matches = pattern.findall(cleaned)

    
        data = []
        for article_code, qty, price in matches:
            data.append({
                'Article Code': article_code,
                'Qty': float(qty),
                'Price': float(price)
            })

        df = pd.DataFrame(data, columns=['Article Code', 'Qty', 'Price'])

        if df.empty:
            logger.info(f"[{self.portal_name}] Extracted {len(df)} rows via regex.")
            return pd.DataFrame(columns=['Article Code', 'Qty', 'Price'])

        # Data Cleaning
        # Remove commas from currency and convert to proper numeric types
        df['Price'] = df['Price'].astype(float)
        df['Qty'] = df['Qty'].astype(float)

        logger.info(f"[{self.portal_name}] Extracted {len(df)} rows via regex.")

        logger.info("\n" + df.to_string(index=False))
        
        return df

import re
import pandas as pd
import logging

from base_handler import BaseHandler


logger = logging.getLogger(__name__)


class ZeptoHandler(BaseHandler):

    def __init__(self):
        super().__init__()

    @property
    def company_name(self):
        return "Zepto Private Limited"
    
    @property
    def portal_name(self):
        return "Zepto"
    
    @property
    def reference_sheet(self):
        return "Zepto_Details"
    

    @property
    def text_end_marker(self):
        return "Total Taxable Amount"
    
    @property
    def text_start_marker(self) -> str:
        # Items table always follows this line
        return "Unit Base Taxable CGST SGST IGST CESS Additional"
    
    
    def identify(self, full_text: str):
        return 'zepto private limited' in full_text.lower()
    
    def extract_metadata(self, full_text: str, pdf_path: str):
        """
        Output: (DC code, PO number)
        """

        possible_dc_codes = ['GUR044M', 'BLR135M', 'MUM175M', 'CHN063M']

        try:

            # Extract DC code and PO number using regex
            dc_code = next((code for code in possible_dc_codes if code.lower() in full_text.lower()), "")
            
            po_match = re.search(r"PO\s*No[:\s]*([Pp]\d+)", full_text)
    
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

        # Regex pattern:
        # (EAN) (Qty) (MRP) (Unit Base Cost)
        pattern = re.compile(
            r'(8906019\d{6})'      # EAN (Article Code)
            r'\s+(\d+)'            # Quantity
            r'\s+(\d+\.\d{2})'     # MRP
            r'\s+(\d+\.\d{2})'     # Unit Base Cost (Price)
        )

        matches = pattern.findall(cleaned)

        data = []
        for match in matches:
            if len(match) == 4:
                article_code, qty, _, price = match
            elif len(match) == 3:
                article_code, qty, price = match
            else:
                continue  # Skip bad rows
            data.append({
                'Article Code': article_code,
                'Qty': int(qty),
                'Price': float(price)
            })

        df = pd.DataFrame(data, columns=['Article Code', 'Qty', 'Price'])

        if df.empty:
            logger.info(f"[{self.portal_name}] Extracted {len(df)} rows via regex.")
            return pd.DataFrame(columns=['Article Code', 'Qty', 'Price'])

        # Data Cleaning
        # Remove commas from currency and convert to proper numeric types
        df['Price'] = df['Price'].astype(float) + 1000
        df['Qty'] = df['Qty'].astype(float)

        logger.info(f"[{self.portal_name}] Extracted {len(df)} rows via regex.")

        logger.info("\n" + df.to_string(index=False))
        
        return df

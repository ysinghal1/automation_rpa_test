import re
import pandas as pd
import logging


from base_handler import BaseHandler


logger = logging.getLogger(__name__)

class RelianceHandler(BaseHandler):

    def __init__(self):
        super().__init__()

    @property
    def company_name(self):
        return "Reliance Retail Limited"
    
    @property
    def portal_name(self):
        return "Reliance"
    
    @property
    def reference_sheet(self):
        return "Reliance_Details"


    @property
    def text_end_marker(self):
        return "Terms of payment :"
    
    @property
    def text_start_marker(self) -> str:
        # Items table always follows this line
        return "Signature"
    
    
    def identify(self, full_text: str):
        return 'reliance retail limited' in full_text.lower()
    
    def extract_metadata(self, full_text: str, pdf_path: str):
        """
        Output: (Site code, PO number)
        """
        try:

            # Extract DC code and PO number using regex
            po_site_match = re.search(
                r"PO\s*NO\.?\s*:\s*(\d+).*?Site\s*:\s*([A-Za-z0-9]{4})",
                full_text,
                re.IGNORECASE | re.DOTALL
            )
    
            site_code = po_site_match.group(2)  if po_site_match else ""
            po_num  = po_site_match.group(1)  if po_site_match else ""

            if not site_code:
                logger.warning(f"No Site code found in: {pdf_path}")
                return "", ""

            if not po_num:
                logger.warning(f"No PO number found in: {pdf_path}")
                return "", ""
            
            return site_code, po_num
        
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

        pattern = re.compile(
            r"(?P<ArticleNo>49\d{7})\s+"          # Article No (Start 49, 9 digits)
            r"(?P<EAN>\d{13})\s+"                 # EAN (13 digits)
            r"(?P<Description>.*?)\s+"            # Variable Description
            r"(?P<Quantity>\d+\.\d{3})\s+"        # Quantity (e.g., 30.000)
            r"[A-Za-z]+\s+"                       # UOM (Skip 'EA' or similar)
            r"(?P<BaseCost>[\d,]+\.\d{2})"        # Base Cost (e.g., 3,588.98)
        )

        matches = [m.groupdict() for m in pattern.finditer(full_text)]

        # Convert to DataFrame
        df = pd.DataFrame(matches)

        if df.empty:
            logger.warning(f"[{self.portal_name}] Extracted {len(df)} rows via regex.")
            return pd.DataFrame(columns=['Article Code', 'Qty', 'Price'])

        # Data Cleaning
        # Remove commas from currency and convert to proper numeric types
        df['Price'] = df['BaseCost'].str.replace(',', '', regex=False).astype(float)
        df['Qty'] = df['Quantity'].astype(float)

        df = df.rename(columns = {'ArticleNo': 'Article Code'})[['Article Code', 'Qty', 'Price']]

        logger.info(f"[{self.portal_name}] Extracted {len(df)} rows via regex.")

        logger.info("\n" + df.to_string(index=False))

        return df

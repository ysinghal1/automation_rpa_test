import os
import sys
import shutil
import smtplib
import configparser
import pandas as pd
from typing import List
from datetime import datetime
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.base import MIMEBase
from email import encoders

from logger import setup_logger
from pdf_extractor import extract_data
from erp_runner import upload_to_erp
import logging


logger = logging.getLogger(__name__)


if getattr(sys, 'frozen', False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def load_config():
    """Loads configuration from config.ini in the same directory as the script/executable."""
    config = configparser.ConfigParser()
    config_path = os.path.join(BASE_DIR, "config.ini")
    if not config.read(config_path):
        raise FileNotFoundError(f"config.ini not found at: {config_path}")
    return config


def resolve_path(config: configparser.ConfigParser, section: str, key: str):
    """Returns absolute path — joins BASE_DIR if path is relative."""
    raw_path = config.get(section, key)
    if os.path.isabs(raw_path):
        return raw_path
    return os.path.join(BASE_DIR, raw_path)


def copy_pdf_to_working_dir(drive_path: str, input_dir: str) -> List[str]:
    """
    Copies all PDFs from the shared drive to local input_dir.
    Returns list of copied filenames.
    """
    os.makedirs(input_dir, exist_ok=True)
    copied = []

    if not os.path.exists(drive_path):
        logger.error(f"Shared drive path not accessible: {drive_path}")
        return []

    for filename in os.listdir(drive_path):
        if filename.lower().endswith('.pdf'):
            src = os.path.join(drive_path, filename)
            dst = os.path.join(input_dir, filename)
            try:
                shutil.copy2(src, dst)
                copied.append(filename)
                logger.info(f"Copied from Shared Drive: {filename}")
            except Exception as e:
                logger.error(f"Failed to copy {filename} from shared drive: {e}")
            
    logger.info(f"Copied {len(copied)} PDF(s) from shared drive")
    return copied


def cleanup_input(input_dir: str) -> None:
    """Deletes all PDFs from local input folder after processing."""
    for filename in os.listdir(input_dir):
        if filename.lower().endswith(".pdf"):
            try:
                os.remove(os.path.join(input_dir, filename))
                logger.debug(f"Deleted from input: {filename}")
            except Exception as e:
                logger.warning(f"Could not delete {filename} from input: {e}")

    logger.info("Input directory cleaned up")


# ─────────────────────────────────────────────────────────────────────────────



def mail_erp_error(config: configparser.ConfigParser, excel_path: str) -> None:
    """
    Send the ERP error workbook as an email attachment.
    Only runs if [email] enabled = yes in config.ini.
    """

    if not config.getboolean("email", "enabled", fallback=False):
        logger.warning("Email not configured — ERP error Excel NOT mailed. Check output manually.")
        return

    try:
        smtp_server = config.get("email", "smtp_server")
        smtp_port   = config.getint("email", "smtp_port")
        sender      = config.get("email", "sender")
        password    = config.get("email", "password")
        recipients  = [r.strip() for r in config.get("email", "recipients").split(",")]

        now     = datetime.now().strftime("%Y-%m-%d %H:%M")
        subject = f"[PO Pipeline] ERP Upload Errors — {now}"
        body    = (
            f"The ERP session completed at {now} but the output workbook contains error rows.\n\n"
            f"The error report is attached. Please review and take action.\n\n"
            f"Server: {os.environ.get('COMPUTERNAME', 'unknown')}"
        )

        msg            = MIMEMultipart()
        msg["From"]    = sender
        msg["To"]      = ", ".join(recipients)
        msg["Subject"] = subject
        msg.attach(MIMEText(body, "plain"))

        with open(excel_path, "rb") as f:
            part = MIMEBase("application", "octet-stream")
            part.set_payload(f.read())
        encoders.encode_base64(part)
        part.add_header(
            "Content-Disposition",
            f"attachment; filename={os.path.basename(excel_path)}",
        )
        msg.attach(part)

        # ADDED
        use_auth = config.getboolean("email", "use_auth", fallback=True)

        with smtplib.SMTP(smtp_server, smtp_port, timeout=15) as server:
            server.ehlo()
            server.starttls()

            if use_auth:
                server.login(sender, password)

            server.sendmail(sender, recipients, msg.as_string())

        logger.info(f"ERP error report mailed to: {', '.join(recipients)}")

    except Exception as e:
        logger.error(f"Failed to mail ERP error report: {e}", exc_info=True)


def run() -> None:
    
    start_time = datetime.now()

    config = load_config()

    shared_drive_path = config.get('paths', 'shared_drive_path')
    input_dir         = resolve_path(config, 'paths', 'input_dir')
    output_csv        = resolve_path(config, 'paths', 'output_csv')
    ref_path          = resolve_path(config, 'paths', 'reference_xlsx')
    excel_output_path = resolve_path(config, 'paths', 'excel_output_path')
    upload_in_erp     = config.getboolean('erp', 'upload_in_erp')

    if not os.path.exists(shared_drive_path):
        logger.error(f"Shared drive path does not exist: {shared_drive_path}")
        return

    # ERP config
    bw_exe   = config.get("erp", "bw_exe")
    bwc_file = config.get("erp", "bwc_file")
    session  = config.get("erp", "session")

    # ─────────────────────────────────────────────────────────────────────────

    os.makedirs(input_dir, exist_ok=True)
    os.makedirs(os.path.dirname(output_csv), exist_ok=True)

    logger.info(f"Shared drive path: {shared_drive_path}")
    logger.info(f"Input directory:   {input_dir}")
    logger.info(f"Output directory:  {os.path.dirname(output_csv)}")
    
    cleanup_input(input_dir)

    # ── Step 1: Copy PDFs from shared drive ─────────────────────────────────
    logger.info("=" * 60)
    logger.info(f"Pipeline started at {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    logger.info("=" * 60)

    copy_pdf_to_working_dir(shared_drive_path, input_dir)

    pdf_files = [
        f for f in os.listdir(input_dir) 
        if f.lower().endswith('.pdf') and os.path.isfile(os.path.join(input_dir, f))
    ]

    if not pdf_files:
        logger.info("No PDF files found to process. Exiting.")
        return

    logger.info(f"Found {len(pdf_files)} PDF(s) to process")

    # ── Step 2: Process each PDF ─────────────────────────────────────────────
    all_results = []
    stats = {"success": 0, "skipped": 0, "failed": 0}

    for pdf_file in pdf_files:
        pdf_path = os.path.join(input_dir, pdf_file)
        logger.info(f"Processing: {pdf_file}")

        try:
            # Stage 1: Extract data using pdf_extractor
            dc_code, po_num, extracted_table, handler = extract_data(pdf_path)
            
            if not dc_code or not po_num or extracted_table.empty:
                logger.warning(f"Skipping {pdf_file}: could not extract DC code or table or po_num")
                stats["skipped"] += 1
                continue

            if handler is None:
                logger.warning(f"Skipping {pdf_file}: could not match to any known company")
                stats["skipped"] += 1
                continue
            
            logger.info(f"Extracted DC Code: {dc_code}, PO Number: {po_num} from {pdf_file}")

            # Stage 2: Preprocess
            preprocessed_df = handler.preprocess(extracted_table, po_num, dc_code, ref_path)
            
            if preprocessed_df is None or preprocessed_df.empty:
                logger.warning(f"Skipping {pdf_file}: no valid items after preprocessing")
                stats["skipped"] += 1
                continue

            logger.info(f"Preprocessed data for {pdf_file}")
            
            all_results.append({"filename": pdf_file, "df": preprocessed_df})
            logger.info(f"{pdf_file} — ready for upload ({len(preprocessed_df)} row(s))")

        except Exception as e:
            logger.error(f"Unexpected error processing {pdf_file}: {e}", exc_info=True)
            stats["failed"] += 1

    # ── Step 3: Upload all good PDFs in one single DB transaction ───────────
    if not all_results:
        logger.warning("No valid PDFs to upload. Exiting.")
        logger.info(f"Summary — Skipped: {stats['skipped']} | Failed: {stats['failed']}")
        return
    
    logger.info(f"{len(all_results)} PDF(s) passed all checks — uploading to ERP Session...")
    
    final_df = pd.concat([item['df'] for item in all_results], ignore_index=True)
    # Remove rows with missing KENT SKU_x as these are essential for ERP upload
    final_df = final_df.dropna(subset=['KENT SKU_x'])
    final_df.to_csv(output_csv, index=False)
    logger.info(f"Output CSV saved: {output_csv} ({len(final_df)} total rows)")

    if upload_in_erp:
        erp_ok, error_excel = upload_to_erp(bw_exe, bwc_file, session, output_csv, excel_output_path)

        if erp_ok:
            stats["success"] = len(all_results)
            logger.info("ERP session completed.")

            # ── Mail error report if ERP flagged row-level errors ─────────────
            if error_excel:
                logger.warning("ERP reported row-level errors — mailing error report.")
                mail_erp_error(config, error_excel)
            else:
                logger.info("All rows accepted by ERP — no errors.")

            # ── Step 4: Cleanup local input folder ───────────────────────────
            if config.getboolean("pipeline", "delete_local_input_after_processing"):
                cleanup_input(input_dir)
                logger.info("Local input folder cleared")

            # ── Step 5: Optionally delete from shared drive ──────────────────
            if config.getboolean("pipeline", "delete_from_shared_drive_after_copy"):
                for item in all_results:
                    pdf_file = item["filename"]
                    drive_file_path = os.path.join(shared_drive_path, pdf_file)
                    if os.path.exists(drive_file_path):
                        try:
                            os.remove(drive_file_path)
                            logger.info(f"Deleted from shared drive: {pdf_file}")
                        except Exception as e:
                            logger.error(f"Failed to delete from shared drive: {pdf_file} — {e}")

        else:
            logger.error("ERP upload failed — no rows were committed.")
            stats["failed"] += len(all_results)

    else:
        logger.info("Skipping ERP upload as per configuration.")

    # ── Summary ──────────────────────────────────────────────────────────────
    logger.info("=" * 60)
    logger.info(
        f"Pipeline finished — "
        f"Total PDFs processed: {len(all_results)} | "
        f"Uploaded: {stats['success']} | "
        f"Skipped: {stats['skipped']} | "
        f"Failed: {stats['failed']}"
    )
    logger.info("=" * 60)
    logger.info(f"Pipeline runtime: {datetime.now() - start_time}")


if __name__ == "__main__":
    config = load_config()
    log_file = resolve_path(config, "paths", "log_file")
    setup_logger(log_file)

    logger.info("--- Pipeline Session Started ---")
    run()
    logger.info("--- Pipeline Session Finished ---")
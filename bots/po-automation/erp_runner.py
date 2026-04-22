import os
import time
import subprocess
import logging


logger = logging.getLogger(__name__)



ERP_POST_RUN_DELAY = 15


def upload_to_erp(bw_exe: str, bwc_file: str, session: str, csv_path: str, excel_output_path: str) -> tuple:
    """
    Run the Infor BW ERP session via subprocess.
 
    The session only writes an Excel file when there are upload errors,
    so the existence of that file is the error signal.
 
    Returns:
        (True,  None)              - clean success, no errors
        (True,  excel_output_path) - session ran but produced an error report -> caller should mail it
        (False, None)              - hard failure (missing files, timeout, crash)
    """

    if not all(os.path.exists(f) for f in [bw_exe, bwc_file, csv_path]):
        logger.error("Required files (BW EXE, BWC, or CSV) are missing.")
        return False, None

    if os.path.exists(excel_output_path):
        try:
            os.remove(excel_output_path)
            logger.info(f"Deleted leftover report from previous run: {excel_output_path}")
        except Exception as e:
            logger.error(f"Could not delete old Excel (is it open?): {e}")
            return False, None

    command = [
        bw_exe, 
        bwc_file,
        "-nodebug",
        "--", 
        session, 
        csv_path, 
        excel_output_path
    ]

    logger.info(f"Starting ERP session: {session}")
    logger.debug(f"Command: {' '.join(command)}")

    try:
        subprocess.run(
            command,
            check=True,
            timeout=150
        )

        logger.info(f"ERP session exited — waiting {ERP_POST_RUN_DELAY}s for file system to settle...")
        time.sleep(ERP_POST_RUN_DELAY) 

        if os.path.exists(excel_output_path):
            logger.warning("ERP session produced an error report.")
            return True, excel_output_path   # caller must mail this
        
        logger.info("ERP session completed — no error report generated, all rows accepted.")
        return True, None
 
    except subprocess.TimeoutExpired:
        logger.error("ERP session timed out after 150s.")
        return False, None
    except subprocess.CalledProcessError as e:
        logger.error(f"ERP failed with exit code {e.returncode}")
        return False, None
    except Exception as e:
        logger.error(f"Unexpected error: {e}", exc_info=True)
        return False, None
    


if __name__ == "__main__":
    bw_exe    = r"C:\Program Files (x86)\Infor\BW\ERPLN\bin\bw.exe"
    bwc_file  = r"C:\Users\ysinghal1\AppData\Local\Infor\BW\ERPLN\config\Test.bwc"
    session   = r"whkro2120m000"
    upload_to_erp(
        bw_exe=bw_exe,
        bwc_file=bwc_file,
        session=session,
        # csv_path=r"C:\Users\ysinghal1\Projects\Croma_new\output\output.csv",
        csv_path=r"C:\Users\ysinghal1\Projects\Croma_new\output\msl_data.csv",
        excel_output_path=r"C:\Users\ysinghal1\Projects\Croma_new\output\output.xlsx"
    )
#!/usr/bin/env python3
"""
Shared utilities for all automations:
- Standardized logging setup
- HTML output writer for mailer-ready summary tables
"""
import os
import sys
import logging
from datetime import datetime

# ─── Constants ───────────────────────────────────────────────────────────────
OUTPUT_FILENAME = "output.txt"
LOG_FORMAT = "%(asctime)s | %(levelname)-5s | %(name)s | %(message)s"
LOG_DATEFMT = "%Y-%m-%d %H:%M:%S"


# ─── Logger Setup ────────────────────────────────────────────────────────────


def setup_logger(name, base_dir=None, log_prefix="run", log_to_file=True):
    """
    Configure a standardized logger with console + optional file output.

    Args:
        name:        Logger name (typically __name__ or automation name)
        base_dir:    Root directory of the automation (for log file placement).
                     Defaults to caller's directory.
        log_prefix:  Prefix for the log filename (e.g. 'pipeline', 'run')
        log_to_file: Whether to also write logs to a file

    Returns:
        Configured logger instance
    """
    if base_dir is None:
        # Default to the directory of the calling script
        import inspect

        caller_file = inspect.stack()[1].filename
        base_dir = os.path.dirname(os.path.abspath(caller_file))

    log_dir = os.path.join(base_dir, "logs")
    os.makedirs(log_dir, exist_ok=True)

    logger = logging.getLogger(name)
    logger.setLevel(logging.INFO)

    # Avoid adding duplicate handlers on repeated calls
    if logger.handlers:
        return logger

    formatter = logging.Formatter(LOG_FORMAT, datefmt=LOG_DATEFMT)

    # Console handler
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(formatter)
    logger.addHandler(console)

    # File handler
    if log_to_file:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        log_file = os.path.join(log_dir, f"{log_prefix}_{timestamp}.log")
        file_handler = logging.FileHandler(log_file)
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)

    return logger


# ─── HTML Output Writer ─────────────────────────────────────────────────────


def _output_path(base_dir):
    return os.path.join(base_dir, OUTPUT_FILENAME)


def reset_output(base_dir):
    """
    Delete output.txt if it exists. Call this at the START of every automation.
    """
    path = _output_path(base_dir)
    if os.path.exists(path):
        os.remove(path)


def write_output_header(base_dir, automation_name):
    """
    Write the HTML table header row into output.txt.
    Called once after reset_output().
    """
    path = _output_path(base_dir)
    with open(path, "a") as f:
        f.write(
            f'<table border="1" cellpadding="6" cellspacing="0" '
            f'style="border-collapse:collapse; font-family:Arial, sans-serif; font-size:13px;">\n'
        )
        f.write(
            f'<tr style="background-color:#004080; color:#ffffff;">'
            f'<th colspan="4">{automation_name} &mdash; {datetime.now().strftime("%Y-%m-%d %H:%M")}</th></tr>\n'
        )
        f.write(
            '<tr style="background-color:#e6e6e6;">'
            "<th>Operation</th>"
            "<th>Result / Count</th>"
            "<th>Status</th>"
            "<th>Remarks</th></tr>\n"
        )


def write_output_row(base_dir, operation, result, status="OK", remarks=""):
    """
    Append one HTML table row to output.txt.

    Args:
        base_dir:   Root directory of the automation
        operation:  What was done (e.g. "Emails Fetched")
        result:     Count or value (e.g. 42, "15 / 20", "N/A")
        status:     OK | FAIL | WARN | SKIP
        remarks:    Optional extra info
    """
    color_map = {
        "OK": "#d4edda",
        "FAIL": "#f8d7da",
        "WARN": "#fff3cd",
        "SKIP": "#d6d8db",
    }
    bg = color_map.get(status, "#ffffff")
    path = _output_path(base_dir)
    with open(path, "a") as f:
        f.write(
            f'<tr style="background-color:{bg};">'
            f"<td>{operation}</td>"
            f"<td>{result}</td>"
            f"<td>{status}</td>"
            f"<td>{remarks}</td></tr>\n"
        )


def write_output_footer(base_dir):
    """
    Close the HTML table. Call this at the END of the automation.
    """
    path = _output_path(base_dir)
    with open(path, "a") as f:
        f.write("</table>\n<br>\n")


# ─── Convenience: init + cleanup in one call ─────────────────────────────────


def init_automation(name, base_dir=None, log_prefix="run", log_to_file=True):
    """
    One-call setup: creates logger, resets output.txt, writes table header.

    Args:
        name:        Automation name (used for logger and HTML header)
        base_dir:    Root directory. Defaults to caller's directory.
        log_prefix:  Log file prefix
        log_to_file: Write logs to file

    Returns:
        (logger, base_dir) tuple
    """
    if base_dir is None:
        import inspect

        caller_file = inspect.stack()[1].filename
        base_dir = os.path.dirname(os.path.abspath(caller_file))

    logger = setup_logger(
        name, base_dir=base_dir, log_prefix=log_prefix, log_to_file=log_to_file
    )
    reset_output(base_dir)
    write_output_header(base_dir, name)
    logger.info(f"=== {name} started ===")
    return logger, base_dir


def finish_automation(base_dir, logger, name):
    """
    Finalize: close HTML table and log completion.
    """
    write_output_footer(base_dir)
    logger.info(f"=== {name} finished ===")

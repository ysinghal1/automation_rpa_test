"""
run_pipeline.py — Wrapper for pdf-po-sync pipeline.

Responsibilities:
  1. Lock file  — prevents overlapping runs
  2. Pre-flight — shared drive accessibility check
  3. Watchdog   — hard timeout on main.py subprocess
  4. Email      — immediate alert on failure, daily summary at configured hour
  5. Runs log   — one-line audit entry per run, auto-purge entries > 90 days

Task Scheduler points here. main.py is never called directly by the scheduler.
"""

import os
import sys
import time
import smtplib
import logging
import datetime
import textwrap
import configparser
import subprocess
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from logging.handlers import RotatingFileHandler

# ── Bootstrap: resolve BASE_DIR identically to main.py ──────────────────────

if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# ── Minimal logger for the wrapper itself (separate from pipeline.log) ───────

_wrapper_log_path = os.path.join(BASE_DIR, "logs", "wrapper.log")
os.makedirs(os.path.dirname(_wrapper_log_path), exist_ok=True)

_handler = RotatingFileHandler(
    _wrapper_log_path, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
)
_handler.setFormatter(logging.Formatter("%(asctime)s | %(levelname)-8s | %(message)s"))

log = logging.getLogger("wrapper")
log.setLevel(logging.DEBUG)
log.addHandler(_handler)
log.addHandler(logging.StreamHandler(sys.stdout))


# ════════════════════════════════════════════════════════════════════════════
# Config
# ════════════════════════════════════════════════════════════════════════════

def load_config() -> configparser.ConfigParser:
    config = configparser.ConfigParser()
    path = os.path.join(BASE_DIR, "config.ini")
    if not config.read(path):
        raise FileNotFoundError(f"config.ini not found at: {path}")
    return config


def resolve(config, section, key) -> str:
    raw = config.get(section, key)
    return raw if os.path.isabs(raw) else os.path.join(BASE_DIR, raw)


# ════════════════════════════════════════════════════════════════════════════
# Lock file — prevent double runs
# ════════════════════════════════════════════════════════════════════════════

class PipelineLock:
    """
    Creates a lock file on entry, removes it on exit.
    If a fresh lock already exists, raises RuntimeError so the scheduler
    run exits immediately without doing anything.
    A lock older than 2 hours is considered stale and is removed.
    """

    def __init__(self, lock_path: str):
        self.lock_path = lock_path

    def __enter__(self):
        if os.path.exists(self.lock_path):
            age = time.time() - os.path.getmtime(self.lock_path)
            if age > 7200:
                log.warning(f"Stale lock file ({age/60:.0f} min old) — removing and continuing.")
                os.remove(self.lock_path)
            else:
                raise RuntimeError(
                    f"Pipeline already running (lock age: {age/60:.0f} min). Skipping."
                )
        os.makedirs(os.path.dirname(self.lock_path), exist_ok=True)
        with open(self.lock_path, "w") as f:
            f.write(str(os.getpid()))
        log.debug(f"Lock acquired: {self.lock_path}")
        return self

    def __exit__(self, *_):
        if os.path.exists(self.lock_path):
            os.remove(self.lock_path)
            log.debug("Lock released.")


# ════════════════════════════════════════════════════════════════════════════
# Pre-flight checks
# ════════════════════════════════════════════════════════════════════════════

def check_shared_drive(drive_path: str) -> bool:
    try:
        accessible = os.path.exists(drive_path) and os.path.isdir(drive_path)
        if not accessible:
            log.error(f"Shared drive not accessible: {drive_path}")
        return accessible
    except Exception as e:
        log.error(f"Shared drive check failed: {e}")
        return False


def count_pending_pdfs(drive_path: str) -> int:
    try:
        return sum(1 for f in os.listdir(drive_path) if f.lower().endswith(".pdf"))
    except Exception:
        return 0


# ════════════════════════════════════════════════════════════════════════════
# Pipeline runner with hard timeout (watchdog)
# ════════════════════════════════════════════════════════════════════════════

def run_pipeline_subprocess(timeout_seconds: int) -> tuple:
    """
    Run main.py as a subprocess with a hard timeout.
    Returns (success: bool, message: str)
    """
    main_py = os.path.join(BASE_DIR, "main.py")
    cmd = [sys.executable, main_py]

    log.info(f"Launching pipeline: {' '.join(cmd)}")
    log.info(f"Hard timeout: {timeout_seconds}s ({timeout_seconds // 60} min)")

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=BASE_DIR,
        )

        try:
            stdout, _ = proc.communicate(timeout=timeout_seconds)
            exit_code = proc.returncode

            if exit_code == 0:
                log.info("Pipeline finished successfully (exit code 0).")
                return True, "Pipeline completed successfully."
            else:
                log.error(f"Pipeline exited with code {exit_code}.")
                tail = "\n".join(stdout.splitlines()[-30:]) if stdout else "(no output)"
                return False, f"Pipeline exited with code {exit_code}.\n\nLast output:\n{tail}"

        except subprocess.TimeoutExpired:
            log.error(f"Pipeline exceeded {timeout_seconds}s timeout — killing process.")
            _kill_process_tree(proc.pid)
            return False, (
                f"Pipeline killed after {timeout_seconds}s timeout.\n"
                "Check pipeline.log for the last successful step."
            )

    except Exception as e:
        log.error(f"Failed to launch pipeline subprocess: {e}", exc_info=True)
        return False, f"Subprocess launch failed: {e}"


def _kill_process_tree(pid: int) -> None:
    try:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)
        log.debug(f"Killed process tree for PID {pid}.")
    except Exception as e:
        log.warning(f"Could not kill PID {pid}: {e}")


# ════════════════════════════════════════════════════════════════════════════
# Email
# ════════════════════════════════════════════════════════════════════════════

def _send_email(config: configparser.ConfigParser, subject: str, body: str) -> None:
    if not config.getboolean("email", "enabled", fallback=False):
        return
    try:
        smtp_server = config.get("email", "smtp_server")
        smtp_port   = config.getint("email", "smtp_port")
        sender      = config.get("email", "sender")
        password    = config.get("email", "password")
        recipients  = [r.strip() for r in config.get("email", "recipients").split(",")]

        msg            = MIMEMultipart()
        msg["From"]    = sender
        msg["To"]      = ", ".join(recipients)
        msg["Subject"] = subject
        msg.attach(MIMEText(body, "plain"))

        with smtplib.SMTP(smtp_server, smtp_port, timeout=15) as server:
            server.ehlo()
            server.starttls()
            # server.login(sender, password)
            server.sendmail(sender, recipients, msg.as_string())

        log.info(f"Email sent: {subject}")
    except Exception as e:
        log.warning(f"Email send failed (non-critical): {e}")


def send_failure_alert(config, reason: str, pdf_count: int) -> None:
    now     = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    subject = f"[PO Pipeline] FAILED — {now}"
    body    = textwrap.dedent(f"""
        Pipeline run FAILED at {now}

        PDFs in inbox at time of failure: {pdf_count}

        Reason:
        {reason}

        Action needed:
        - Check logs\\pipeline.log for detailed trace
        - Check logs\\wrapper.log for wrapper errors

        Server: {os.environ.get('COMPUTERNAME', 'unknown')}
    """).strip()
    _send_email(config, subject, body)


def send_daily_summary(config, runs_log_path: str) -> None:
    today      = datetime.date.today().isoformat()
    today_runs = []

    if os.path.exists(runs_log_path):
        with open(runs_log_path, "r", encoding="utf-8") as f:
            today_runs = [line for line in f if line.startswith(today)]

    total   = len(today_runs)
    success = sum(1 for r in today_runs if "SUCCESS" in r)
    failed  = sum(1 for r in today_runs if "FAILED"  in r)
    skipped = sum(1 for r in today_runs if "SKIPPED" in r)

    subject = f"[PO Pipeline] Daily Summary — {today} ({success}/{total} runs OK)"
    body    = textwrap.dedent(f"""
        Daily Pipeline Summary — {today}

        Total runs : {total}
        Successful : {success}
        Failed     : {failed}
        Skipped    : {skipped}

        --- Today's run log ---
        {chr(10).join(today_runs) if today_runs else 'No runs recorded today.'}

        Full details: logs\\pipeline.log
    """).strip()
    _send_email(config, subject, body)


# ════════════════════════════════════════════════════════════════════════════
# Runs log — one line per run, auto-purge > 90 days
# ════════════════════════════════════════════════════════════════════════════

def append_run_log(runs_log_path: str, status: str, pdf_count: int, duration_sec: float, note: str = "") -> None:
    os.makedirs(os.path.dirname(runs_log_path), exist_ok=True)
    line = (
        f"{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | "
        f"{status:<8} | "
        f"PDFs: {pdf_count} | "
        f"Duration: {duration_sec:.0f}s"
        + (f" | {note}" if note else "")
        + "\n"
    )
    with open(runs_log_path, "a", encoding="utf-8") as f:
        f.write(line)


def purge_old_run_logs(runs_log_path: str, keep_days: int = 90) -> None:
    if not os.path.exists(runs_log_path):
        return
    cutoff = datetime.date.today() - datetime.timedelta(days=keep_days)
    try:
        with open(runs_log_path, "r", encoding="utf-8") as f:
            lines = f.readlines()
        kept = []
        for line in lines:
            try:
                date_str = line.split(" | ")[0].strip()[:10]
                if datetime.date.fromisoformat(date_str) >= cutoff:
                    kept.append(line)
            except Exception:
                kept.append(line)
        with open(runs_log_path, "w", encoding="utf-8") as f:
            f.writelines(kept)
        removed = len(lines) - len(kept)
        if removed:
            log.debug(f"Purged {removed} run log entries older than {keep_days} days.")
    except Exception as e:
        log.warning(f"Could not purge runs.log: {e}")


# ════════════════════════════════════════════════════════════════════════════
# Main orchestration
# ════════════════════════════════════════════════════════════════════════════

def main() -> None:
    start_time = time.time()

    try:
        config = load_config()
    except FileNotFoundError as e:
        log.critical(str(e))
        sys.exit(1)

    # Paths & settings
    lock_path      = os.path.join(BASE_DIR, "logs", "pipeline.lock")
    runs_log_path  = os.path.join(BASE_DIR, "logs", "runs.log")
    drive_path     = config.get("paths", "shared_drive_path")
    timeout_sec    = config.getint("pipeline", "run_timeout_minutes", fallback=20) * 60
    summary_hour   = config.getint("email", "daily_summary_hour", fallback=18)

    purge_old_run_logs(runs_log_path, keep_days=90)

    log.info("=" * 60)
    log.info(f"Wrapper started at {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    log.info("=" * 60)

    # ── Lock ─────────────────────────────────────────────────────────────────
    try:
        lock = PipelineLock(lock_path)
        lock.__enter__()
    except RuntimeError as e:
        log.warning(str(e))
        append_run_log(runs_log_path, "SKIPPED", 0, 0, "Already running")
        return

    pdf_count = 0
    note      = ""

    try:
        # ── Pre-flight: shared drive ──────────────────────────────────────────
        if not check_shared_drive(drive_path):
            note = "Shared drive unreachable"
            log.error(f"Aborting: {note}")
            send_failure_alert(config, note, 0)
            append_run_log(runs_log_path, "FAILED", 0, time.time() - start_time, note)
            return

        pdf_count = count_pending_pdfs(drive_path)
        log.info(f"PDFs waiting in inbox: {pdf_count}")

        if pdf_count == 0:
            log.info("No PDFs in inbox — skipping this run.")
            append_run_log(runs_log_path, "SKIPPED", 0, time.time() - start_time, "Empty inbox")
            if datetime.datetime.now().hour == summary_hour:
                send_daily_summary(config, runs_log_path)
            return

        # ── Run pipeline ──────────────────────────────────────────────────────
        success, message = run_pipeline_subprocess(timeout_sec)
        duration = time.time() - start_time

        if success:
            log.info(f"Run completed in {duration:.0f}s.")
            append_run_log(runs_log_path, "SUCCESS", pdf_count, duration)
        else:
            note = message.splitlines()[0]
            log.error(f"Run failed: {note}")
            send_failure_alert(config, message, pdf_count)
            append_run_log(runs_log_path, "FAILED", pdf_count, duration, note)

    finally:
        lock.__exit__(None, None, None)

        if datetime.datetime.now().hour == summary_hour:
            send_daily_summary(config, runs_log_path)

        log.info(f"Wrapper finished. Total wall time: {time.time() - start_time:.0f}s")
        log.info("=" * 60)


if __name__ == "__main__":
    main()
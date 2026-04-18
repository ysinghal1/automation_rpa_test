"""
run_pipeline.py — Robust wrapper for pdf-po-sync pipeline.

Responsibilities:
  1. Lock file  — prevents overlapping runs
  2. Pre-flight — shared drive + Ollama health checks
  3. Ollama     — start before run, verify ready, kill after run (saves RAM)
  4. Watchdog   — hard timeout on main.py subprocess
  5. Email      — immediate alert on failure, daily summary at configured hour
  6. Runs log   — one-line audit entry per run, auto-purge entries > 90 days

Task Scheduler points here. main.py is never called directly by the scheduler.
"""

import os
import sys
import time
import signal
import smtplib
import logging
import requests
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
log.addHandler(logging.StreamHandler(sys.stdout))  # also print to console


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
    If lock already exists: logs a warning and raises RuntimeError
    so the scheduler run exits immediately without doing anything.
    """

    def __init__(self, lock_path: str):
        self.lock_path = lock_path

    def __enter__(self):
        if os.path.exists(self.lock_path):
            # Check if the lock is stale (> 2 hours old — something went very wrong)
            age = time.time() - os.path.getmtime(self.lock_path)
            if age > 7200:
                log.warning(f"Stale lock file found ({age/60:.0f} min old) — removing and continuing.")
                os.remove(self.lock_path)
            else:
                raise RuntimeError(
                    f"Pipeline is already running (lock age: {age/60:.0f} min). Skipping this run."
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
    """Returns True if the shared drive path is reachable and readable."""
    try:
        accessible = os.path.exists(drive_path) and os.path.isdir(drive_path)
        if not accessible:
            log.error(f"Shared drive not accessible: {drive_path}")
        return accessible
    except Exception as e:
        log.error(f"Shared drive check failed: {e}")
        return False


def count_pending_pdfs(drive_path: str) -> int:
    """Returns number of PDFs waiting in the shared drive inbox."""
    try:
        return sum(
            1 for f in os.listdir(drive_path)
            if f.lower().endswith(".pdf")
        )
    except Exception:
        return 0


# ════════════════════════════════════════════════════════════════════════════
# Ollama lifecycle
# ════════════════════════════════════════════════════════════════════════════

def is_ollama_running(base_url: str) -> bool:
    """Ping Ollama /api/tags — returns True if server is up and responsive."""
    try:
        r = requests.get(f"{base_url}/api/tags", timeout=5)
        return r.status_code == 200
    except Exception:
        return False


def start_ollama(base_url: str, startup_wait: int) -> bool:
    """
    Launch 'ollama serve' as a background process and wait until it responds
    or until startup_wait seconds elapse.

    Returns True if Ollama is ready, False if it timed out.
    """
    if is_ollama_running(base_url):
        log.info("Ollama already running — skipping start.")
        return True

    log.info("Starting Ollama...")
    try:
        # CREATE_NEW_PROCESS_GROUP allows us to kill the whole process tree later
        subprocess.Popen(
            ["ollama", "serve"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,  # Windows only
        )
    except FileNotFoundError:
        log.error("'ollama' executable not found. Is Ollama installed and on PATH?")
        return False
    except Exception as e:
        log.error(f"Failed to launch Ollama: {e}")
        return False

    # Poll until ready
    deadline = time.time() + startup_wait
    while time.time() < deadline:
        if is_ollama_running(base_url):
            log.info(f"Ollama is ready (took {startup_wait - (deadline - time.time()):.0f}s).")
            return True
        time.sleep(3)

    log.error(f"Ollama did not become ready within {startup_wait}s.")
    return False


def stop_ollama() -> None:
    """
    Gracefully stop the Ollama server process on Windows.
    Uses taskkill so the entire process tree is terminated.
    """
    try:
        result = subprocess.run(
            ["taskkill", "/F", "/IM", "ollama.exe", "/T"],
            capture_output=True, text=True
        )
        if result.returncode == 0:
            log.info("Ollama stopped successfully.")
        else:
            # returncode 128 = process not found — that's fine
            log.debug(f"taskkill output: {result.stdout.strip() or result.stderr.strip()}")
    except Exception as e:
        log.warning(f"Could not stop Ollama: {e}")


# ════════════════════════════════════════════════════════════════════════════
# Pipeline runner with hard timeout (watchdog)
# ════════════════════════════════════════════════════════════════════════════

def run_pipeline_subprocess(timeout_seconds: int) -> tuple[bool, str]:
    """
    Run main.py as a subprocess with a hard timeout.

    Returns:
        (success: bool, message: str)
    """
    main_py = os.path.join(BASE_DIR, "main.py")
    cmd = [sys.executable, main_py]

    log.info(f"Launching pipeline: {' '.join(cmd)}")
    log.info(f"Hard timeout: {timeout_seconds}s ({timeout_seconds//60} min)")

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,       # merge stderr into stdout
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=BASE_DIR,
        )

        try:
            stdout, _ = proc.communicate(timeout=timeout_seconds)
            exit_code = proc.returncode

            if exit_code == 0:
                log.info(f"Pipeline finished successfully (exit code 0).")
                return True, "Pipeline completed successfully."
            else:
                log.error(f"Pipeline exited with code {exit_code}.")
                # Last 30 lines of output for context
                tail = "\n".join(stdout.splitlines()[-30:]) if stdout else "(no output)"
                return False, f"Pipeline exited with code {exit_code}.\n\nLast output:\n{tail}"

        except subprocess.TimeoutExpired:
            log.error(f"Pipeline exceeded {timeout_seconds}s timeout — killing process tree.")
            _kill_process_tree(proc.pid)
            return False, (
                f"Pipeline killed after {timeout_seconds}s timeout.\n"
                "Possible cause: Ollama hung mid-extraction.\n"
                "Check pipeline.log for the last successful step."
            )

    except Exception as e:
        log.error(f"Failed to launch pipeline subprocess: {e}", exc_info=True)
        return False, f"Subprocess launch failed: {e}"


def _kill_process_tree(pid: int) -> None:
    """Kill a process and all its children on Windows."""
    try:
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(pid)],
            capture_output=True
        )
        log.debug(f"Killed process tree for PID {pid}.")
    except Exception as e:
        log.warning(f"Could not kill PID {pid}: {e}")


# ════════════════════════════════════════════════════════════════════════════
# Email
# ════════════════════════════════════════════════════════════════════════════

def _send_email(config: configparser.ConfigParser, subject: str, body: str) -> None:
    """Send a plain-text email via SMTP. Silently logs on failure."""
    if not config.getboolean("email", "enabled", fallback=False):
        return

    try:
        smtp_server = config.get("email", "smtp_server")
        smtp_port   = config.getint("email", "smtp_port")
        sender      = config.get("email", "sender")
        password    = config.get("email", "password")
        recipients  = [r.strip() for r in config.get("email", "recipients").split(",")]

        msg = MIMEMultipart()
        msg["From"]    = sender
        msg["To"]      = ", ".join(recipients)
        msg["Subject"] = subject
        msg.attach(MIMEText(body, "plain"))

        with smtplib.SMTP(smtp_server, smtp_port, timeout=15) as server:
            server.ehlo()
            server.starttls()
            server.login(sender, password)
            server.sendmail(sender, recipients, msg.as_string())

        log.info(f"Email sent: {subject}")

    except Exception as e:
        log.warning(f"Email send failed (non-critical): {e}")


def send_failure_alert(config, reason: str, pdf_count: int) -> None:
    """Immediate email when pipeline fails or times out."""
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    subject = f"[PO Pipeline] ❌ FAILED — {now}"
    body = textwrap.dedent(f"""
        Pipeline run FAILED at {now}

        PDFs in inbox at time of failure: {pdf_count}

        Reason:
        {reason}

        Action needed:
        - Check logs\\pipeline.log for detailed trace
        - Check logs\\wrapper.log for wrapper errors
        - If Ollama hung: it has been killed automatically; next run will restart it

        Server: {os.environ.get('COMPUTERNAME', 'unknown')}
    """).strip()
    _send_email(config, subject, body)


def send_daily_summary(config, runs_log_path: str) -> None:
    """
    Send a summary of today's runs.
    Called at the evening run if daily_summary_hour matches current hour.
    """
    today = datetime.date.today().isoformat()
    today_runs = []

    if os.path.exists(runs_log_path):
        with open(runs_log_path, "r", encoding="utf-8") as f:
            today_runs = [line for line in f if line.startswith(today)]

    total   = len(today_runs)
    success = sum(1 for r in today_runs if "SUCCESS" in r)
    failed  = sum(1 for r in today_runs if "FAILED"  in r)
    skipped = sum(1 for r in today_runs if "SKIPPED" in r)

    subject = f"[PO Pipeline] Daily Summary — {today} ({success}/{total} runs OK)"
    body = textwrap.dedent(f"""
        Daily Pipeline Summary — {today}

        Total runs   : {total}
        Successful   : {success}
        Failed       : {failed}
        Skipped (no PDFs or already running): {skipped}

        --- Today's run log ---
        {chr(10).join(today_runs) if today_runs else 'No runs recorded today.'}

        Full details: logs\\pipeline.log
    """).strip()
    _send_email(config, subject, body)


# ════════════════════════════════════════════════════════════════════════════
# Runs log — one line per run, auto-purge > 90 days
# ════════════════════════════════════════════════════════════════════════════

def append_run_log(runs_log_path: str, status: str, pdf_count: int, duration_sec: float, note: str = "") -> None:
    """
    Append one audit line to runs.log.
    Format: 2025-04-14 09:00:12 | SUCCESS | PDFs: 3 | Duration: 47s | note
    """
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
    """Remove lines older than keep_days from runs.log. Runs silently."""
    if not os.path.exists(runs_log_path):
        return
    cutoff = datetime.date.today() - datetime.timedelta(days=keep_days)
    try:
        with open(runs_log_path, "r", encoding="utf-8") as f:
            lines = f.readlines()
        kept = []
        for line in lines:
            try:
                date_str = line.split(" | ")[0].strip()[:10]   # "YYYY-MM-DD"
                if datetime.date.fromisoformat(date_str) >= cutoff:
                    kept.append(line)
            except Exception:
                kept.append(line)   # keep malformed lines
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

    # ── Load config ──────────────────────────────────────────────────────────
    try:
        config = load_config()
    except FileNotFoundError as e:
        log.critical(str(e))
        sys.exit(1)

    # Paths
    lock_path     = resolve(config, "pipeline", "lock_file")
    runs_log_path = os.path.join(BASE_DIR, "logs", "runs.log")
    drive_path    = config.get("paths", "shared_drive_path")

    # Ollama settings
    ollama_url      = config.get("ollama", "base_url",             fallback="http://localhost:11434")
    startup_wait    = config.getint("ollama", "startup_wait_seconds", fallback=60)
    shutdown_after  = config.getboolean("ollama", "shutdown_after_run", fallback=True)

    # Pipeline timeout
    timeout_min     = config.getint("pipeline", "run_timeout_minutes", fallback=20)
    timeout_sec     = timeout_min * 60

    # Daily summary hour
    summary_hour    = config.getint("email", "daily_summary_hour", fallback=18)

    # Auto-purge old run log entries on every run (fast, < 1ms)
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
    success   = False
    note      = ""

    try:

        # ── Pre-flight 1: Shared drive ────────────────────────────────────────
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
            # Still send daily summary if this is the evening run
            if datetime.datetime.now().hour == summary_hour:
                send_daily_summary(config, runs_log_path)
            return

        # ── Pre-flight 2: Start Ollama ────────────────────────────────────────
        ollama_ready = start_ollama(ollama_url, startup_wait)

        if not ollama_ready:
            note = f"Ollama failed to start within {startup_wait}s"
            log.error(f"Aborting: {note}")
            stop_ollama()   # clean up any partial start
            send_failure_alert(config, note, pdf_count)
            append_run_log(runs_log_path, "FAILED", pdf_count, time.time() - start_time, note)
            return

        # ── Run pipeline ──────────────────────────────────────────────────────
        success, message = run_pipeline_subprocess(timeout_sec)
        duration = time.time() - start_time

        if success:
            log.info(f"Run completed in {duration:.0f}s.")
            append_run_log(runs_log_path, "SUCCESS", pdf_count, duration)
        else:
            note = message.splitlines()[0]   # first line as short note
            log.error(f"Run failed: {note}")
            send_failure_alert(config, message, pdf_count)
            append_run_log(runs_log_path, "FAILED", pdf_count, duration, note)

    finally:
        # ── Always: release lock + optionally stop Ollama ────────────────────
        lock.__exit__(None, None, None)

        if shutdown_after:
            log.info("Shutting down Ollama to free RAM...")
            stop_ollama()

        # ── Daily summary at evening run ──────────────────────────────────────
        if datetime.datetime.now().hour == summary_hour:
            send_daily_summary(config, runs_log_path)

        log.info(f"Wrapper finished. Total wall time: {time.time() - start_time:.0f}s")
        log.info("=" * 60)


if __name__ == "__main__":
    main()
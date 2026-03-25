#!/bin/bash
# -------------------------------------------------
# cleanup.sh — Remove files & subfolders older than
# 10 days from download, downloads, log, logs dirs
# Uses file/folder creation time (ctime on Linux)
# -------------------------------------------------

BASE_DIR="$(cd "$(dirname "$0")" && pwd)"
DAYS=10

CLEANUP_DIRS=("download" "downloads" "log" "logs")

cleaned=0

for dir_name in "${CLEANUP_DIRS[@]}"; do
  target="$BASE_DIR/$dir_name"
  [ -d "$target" ] || continue

  # Delete files older than $DAYS days (by ctime)
  while IFS= read -r -d '' file; do
    rm -f "$file" 2>/dev/null && ((cleaned++)) || true
  done < <(find "$target" -type f -not -newerct "-${DAYS} days ago" -print0 2>/dev/null)

  # Delete empty subdirectories older than $DAYS days (bottom-up)
  find "$target" -mindepth 1 -type d -not -newerct "-${DAYS} days ago" -empty -delete 2>/dev/null

  # Delete non-empty subdirectories whose contents are all older than $DAYS days
  while IFS= read -r -d '' subdir; do
    # Skip if any file inside is newer than $DAYS days
    newer=$(find "$subdir" -type f -newerct "-${DAYS} days ago" -print -quit 2>/dev/null)
    if [ -z "$newer" ]; then
      rm -rf "$subdir" 2>/dev/null && ((cleaned++)) || true
    fi
  done < <(find "$target" -mindepth 1 -maxdepth 1 -type d -not -newerct "-${DAYS} days ago" -print0 2>/dev/null)
done

if [ "$cleaned" -gt 0 ]; then
  echo "[cleanup] Removed $cleaned old file(s)/folder(s) (older than ${DAYS} days)"
else
  echo "[cleanup] Nothing to clean (no files older than ${DAYS} days)"
fi

# ============================================================
# HOW TO RUN: python scripts/translation_monitor.py 
# or With These: 
# --interval 5  refresh every 5 seconds 
# --stale 180   warns after 180 seconds of inactivity
# ============================================================

import argparse
import sqlite3
import sys
import time
from pathlib import Path
from datetime import datetime


# ============================================================
# CONFIGURATION
# ============================================================

PROJECT_DIR = Path(__file__).resolve().parent.parent
DB_PATH = PROJECT_DIR / "app" / "translation.db"

BAR_WIDTH = 50


# ============================================================
# DATABASE
# ============================================================

def get_connection():
    conn = sqlite3.connect(
        str(DB_PATH),
        timeout=10,
    )
    conn.row_factory = sqlite3.Row
    return conn


def get_job_data():

    with get_connection() as conn:

        # Prefer an active job.
        job = conn.execute(
            """
            SELECT
                id,
                source_name,
                status,
                updated_at,
                error
            FROM jobs
            WHERE status IN ('TRANSLATING', 'PROCESSING')
            ORDER BY updated_at DESC
            LIMIT 1
            """
        ).fetchone()

        # If no active job exists, show the latest job.
        if job is None:

            job = conn.execute(
                """
                SELECT
                    id,
                    source_name,
                    status,
                    updated_at,
                    error
                FROM jobs
                ORDER BY created_at DESC
                LIMIT 1
                """
            ).fetchone()

        if job is None:
            return None

        job_id = job["id"]

        stats = conn.execute(
            """
            SELECT
                COUNT(*) AS total,

                SUM(
                    CASE
                        WHEN status = 'TRANSLATED'
                         AND translated_text IS NOT NULL
                        THEN 1
                        ELSE 0
                    END
                ) AS translated,

                MAX(
                    CASE
                        WHEN status = 'TRANSLATED'
                         AND translated_text IS NOT NULL
                        THEN sequence
                        ELSE NULL
                    END
                ) AS last_part

            FROM segments
            WHERE job_id = ?
            """,
            (job_id,),
        ).fetchone()

        models = conn.execute(
            """
            SELECT
                COALESCE(model_key, 'UNKNOWN') AS model,
                COUNT(*) AS count
            FROM segments
            WHERE job_id = ?
              AND status = 'TRANSLATED'
              AND translated_text IS NOT NULL
            GROUP BY model_key
            ORDER BY count DESC
            """,
            (job_id,),
        ).fetchall()

    return {
        "job": dict(job),
        "total": stats["total"] or 0,
        "translated": stats["translated"] or 0,
        "last_part": stats["last_part"],
        "models": [dict(row) for row in models],
    }


# ============================================================
# DISPLAY
# ============================================================

def make_progress_bar(percent):

    filled = int(BAR_WIDTH * percent / 100)
    empty = BAR_WIDTH - filled

    return (
        "["
        + "█" * filled
        + "░" * empty
        + "]"
    )


def clear_screen():
    print("\033[2J\033[H", end="")


def display(data, stale_seconds):

    job = data["job"]

    total = data["total"]
    translated = data["translated"]
    remaining = max(0, total - translated)

    percent = (
        translated / total * 100
        if total > 0
        else 0
    )

    clear_screen()

    print("=" * 65)
    print("                 TRANSLATION LIVE MONITOR")
    print("=" * 65)

    print(f"Job ID    : {job['id']}")
    print(f"Source    : {job['source_name']}")
    print(f"Status    : {job['status']}")
    print()

    print(f"Progress  : {percent:.2f}%")
    print(make_progress_bar(percent))
    print()

    print(f"Translated: {translated:,} / {total:,}")
    print(f"Remaining : {remaining:,}")
    print(f"Last part : {data['last_part']}")
    print()

    print("MODEL ACTIVITY")
    print("-" * 65)

    if data["models"]:

        for item in data["models"]:
            print(
                f"{item['model']:<45}"
                f"{item['count']:>8,}"
            )

    else:
        print("No translated segments yet.")

    print("-" * 65)

    if stale_seconds is None:
        print("Progress monitor: INITIALIZING")

    elif stale_seconds >= 180:
        print(
            f"WARNING: NO PROGRESS FOR "
            f"{stale_seconds // 60} MINUTES"
        )

    else:
        print(
            f"Last progress change: "
            f"{stale_seconds} seconds ago"
        )

    print(
        f"Database update: {job['updated_at']}"
    )

    if job["error"]:
        print()
        print("JOB ERROR:")
        print(job["error"][:500])

    print()
    print("CTRL+C : Stop monitor")


# ============================================================
# WATCH
# ============================================================

def watch(interval, stale_threshold):

    previous_translated = None
    last_progress_time = time.monotonic()

    while True:

        data = get_job_data()

        if data is None:

            clear_screen()

            print("=" * 65)
            print("                 TRANSLATION LIVE MONITOR")
            print("=" * 65)

            print()
            print("NO JOB FOUND IN DATABASE.")
            print()
            print("There are currently no translation jobs.")
            print()
            print("Waiting for a new job...")

            time.sleep(interval)
            continue

        translated = data["translated"]

        if previous_translated is None:

            previous_translated = translated

        elif translated != previous_translated:

            previous_translated = translated
            last_progress_time = time.monotonic()

        stale_seconds = int(
            time.monotonic() - last_progress_time
        )

        display(
            data,
            stale_seconds,
        )

        status = data["job"]["status"]

        if status == "COMPLETED":

            print()
            print("=" * 65)
            print("TRANSLATION COMPLETED SUCCESSFULLY.")
            print("=" * 65)
            return

        if status == "FAILED":

            print()
            print("=" * 65)
            print("TRANSLATION FAILED.")
            print("Resume is required.")
            print("=" * 65)
            return

        if (
            status == "TRANSLATING"
            and stale_seconds >= stale_threshold
        ):

            print()
            print("=" * 65)
            print("TRANSLATION PROGRESS HAS STOPPED.")
            print("Check model/provider errors.")
            print("Manual restart may be required.")
            print("=" * 65)

        time.sleep(interval)


# ============================================================
# MAIN
# ============================================================

def main():

    parser = argparse.ArgumentParser(
        description="Translation live progress monitor"
    )

    parser.add_argument(
        "--interval",
        type=int,
        default=5,
        help="Refresh interval in seconds (default: 5)",
    )

    parser.add_argument(
        "--stale",
        type=int,
        default=180,
        help="No-progress warning threshold in seconds",
    )

    args = parser.parse_args()

    if args.interval < 1:
        parser.error("--interval must be at least 1")

    if args.stale < 1:
        parser.error("--stale must be at least 1")

    if not DB_PATH.exists():

        print(f"Database not found: {DB_PATH}")
        sys.exit(1)

    try:

        watch(
            args.interval,
            args.stale,
        )

    except KeyboardInterrupt:

        print("\nMonitor stopped by user.")


if __name__ == "__main__":
    main()

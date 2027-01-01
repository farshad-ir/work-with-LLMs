
from __future__ import annotations
import time
import os
import json
import re
import hashlib
import sqlite3
import uuid
import shutil

from app.gateway_logging import (
    log_model_usage,
    trim_gateway_log,
)

from datetime import datetime, timezone
from pathlib import Path
from typing import Optional


from concurrent.futures import (
    ThreadPoolExecutor,
    FIRST_COMPLETED,
    wait,
)
from threading import Event, Lock

from app.mt5_thinker_room import (
    consult_mt5,
    FIXED_BOT_MODELS,
    start_translation_bots,
)


# ============================================================
# CONFIGURATION
# ============================================================

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "translation.db"
TRANSLATIONS_DIR = BASE_DIR.parent / "translations"
MARKET_DB_PATH = Path(os.getenv(
    "MT5_SQLITE_DB",
    str(BASE_DIR.parent / "data" / "mt5_market.sqlite3")
))


POLL_INTERVAL = 2
# Installation test: translate only the first batch with bot1.
# Set to False for normal full translation.
TEST_FIRST_BATCH = False

# ============================================================
# HELPERS
# ============================================================

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(
        str(DB_PATH),
        timeout=30,
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn

def record_bot_event(
    job_id: str,
    batch_id: str,
    bot_id: str,
    event: str,
) -> None:
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO bot_events (
                job_id, batch_id, bot_id, event, event_time
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                job_id,
                batch_id,
                bot_id,
                event,
                utc_now(),
            ),
        )


def record_job_event(
    job_id: str,
    event: str,
    bot_id: str = None,
    batch_id: str = None,
) -> None:
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO job_events (
                job_id, batch_id, bot_id, event, event_time
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                job_id,
                batch_id,
                bot_id,
                event,
                utc_now(),
            ),
        )
def load_market_glossary() -> list[dict]:
    """Load the authoritative glossary from the market database."""

    conn = sqlite3.connect(str(MARKET_DB_PATH), timeout=30)
    conn.row_factory = sqlite3.Row

    try:
        rows = conn.execute("""
            SELECT source_term, persian_term, description
            FROM glossary
            ORDER BY rowid
        """).fetchall()

        if not rows:
            raise RuntimeError("Market glossary is empty.")

        return [dict(row) for row in rows]

    finally:
        conn.close()


def get_job_glossary(job_id: str) -> list[dict]:
    """Load the glossary snapshot stored for a translation job."""

    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT glossary_json
            FROM jobs
            WHERE id = ?
            """,
            (job_id,),
        ).fetchone()

    if row is None:
        raise RuntimeError(f"Job not found: {job_id}")

    if not row["glossary_json"]:
        raise RuntimeError(
            f"Glossary snapshot not found for job: {job_id}"
        )

    glossary = json.loads(row["glossary_json"])

    if not isinstance(glossary, list):
        raise RuntimeError("Invalid job glossary format.")

    return glossary

def is_job_active(job_id: str) -> bool:
    """Return True only when the job exists and is translating."""

    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT 1
            FROM jobs
            WHERE id = ?
              AND status = 'TRANSLATING'
            """,
            (job_id,),
        ).fetchone()

    return row is not None
# ============================================================
# DATABASE INITIALIZATION
# ============================================================

def init_db() -> None:
    """Create the database and required tables."""

    with get_connection() as conn:

        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY,
                source_name TEXT NOT NULL,
                content_hash TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'QUEUED',

                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                started_at TEXT,
                finished_at TEXT,

                error TEXT
            );


            CREATE INDEX IF NOT EXISTS idx_jobs_status
            ON jobs(status, created_at);


            CREATE TABLE IF NOT EXISTS documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL UNIQUE,

                raw_content TEXT NOT NULL,
                cooked_content TEXT,

                created_at TEXT NOT NULL,
                cooked_at TEXT,

                FOREIGN KEY(job_id)
                    REFERENCES jobs(id)
                    ON DELETE CASCADE
            );


            CREATE TABLE IF NOT EXISTS segments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL,

                sequence INTEGER NOT NULL,
                start_offset INTEGER NOT NULL,
                end_offset INTEGER NOT NULL,

                source_text TEXT NOT NULL,
                translated_text TEXT,

                status TEXT NOT NULL DEFAULT 'PENDING',

                FOREIGN KEY(job_id)
                    REFERENCES jobs(id)
                    ON DELETE CASCADE,

                UNIQUE(job_id, sequence)
            );


            CREATE INDEX IF NOT EXISTS idx_segments_job
            ON segments(job_id, sequence);


            CREATE TABLE IF NOT EXISTS bot_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL,
                batch_id TEXT,
                bot_id TEXT NOT NULL,
                event TEXT NOT NULL,
                event_time TEXT NOT NULL
            );


            CREATE INDEX IF NOT EXISTS idx_bot_events_job
            ON bot_events(job_id);


            CREATE TABLE IF NOT EXISTS job_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL,
                batch_id TEXT,
                bot_id TEXT,
                event TEXT NOT NULL,
                event_time TEXT NOT NULL
            );


            CREATE INDEX IF NOT EXISTS idx_job_events_job
            ON job_events(job_id);
            """
        )

        # Migration: add glossary snapshot column to jobs.
        job_columns = {
            row["name"]
            for row in conn.execute(
                "PRAGMA table_info(jobs)"
            ).fetchall()
        }

        if "glossary_json" not in job_columns:
            conn.execute(
                "ALTER TABLE jobs ADD COLUMN glossary_json TEXT"
            )

        # Migration: add translated output columns to documents.
        document_columns = {
            row["name"]
            for row in conn.execute(
                "PRAGMA table_info(documents)"
            ).fetchall()
        }

        document_migrations = {
            "translated_content": "TEXT",
            "translated_at": "TEXT",
            "translated_path": "TEXT",
            "theory_path": "TEXT",
            "log_path": "TEXT",
        }

        for column_name, column_type in document_migrations.items():
            if column_name not in document_columns:
                conn.execute(
                    f"ALTER TABLE documents ADD COLUMN {column_name} {column_type}"
                )

        # Migration: add model_key to segments.
        segment_columns = {
            row["name"]
            for row in conn.execute(
                "PRAGMA table_info(segments)"
            ).fetchall()
        }

        if "model_key" not in segment_columns:
            conn.execute(
                "ALTER TABLE segments ADD COLUMN model_key TEXT"
            )






# ============================================================
# SUBMIT NEW DEBATE
# ============================================================


def submit_content(
    source_name: str,
    raw_content: str,
) -> str:
    """Create a new job and remove all previous jobs and their data."""

    if not isinstance(raw_content, str) or not raw_content.strip():
        raise ValueError("raw_content cannot be empty")

    if not source_name:
        raise ValueError("source_name cannot be empty")

    job_id = str(uuid.uuid4())
    content_hash = hashlib.sha256(
        raw_content.encode("utf-8")
    ).hexdigest()
    now = utc_now()

    with get_connection() as conn:
        old_job_ids = [
            row["id"]
            for row in conn.execute(
                "SELECT id FROM jobs"
            ).fetchall()
        ]

        # Clear statistics from the previous job.
        conn.execute("DELETE FROM bot_events")
        conn.execute("DELETE FROM job_events")

        # Remove previous jobs and their related data.
        conn.execute("DELETE FROM jobs")

        conn.execute(
            """
            INSERT INTO jobs (
                id, source_name, content_hash,
                status, created_at, updated_at
            )
            VALUES (?, ?, ?, 'QUEUED', ?, ?)
            """,
            (job_id, source_name, content_hash, now, now),
        )

        conn.execute(
            """
            INSERT INTO documents (
                job_id, raw_content, created_at
            )
            VALUES (?, ?, ?)
            """,
            (job_id, raw_content, now),
        )

        # Record submission of the new job.
        conn.execute(
            """
            INSERT INTO job_events (
                job_id, event, event_time
            )
            VALUES (?, ?, ?)
            """,
            (job_id, "JOB_SUBMITTED", now),
        )

    for old_id in old_job_ids:
        old_dir = TRANSLATIONS_DIR / old_id
        if old_dir.exists():
            shutil.rmtree(old_dir, ignore_errors=True)

    output_dir = TRANSLATIONS_DIR / job_id
    output_dir.mkdir(parents=True, exist_ok=True)

    (output_dir / "raw.md").write_text(
        raw_content,
        encoding="utf-8",
    )

    return job_id




# ============================================================
# CLAIM NEXT JOB
# ============================================================

def claim_next_job(job_id: Optional[str] = None) -> Optional[dict]:
    """
    Atomically claim the oldest QUEUED job.

    Returns:
        Job dictionary, or None if queue is empty.
    """

    with get_connection() as conn:

        conn.execute("BEGIN IMMEDIATE")

        if job_id:
            row = conn.execute(
                """
                SELECT
                    jobs.id,
                    jobs.source_name,
                    jobs.status,
                    documents.raw_content
                FROM jobs
                JOIN documents
                    ON documents.job_id = jobs.id
                WHERE jobs.id = ?
                  AND jobs.status = 'QUEUED'
                LIMIT 1
                """,
                (job_id,),
            ).fetchone()
        else:
            row = conn.execute(
                """
                SELECT
                    jobs.id,
                    jobs.source_name,
                    jobs.status,
                    documents.raw_content
                FROM jobs
                JOIN documents
                    ON documents.job_id = jobs.id
                WHERE jobs.status = 'QUEUED'
                ORDER BY jobs.created_at ASC
                LIMIT 1
                """
            ).fetchone()

        if row is None:
            return None

        now = utc_now()

        result = conn.execute(
            """
            UPDATE jobs

            SET
                status = 'PROCESSING',
                started_at = ?,
                updated_at = ?

            WHERE id = ?
              AND status = 'QUEUED'
            """,
            (
                now,
                now,
                row["id"],
            ),
        )

        if result.rowcount != 1:
            return None

        return {
            "id": row["id"],
            "source_name": row["source_name"],
            "raw_content": row["raw_content"],
            "status": "PROCESSING",
        }




def make_batch_id(batch: list[dict]) -> str:
    return "-".join(
        str(item["part_id"])
        for item in batch
    )








# ============================================================
# COMPLETE JOB
# ============================================================

def complete_job(
    job_id: str,
    cooked_content: str,
    segments: Optional[list[dict]] = None,
) -> None:
    """
    Save cooked Markdown and mark the job as COOKED.

    Segment format:
        {
            "start_offset": 0,
            "end_offset": 20,
            "source_text": "Example text"
        }
    """

    now = utc_now()

    with get_connection() as conn:

        row = conn.execute(
            """
            SELECT status
            FROM jobs
            WHERE id = ?
            """,
            (job_id,),
        ).fetchone()

        if row is None:
            raise ValueError(f"Unknown job: {job_id}")

        if row["status"] != "PROCESSING":
            raise ValueError(
                f"Job is not PROCESSING: {row['status']}"
            )

        conn.execute(
            """
            UPDATE documents

            SET
                cooked_content = ?,
                cooked_at = ?

            WHERE job_id = ?
            """,
            (
                cooked_content,
                now,
                job_id,
            ),
        )

        if segments is not None:

            conn.execute(
                "DELETE FROM segments WHERE job_id = ?",
                (job_id,),
            )

            for sequence, segment in enumerate(segments):

                conn.execute(
                    """
                    INSERT INTO segments (
                        job_id,
                        sequence,
                        start_offset,
                        end_offset,
                        source_text
                    )
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        job_id,
                        sequence,
                        segment["start_offset"],
                        segment["end_offset"],
                        segment["source_text"],
                    ),
                )

        conn.execute(
            """
            UPDATE jobs

            SET
                status = 'COOKED',
                updated_at = ?,
                finished_at = ?,
                error = NULL

            WHERE id = ?
            """,
            (
                now,
                now,
                job_id,
            ),
        )


# ============================================================
# MARK JOB AS FAILED
# ============================================================

def fail_job(
    job_id: str,
    error: str,
) -> None:

    now = utc_now()

    with get_connection() as conn:

        conn.execute(
            """
            UPDATE jobs

            SET
                status = 'FAILED',
                error = ?,
                updated_at = ?,
                finished_at = ?

            WHERE id = ?
              AND status IN ('PROCESSING', 'TRANSLATING')
            """,
            (
                str(error),
                now,
                now,
                job_id,
            ),
        )


# ============================================================
# JOB INFORMATION
# ============================================================

def get_job(job_id: str) -> Optional[dict]:

    with get_connection() as conn:

        row = conn.execute(
            """
            SELECT
                jobs.*,
                documents.raw_content,
                documents.cooked_content

            FROM jobs

            LEFT JOIN documents
                ON documents.job_id = jobs.id

            WHERE jobs.id = ?
            """,
            (job_id,),
        ).fetchone()

        return dict(row) if row else None


def get_queue_status() -> dict:

    with get_connection() as conn:

        rows = conn.execute(
            """
            SELECT status, COUNT(*) AS count
            FROM jobs
            GROUP BY status
            """
        ).fetchall()

        return {
            row["status"]: row["count"]
            for row in rows
        }



# ============================================================
# SOURCE TO MARKDOWN COOKING
# Adapted from tests/log/translation_runner.py
# ============================================================

def parse_nested_json(value):
    text = value.strip()

    if not (
        (text.startswith("{") and text.endswith("}"))
        or
        (text.startswith("[") and text.endswith("]"))
    ):
        return None

    try:
        parsed = json.loads(text)
    except (ValueError, TypeError):
        return None

    if isinstance(parsed, (dict, list)):
        return parsed

    return None


def render_json_value(value, depth=2):
    lines = []

    if isinstance(value, dict):
        for key, item in value.items():
            level = min(depth, 6)
            heading = "#" * level

            lines.append(f"{heading} {key}")
            lines.append("")

            lines.extend(
                render_json_value(item, depth + 1)
            )

            lines.append("")

    elif isinstance(value, list):
        for index, item in enumerate(value):
            if isinstance(item, (dict, list)):
                level = min(depth, 6)
                heading = "#" * level

                lines.append(
                    f"{heading} Item {index + 1}"
                )
                lines.append("")

                lines.extend(
                    render_json_value(item, depth + 1)
                )

                lines.append("")

            else:
                if isinstance(item, str):
                    nested = parse_nested_json(item)

                    if nested is not None:
                        lines.extend(
                            render_json_value(
                                nested,
                                depth + 1,
                            )
                        )
                    else:
                        lines.append(f"- {item}")

                else:
                    lines.append(f"- {item}")

    elif isinstance(value, str):
        nested = parse_nested_json(value)

        if nested is not None:
            lines.extend(
                render_json_value(nested, depth)
            )
        else:
            lines.extend(value.splitlines())

    else:
        lines.append(str(value))

    return lines


def source_to_markdown(source_text):
    record_pattern = re.compile(
        r"^\[\d+\]\s*\|\s*"
        r"(SYSTEM|BUYER|SELLER|CRITIC)\s*\|\s*"
        r"(CONTEXT|MESSAGE|PROMPT|TOOL_REQUEST|"
        r"TOOL_RESULT|FINAL_RESULT)\b"
    )

    records = []
    current_record = []

    for line in source_text.splitlines(keepends=True):
        if record_pattern.match(line):
            if current_record:
                records.append(current_record)

            current_record = [line]

        else:
            if current_record:
                current_record.append(line)
            else:
                records.append([line])

    if current_record:
        records.append(current_record)

    output = []
    converted_count = 0
    preserved_count = 0

    for record in records:
        if not record:
            continue

        header = record[0]
        body = "".join(record[1:])

        output.append(header.rstrip("\r\n"))

        if not body.strip():
            output.append("")
            continue

        try:
            parsed = json.loads(body)

            if not isinstance(parsed, (dict, list)):
                raise ValueError(
                    "Record body is not a JSON container."
                )

            output.append("")
            output.extend(
                render_json_value(parsed)
            )

            converted_count += 1

        except (ValueError, TypeError):
            output.extend(
                body.rstrip("\r\n").splitlines()
            )

            preserved_count += 1

        output.append("")
        output.append("")

    result = "\n".join(output).rstrip() + "\n"

    return result, converted_count, preserved_count


# ============================================================
# SPLIT PERSIAN TRANSLATION INTO THEORY AND ROOM LOG
# ============================================================

DEBATE_RECORD_HEADER = re.compile(
    r"^\[(?P<sequence>\d+)\]\s*\|\s*"
    r"(?P<role>SYSTEM|BUYER|SELLER|CRITIC)\s*\|\s*"
    r"(?P<event>[A-Z_]+)\b.*$"
)



def split_persian_documents(
    translated_content: str,
) -> tuple[str, str]:
    """
    Split the complete Persian translation into:

        1. Debate Theory
        2. Debate Room Log

    THEORY:
        - Shared preamble and metadata.
        - BUYER and SELLER MESSAGE records.
        - All distinct critic text sections from next_role=NONE
          through the end of the document.

    LOG:
        - Shared preamble and metadata.
        - All operational records.
        - BUYER/SELLER MESSAGE headers, without their bodies.

    Duplicate paragraph content is included only once.
    Repeated headings are allowed when their paragraph text differs.
    """

    if not isinstance(translated_content, str):
        raise TypeError("translated_content must be a string")

    if not translated_content.strip():
        raise ValueError("translated_content cannot be empty")

    lines = translated_content.splitlines(keepends=True)

    preamble = []
    records = []
    current_record = None

    for line in lines:

        match = DEBATE_RECORD_HEADER.match(
            line.rstrip("\r\n")
        )

        if match:

            if current_record is not None:
                records.append(current_record)

            current_record = {
                "header": line,
                "body": [],
                "role": match.group("role"),
                "event": match.group("event"),
                "sequence": match.group("sequence"),
            }

        elif current_record is None:
            preamble.append(line)

        else:
            current_record["body"].append(line)

    if current_record is not None:
        records.append(current_record)

    if not records:
        raise ValueError(
            "No debate records found in translated document."
        )

    theory = list(preamble)
    room_log = list(preamble)

    # --------------------------------------------------------
    # CRITIC FINAL SECTIONS
    # --------------------------------------------------------

    finish_started = False
    finish_sections = []

    # Store normalized paragraph CONTENT, not headings.
    seen_paragraphs = set()

    def add_theory_section(
        title: str,
        paragraph: str,
        prominent: bool = False,
    ) -> None:

        paragraph = str(paragraph).strip()

        if not paragraph:
            return

        normalized = re.sub(
            r"\s+",
            " ",
            paragraph,
        ).strip().casefold()

        # Only duplicate paragraph content is removed.
        # Heading names are never used as deduplication keys.
        if normalized in seen_paragraphs:
            return

        seen_paragraphs.add(normalized)

        if prominent:
            heading = "# جمع‌بندی نهایی"
        else:
            heading = f"## {title}"

        finish_sections.append(
            f"{heading}\n\n{paragraph}\n\n"
        )

    def add_final_result(value: str) -> None:

        value = str(value).strip()

        if not value:
            return

        pattern = re.compile(
            r"(?m)^\s*"
            r"(CONCLUSION|REMAINING UNCERTAINTY)"
            r"\s*:\s*"
        )

        matches = list(pattern.finditer(value))

        if not matches:
            add_theory_section(
                "جمع‌بندی نهایی",
                value,
                prominent=True,
            )
            return

        for index, match in enumerate(matches):

            label = match.group(1).strip()

            start = match.end()

            end = (
                matches[index + 1].start()
                if index + 1 < len(matches)
                else len(value)
            )

            paragraph = value[start:end].strip()

            if label == "CONCLUSION":

                add_theory_section(
                    "جمع‌بندی نهایی",
                    paragraph,
                    prominent=True,
                )

            elif label == "REMAINING UNCERTAINTY":

                add_theory_section(
                    "ابهام باقی‌مانده",
                    paragraph,
                )

    def process_critic_fields(fields: dict) -> None:

        for key, value in fields.items():

            if not isinstance(value, str):
                continue

            key_lower = key.lower()

            if key_lower == "final_result":

                add_final_result(value)

            else:

                title = {
                    "instruction": "دستور",
                    "reason": "دلیل",
                }.get(
                    key_lower,
                    key.replace("_", " ").title(),
                )

                add_theory_section(
                    title,
                    value,
                )

    # --------------------------------------------------------
    # PROCESS ALL RECORDS
    # --------------------------------------------------------

    for record in records:

        role = record["role"]
        event = record["event"]

        header = record["header"]
        body = record["body"]

        body_text = "".join(body).strip()

        parsed = parse_nested_json(body_text)

        is_debate_message = (
            role in ("BUYER", "SELLER")
            and event == "MESSAGE"
        )

        # Detect the exact start of the final critic section.
        if (
            not finish_started
            and role == "CRITIC"
            and event == "TOOL_REQUEST"
            and isinstance(parsed, dict)
        ):

            arguments = parsed.get("arguments", {})

            if (
                isinstance(arguments, dict)
                and str(
                    arguments.get("next_role", "")
                ).upper() == "NONE"
            ):

                finish_started = True

                # Process fields strictly after next_role.
                after_none = False

                for key, value in arguments.items():

                    if key == "next_role":
                        after_none = True
                        continue

                    if after_none:

                        process_critic_fields({
                            key: value
                        })

        # Process every subsequent record until EOF.
        elif finish_started:

            if (
                role == "CRITIC"
                and event == "FINAL_RESULT"
            ):

                add_final_result(body_text)

            elif isinstance(parsed, dict):

                # TOOL_REQUEST arguments, if present.
                arguments = parsed.get("arguments")

                if isinstance(arguments, dict):

                    process_critic_fields(arguments)

                else:

                    # TOOL_RESULT and other JSON records.
                    ignored_fields = {
                        "accepted",
                        "action",
                        "name",
                        "next_role",
                        "status",
                    }

                    fields = {
                        key: value
                        for key, value in parsed.items()
                        if key.lower() not in ignored_fields
                    }

                    process_critic_fields(fields)

        # Participant messages remain in theory.
        if is_debate_message:
            theory.append(header)
            theory.extend(body)

        # Room log behavior remains unchanged.
        if is_debate_message:
            room_log.append(header)
            room_log.append("\n")
        else:
            room_log.append(header)
            room_log.extend(body)

    # Append critic sections after participant messages.
    theory.extend(finish_sections)

    theory_content = "".join(theory)
    log_content = "".join(room_log)

    if not theory_content.strip() or not log_content.strip():
        raise RuntimeError(
            "Document separation produced an empty document."
        )

    return theory_content, log_content

# ============================================================
# EXTRACT TRANSLATABLE PARAGRAPHS
# ============================================================

MIN_TRANSLATION_WORDS = 8
TRANSLATION_BATCH_MAX_WORDS = 1200


def count_words(text: str) -> int:
    return len(re.findall(
        r"\b[\w]+(?:['’\-][\w]+)*\b",
        text,
        flags=re.UNICODE,
    ))

def get_pending_translation_segments(job_id: str) -> list[dict]:
    """
    Retrieve untranslated segments for a job.

    The database sequence is the stable part_id.
    Already translated segments are never returned.
    """

    with get_connection() as conn:

        rows = conn.execute(
            """
            SELECT
                sequence,
                start_offset,
                end_offset,
                source_text,
                translated_text,
                status
            FROM segments
            WHERE job_id = ?
              AND (
                    status != 'TRANSLATED'
                    OR translated_text IS NULL
              )
            ORDER BY sequence ASC
            """,
            (job_id,),
        ).fetchall()

    return [
        {
            "part_id": row["sequence"],
            "start_offset": row["start_offset"],
            "end_offset": row["end_offset"],
            "source_text": row["source_text"],
            "word_count": count_words(row["source_text"]),
        }
        for row in rows
    ]





def save_translated_segment(
    job_id: str,
    part_id: int,
    translated_text: str,
    model_key: str,
) -> bool:
    """
    Save one valid translation.

    The first valid result wins.
    Results are rejected if the segment is already translated
    or if the job is no longer TRANSLATING.
    """

    if not isinstance(translated_text, str):
        return False

    translated_text = translated_text.strip()

    if not translated_text:
        return False

    try:
        with get_connection() as conn:
            result = conn.execute(
                """
                UPDATE segments
                SET
                    translated_text = ?,
                    status = 'TRANSLATED',
                    model_key = ?
                WHERE job_id = ?
                  AND sequence = ?
                  AND (
                        COALESCE(status, '') != 'TRANSLATED'
                        OR translated_text IS NULL
                        OR TRIM(translated_text) = ''
                  )
                  AND EXISTS (
                      SELECT 1
                      FROM jobs
                      WHERE jobs.id = segments.job_id
                        AND jobs.status = 'TRANSLATING'
                  )
                """,
                (
                    translated_text,
                    model_key,
                    job_id,
                    part_id,
                ),
            )

            return result.rowcount == 1

    except sqlite3.Error as exc:
        print(
            "[TRANSLATION SAVE ERROR] "
            f"job={job_id} part={part_id}: {exc}"
        )
        return False




def claim_translation_job(job_id: str) -> bool:
    """
    Claim a cooked, failed, or interrupted translation job.

    TRANSLATING is intentionally accepted so that a manual
    Resume can recover a job left in that state.
    """

    now = utc_now()

    with get_connection() as conn:
        result = conn.execute(
            """
            UPDATE jobs
            SET
                status = 'TRANSLATING',
                started_at = ?,
                updated_at = ?,
                finished_at = NULL,
                error = NULL
            WHERE id = ?
              AND status IN (
                  'COOKED',
                  'FAILED',
                  'TRANSLATING'
              )
            """,
            (now, now, job_id),
        )

        return result.rowcount == 1

        
def extract_translation_segments(markdown: str) -> list[dict]:
    """
    Extract ordinary paragraphs and Markdown list items.

    Tables, headings, record headers, code, quotes and HTML
    remain unchanged.

    List markers remain outside replacement offsets.
    Every bullet and numbered item is translated, regardless
    of its word count.

    Ordinary paragraphs retain the eight-word minimum.
    """

    lines = markdown.splitlines(keepends=True)
    segments = []

    paragraph_lines = []
    paragraph_start = None
    paragraph_end = None

    list_start = None
    list_end = None
    list_text = None

    inside_code = False
    offset = 0

    def add_segment(start, end, text, kind):
        text = text.rstrip("\r\n")

        if not text.strip():
            return

        word_count = count_words(text)

        if kind == "list" or word_count >= MIN_TRANSLATION_WORDS:
            segments.append({
                "start_offset": start,
                "end_offset": end,
                "source_text": text,
                "word_count": word_count,
                "kind": kind,
            })

    def flush_paragraph():
        nonlocal paragraph_lines
        nonlocal paragraph_start
        nonlocal paragraph_end

        if paragraph_lines:
            add_segment(
                paragraph_start,
                paragraph_end,
                "".join(paragraph_lines).rstrip("\r\n"),
                "paragraph",
            )

        paragraph_lines = []
        paragraph_start = None
        paragraph_end = None

    def flush_list_item():
        nonlocal list_start, list_end, list_text

        if list_text is not None:
            add_segment(
                list_start,
                list_end,
                list_text,
                "list",
            )

        list_start = None
        list_end = None
        list_text = None

    list_pattern = re.compile(
        r"^(\s*(?:[-+*]|\d+[.)])\s+)(.*)$"
    )

    for line in lines:

        content = line.rstrip("\r\n")
        stripped = content.strip()
        line_length = len(line)

        # Code blocks
        if re.match(r"^(?:\x60{3}|~~~)", stripped):
            flush_paragraph()
            flush_list_item()
            inside_code = not inside_code
            offset += line_length
            continue

        if inside_code:
            offset += line_length
            continue

        # A record header and its body may appear on one line.
        inline_record = re.match(
            r"^(\[\d+\]\s*\|.*?\bcreated_at=[^\s]+)\s+(\S.*)$",
            content,
        )

        if inline_record:
            flush_paragraph()
            flush_list_item()

            add_segment(
                offset + inline_record.start(2),
                offset + len(content),
                inline_record.group(2),
                "paragraph",
            )

            offset += line_length
            continue

        # Record header: skip only this line.
        # The following body must remain eligible for translation.
        if re.match(r"^\[\d+\]\s*\|", stripped):
            flush_paragraph()
            flush_list_item()
            offset += line_length
            continue

        if not stripped:
            flush_paragraph()
            flush_list_item()
            offset += line_length
            continue

        # Protected structural blocks
        if (
            re.match(r"^#{1,6}\s", stripped)
            or stripped.startswith("|")
            or stripped.startswith(">")
            or re.match(r"^(---+|\*\*\*+|___+)$", stripped)
            or stripped.startswith("<")
        ):
            flush_paragraph()
            flush_list_item()
            offset += line_length
            continue

        # Bullet and numbered items
        list_match = list_pattern.match(content)

        if list_match:
            flush_paragraph()
            flush_list_item()

            prefix = list_match.group(1)

            # Marker is excluded from translation.
            list_start = offset + len(prefix)
            list_end = offset + len(content)
            list_text = list_match.group(2)

            offset += line_length
            continue

        # Indented continuation of a list item
        if list_text is not None and content[:1].isspace():
            list_text += "\n" + content
            list_end = offset + len(content)

            offset += line_length
            continue

        flush_list_item()

        if paragraph_start is None:
            paragraph_start = offset

        paragraph_lines.append(line)
        paragraph_end = offset + len(content)

        offset += line_length

    flush_paragraph()
    flush_list_item()

    return segments



def partition_segments(
    segments: list[dict],
    max_words: int = TRANSLATION_BATCH_MAX_WORDS,
) -> list[list[dict]]:
    """
    Split translation segments into sequential batches.

    Each batch targets max_words, without splitting
    individual translation segments.
    """

    if not segments:
        return []

    batches = []
    current_batch = []
    current_words = 0

    for item in segments:
        text = item.get("source_text", "")
        words = max(1, count_words(text))

        if (
            current_batch
            and current_words + words > max_words
        ):
            batches.append(current_batch)
            current_batch = []
            current_words = 0

        current_batch.append(item)
        current_words += words

    if current_batch:
        batches.append(current_batch)

    return batches



def parse_partial_json_array(answer: str) -> list[dict]:
    """
    Extract every complete object from a JSON array,
    even if the response was cut off before its end.
    """

    if not isinstance(answer, str):
        return []

    text = answer.strip()

    fence = chr(96) * 3

    if text.startswith(fence):
        text = re.sub(
            r"^\x60{3}[a-zA-Z0-9_-]*\s*",
            "",
            text,
        )
        text = re.sub(
            r"\s*\x60{3}$",
            "",
            text,
        )

    array_start = text.find("[")

    if array_start < 0:
        return []

    decoder = json.JSONDecoder()
    position = array_start + 1
    items = []

    while position < len(text):

        while position < len(text) and (
            text[position].isspace()
            or text[position] == ","
        ):
            position += 1

        if position >= len(text) or text[position] == "]":
            break

        try:
            item, next_position = decoder.raw_decode(
                text,
                position,
            )
        except json.JSONDecodeError:
            break

        if isinstance(item, dict):
            items.append(item)

        position = next_position

    return items

# ============================================================
# PROCESS NEXT QUEUED JOB
# ============================================================

def process_next_job(job_id: Optional[str] = None):
    """
    Claim and cook one queued debate.

    Returns:
        job_id if processed
        None if queue is empty
    """

    job = claim_next_job(job_id)

    if job is None:
        return None

    job_id = job["id"]

    try:


        glossary = load_market_glossary()

        with get_connection() as conn:
            result = conn.execute(
                """
                UPDATE jobs
                SET glossary_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    json.dumps(glossary, ensure_ascii=False),
                    utc_now(),
                    job_id,
                ),
            )

            if result.rowcount != 1:
                raise RuntimeError(
                    f"Job disappeared while saving glossary: {job_id}"
                )
        
        
        cooked, converted, preserved = source_to_markdown(
            job["raw_content"]
        )
        
        segments = extract_translation_segments(cooked)
        
        complete_job(
            job_id=job_id,
            cooked_content=cooked,
            segments=segments,
        )

        
        output_dir = TRANSLATIONS_DIR / job_id
        output_dir.mkdir(parents=True, exist_ok=True)

        cooked_path = output_dir / "cooked.md"
        cooked_path.write_text(
            cooked,
            encoding="utf-8",
        )
        
        return {
            "job_id": job_id,
            "source_name": job["source_name"],
            "converted_records": converted,
            "preserved_records": preserved,
            "cooked_characters": len(cooked),
            "status": "COOKED",
            "translatable_segments": len(segments),
            "total_translation_words": sum(
                item["word_count"] for item in segments
            ),

            
        }

    except Exception as exc:
        fail_job(job_id, str(exc))
        raise



# ============================================================
# TRANSLATION PROMPTS
# ============================================================

TRANSLATION_CONTEXT = """TRANSLATION_CONTEXT

This document is a technical debate about the EUR/USD
foreign-exchange market.

The debate examines EUR/USD price behavior using H1
(one-hour) and H6 (six-hour) chart data.

There are three debate roles:

BUYER:
The participant searching for buying opportunities.
The BUYER evaluates possible support, upward movement,
bullish evidence, and conditions that could justify a buy.

SELLER:
The participant searching for selling opportunities.
The SELLER evaluates possible resistance, downward movement,
bearish evidence, and conditions that could justify a sell.

CRITIC:
The independent moderator and evaluator.
The CRITIC examines both participants' arguments,
identifies contradictions and missing evidence,
decides who should speak next, and determines when
the debate has reached a sufficient conclusion.

The document contains market analysis, debate instructions,
tool calls, tool results, and control messages.

Translate the document as a coherent technical debate.
Interpret every sentence according to its role and its
context in EUR/USD market analysis."""


TRANSLATION_TASK = """TRANSLATION TASK

Translate the complete source sequence from English to Persian.

IMPORTANT:
1. Translate the entire sequence. Do not summarize, shorten,
   omit, or rewrite its meaning.
2. Use the shared TRANSLATION_CONTEXT.
3. Preserve the original role, event type, sequence identity,
   and all technical data.
4. Preserve all numbers, prices, timestamps, candle IDs,
   symbols, identifiers, file paths, tool names, and commands.
5. Preserve JSON keys and the JSON structure.
6. In JSON values, translate natural-language text, but
   preserve protocol values, identifiers, commands, and
   machine-readable data.
7. Preserve Markdown headings, lists, emphasis, and code blocks.
8. Do not add explanations or comments that are absent
   from the source.
9. Do not change the BUYER's or SELLER's position.
10. Return the complete translated sequence, not a fragment.

The translation must be complete, accurate, and natural
in Persian."""


# ============================================================
# BUILD TRANSLATION PROMPT
# ============================================================


def build_batch_translation_prompt(
    items: list[dict],
    glossary: Optional[list[dict]] = None,
) -> str:

    payload = [
        {
            "id": item["part_id"],
            "text": item["source_text"],
        }
        for item in items
    ]

    glossary = glossary or []

    glossary_text = json.dumps(
        glossary,
        ensure_ascii=False,
        separators=(",", ":"),
    )

    return (
        TRANSLATION_CONTEXT
        + "\n\n"
        + TRANSLATION_TASK
        + "\n\n"
        + "AUTHORITATIVE JOB GLOSSARY\n"
        + "Use these exact Persian equivalents consistently. "
        + "Do not replace them with alternative translations.\n"
        + glossary_text
        + "\n\n"
        + "BATCH TRANSLATION INSTRUCTIONS\n"
        + "Translate the natural-language text in EVERY item.\n"
        + "Do not omit, summarize, merge, or reorder any item.\n"
        + "Keep each id exactly unchanged.\n"
        + "Return one object for each input id.\n"
        + "Preserve Markdown emphasis and internal line breaks.\n"
        + "Preserve technical identifiers, prices, timestamps, "
        + "symbols, commands, and model names.\n"
        + "Do not add explanations or Markdown fences.\n"
        + "\n"
        + "MANDATORY TRANSLATION STATUS\n"
        + "You MUST select exactly ONE of these six statuses:\n"
        + "TRANSLATED_OK\n"
        + "INSUFFICIENT_CREDIT\n"
        + "LIMIT_EXCEEDED\n"
        + "I_NEED_TO_RETRY\n"
        + "ERROR\n"
        + "I_AM_NOT_A_TRANSLATOR\n"
        + "\n"
        + "Status meanings:\n"
        + "- TRANSLATED_OK: The entire batch was translated "
        + "completely and verified.\n"
        + "- INSUFFICIENT_CREDIT: Translation could not be "
        + "completed because of insufficient credit.\n"
        + "- LIMIT_EXCEEDED: A usage, request, or time limit "
        + "prevented completion.\n"
        + "- I_NEED_TO_RETRY: You will make one more attempt "
        + "to complete this batch.\n"
        + "- ERROR: An error prevented completion.\n"
        + "- I_AM_NOT_A_TRANSLATOR: You cannot perform this "
        + "translation task.\n"
        + "\n"
        + "OUTPUT FORMAT RULES\n"
        + "If your status is TRANSLATED_OK:\n"
        + "Return a valid JSON array containing every requested "
        + "id exactly once, with its complete Persian translation.\n"
        + "Every translation value MUST be a non-empty string.\n"
        + "Never return an empty translation for any input item.\n"
        + "Escape all special characters according to JSON string rules.\n"
        + "In particular, every literal backslash inside a JSON string "
        + "MUST be escaped as \\\\.\n"
        + "Escape quotation marks and control characters correctly.\n"
        + "Do not use invalid JSON escape sequences.\n"
        + "Then write the final status line.\n"
        + "\n"
        + "Each output object MUST contain exactly these two keys: "
        + "\"id\" and \"translation\". "
        + "The Persian translated text MUST be stored in the "
        + "\"translation\" field, NEVER in a \"text\" field.\n"
        + "If your status is anything other than TRANSLATED_OK:\n"
        + "Return ONLY the status line.\n"
        + "Do not return a JSON array or partial translations.\n"
        + "\n"
        + "The final line MUST use exactly this format:\n"
        + "TRANSLATION_STATUS: STATUS_CODE\n"
        + "Replace STATUS_CODE with exactly one of the six "
        + "status codes listed above.\n"
        + "Do not write anything after the status line.\n"
        + "\n"
        + "INPUT DATA:\n"
        + json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
        )
    )





def translate_batch(
    job_id: str,
    batch: list[dict],
    consumer_id: str,
) -> dict:
    """
    Translate one batch and save it only after successful
    status and structural validation.
    """

    if not batch:
        return {
            "consumer_id": consumer_id,
            "saved_count": 0,
            "requested_count": 0,
            "missing_ids": [],
            "status": "EMPTY",
        }

    requested_ids = [
        int(item["part_id"])
        for item in batch
    ]

    if len(requested_ids) != len(set(requested_ids)):
        return {
            "consumer_id": consumer_id,
            "saved_count": 0,
            "requested_count": len(requested_ids),
            "missing_ids": requested_ids,
            "status": "INVALID_BATCH",
        }

    if not is_job_active(job_id):
        return {
            "consumer_id": consumer_id,
            "saved_count": 0,
            "requested_count": len(requested_ids),
            "missing_ids": requested_ids,
            "status": "JOB_INACTIVE",
        }

    batch_id = make_batch_id(batch)

    prompt = build_batch_translation_prompt(
        batch,
        glossary=get_job_glossary(job_id),
    )

    record_bot_event(
        job_id, batch_id, consumer_id, "MT5_REQUEST_STARTED"
    )
    record_job_event(
        job_id, "MT5_REQUEST_STARTED", consumer_id, batch_id
    )

    response = consult_mt5(
        inquiry={
            "question": prompt,
            "expected_part_ids": requested_ids,
        },
        consumer_id=consumer_id,
    )

    record_bot_event(
        job_id, batch_id, consumer_id, "MT5_RESPONSE_RECEIVED"
    )
    record_job_event(
        job_id, "MT5_RESPONSE_RECEIVED", consumer_id, batch_id
    )

    if not isinstance(response, dict) or not response.get("success"):
        raise RuntimeError(
            f"{consumer_id} returned an unsuccessful response."
        )

    model_key = response.get("model_key", "unknown")
    answer = response.get("answer", "")

    if not isinstance(answer, str) or not answer.strip():
        return {
            "consumer_id": consumer_id,
            "model_key": model_key,
            "saved_count": 0,
            "requested_count": len(requested_ids),
            "missing_ids": requested_ids,
            "status": "INVALID_RESPONSE",
        }

    status_pattern = (
        r"(?m)^TRANSLATION_STATUS:\s*"
        r"(TRANSLATED_OK|INSUFFICIENT_CREDIT|LIMIT_EXCEEDED|"
        r"I_NEED_TO_RETRY|ERROR|I_AM_NOT_A_TRANSLATOR)\s*$"
    )

    status_matches = re.findall(status_pattern, answer)

    if len(status_matches) != 1:
        return {
            "consumer_id": consumer_id,
            "model_key": model_key,
            "saved_count": 0,
            "requested_count": len(requested_ids),
            "missing_ids": requested_ids,
            "status": "INVALID_STATUS",
        }

    translation_status = status_matches[0]

    if translation_status != "TRANSLATED_OK":
        return {
            "consumer_id": consumer_id,
            "model_key": model_key,
            "saved_count": 0,
            "requested_count": len(requested_ids),
            "missing_ids": requested_ids,
            "status": translation_status,
        }

    status_line = re.search(status_pattern, answer)

    json_text = answer[:status_line.start()].strip()

    try:
        translated_items = json.loads(json_text)
    except (ValueError, TypeError):
        translated_items = None

    if not isinstance(translated_items, list):
        return {
            "consumer_id": consumer_id,
            "model_key": model_key,
            "saved_count": 0,
            "requested_count": len(requested_ids),
            "missing_ids": requested_ids,
            "status": "INVALID_RESPONSE",
        }

    expected_ids = set(requested_ids)
    translations = {}

    for item in translated_items:

        if not isinstance(item, dict):
            return {
                "consumer_id": consumer_id,
                "model_key": model_key,
                "saved_count": 0,
                "requested_count": len(requested_ids),
                "missing_ids": requested_ids,
                "status": "INVALID_RESPONSE",
            }

        part_id = item.get("id")
        translated_text = item.get("translation")

        if isinstance(part_id, bool) or not isinstance(part_id, int):
            return {
                "consumer_id": consumer_id,
                "model_key": model_key,
                "saved_count": 0,
                "requested_count": len(requested_ids),
                "missing_ids": requested_ids,
                "status": "INVALID_RESPONSE",
            }

        if part_id not in expected_ids or part_id in translations:
            return {
                "consumer_id": consumer_id,
                "model_key": model_key,
                "saved_count": 0,
                "requested_count": len(requested_ids),
                "missing_ids": requested_ids,
                "status": "INVALID_RESPONSE",
            }

        if not isinstance(translated_text, str) or not translated_text.strip():
            return {
                "consumer_id": consumer_id,
                "model_key": model_key,
                "saved_count": 0,
                "requested_count": len(requested_ids),
                "missing_ids": requested_ids,
                "status": "INVALID_RESPONSE",
            }

        translations[part_id] = translated_text.strip()

    missing_ids = sorted(expected_ids - set(translations))

    if missing_ids:
        return {
            "consumer_id": consumer_id,
            "model_key": model_key,
            "saved_count": 0,
            "requested_count": len(requested_ids),
            "missing_ids": missing_ids,
            "status": "INVALID_RESPONSE",
        }

    if not is_job_active(job_id):
        return {
            "consumer_id": consumer_id,
            "model_key": model_key,
            "saved_count": 0,
            "requested_count": len(requested_ids),
            "missing_ids": requested_ids,
            "status": "JOB_INACTIVE",
        }

    saved_count = 0

    for part_id in requested_ids:
        if save_translated_segment(
            job_id=job_id,
            part_id=part_id,
            translated_text=translations[part_id],
            model_key=model_key,
        ):
            saved_count += 1
        else:
            break

    if saved_count == len(requested_ids):
        record_bot_event(
            job_id, batch_id, consumer_id, "BATCH_SAVED"
        )
        record_job_event(
            job_id, "BATCH_SAVED", consumer_id, batch_id
        )

        return {
            "consumer_id": consumer_id,
            "model_key": model_key,
            "saved_count": saved_count,
            "requested_count": len(requested_ids),
            "missing_ids": [],
            "status": "TRANSLATED_OK",
        }

    return {
        "consumer_id": consumer_id,
        "model_key": model_key,
        "saved_count": saved_count,
        "requested_count": len(requested_ids),
        "missing_ids": requested_ids[saved_count:],
        "status": "SAVE_FAILED",
    }




def _get_next_translation_batch(
    scheduler: dict,
    scheduler_lock: Lock,
    stop_event: Event,
    consumer_id: str,
) -> Optional[list[dict]]:
    """
    Return the next pending batch only if this bot is enabled.
    Active batches are never duplicated or assigned concurrently.
    """

    with scheduler_lock:

        if stop_event.is_set():
            return None

        if consumer_id in scheduler["disabled_bots"]:
            return None

        if not scheduler["pending_batches"]:
            return None

        return scheduler["pending_batches"].pop(0)



def _translate_worker(
    job_id: str,
    first_batch: list[dict],
    scheduler: dict,
    scheduler_lock: Lock,
    stop_event: Event,
    consumer_id: str,
) -> list[dict]:
    """
    Process batches sequentially.

    I_NEED_TO_RETRY permits exactly one retry on the same bot.
    Any other unsuccessful result disables this bot for the cycle.
    The failed batch is returned to the shared pending queue.
    """

    results = []
    batch = first_batch
    first_batch_started = False

    while batch is not None:

        with scheduler_lock:
            if consumer_id in scheduler["disabled_bots"]:
                break

        batch_id = make_batch_id(batch)
        is_initial_batch = not first_batch_started
        first_batch_started = True

        if not is_initial_batch:
            record_bot_event(
                job_id, batch_id, consumer_id, "BATCH_ASSIGNED"
            )
            record_job_event(
                job_id, "BATCH_ASSIGNED", consumer_id, batch_id
            )

        record_bot_event(
            job_id, batch_id, consumer_id, "BATCH_RECEIVED"
        )
        record_job_event(
            job_id, "BATCH_RECEIVED", consumer_id, batch_id
        )

        if is_initial_batch and consumer_id == "bot1":
            log_model_usage(
                consumer="bot1",
                model="first_batch_received",
                provider="system",
                value="BOT1_BATCH",
            )

        try:
            result = translate_batch(
                job_id=job_id,
                batch=batch,
                consumer_id=consumer_id,
            )

            status = result.get("status")

            if status == "JOB_INACTIVE":
                break

            # Exactly one sequential retry, using the same bot/model.
            if status == "I_NEED_TO_RETRY":
                record_bot_event(
                    job_id, batch_id, consumer_id, "BATCH_RETRY"
                )
                record_job_event(
                    job_id, "BATCH_RETRY", consumer_id, batch_id
                )

                result = translate_batch(
                    job_id=job_id,
                    batch=batch,
                    consumer_id=consumer_id,
                )

                status = result.get("status")

            if status != "TRANSLATED_OK":
                results.append(result)

                record_bot_event(
                    job_id, batch_id, consumer_id, "BATCH_FAILED"
                )
                record_job_event(
                    job_id, "BATCH_FAILED", consumer_id, batch_id
                )

                # Disable this bot and release the failed batch.
                with scheduler_lock:
                    scheduler["disabled_bots"].add(consumer_id)
                    scheduler["pending_batches"].insert(0, batch)

                record_bot_event(
                    job_id, batch_id, consumer_id, "BATCH_RELEASED"
                )
                record_job_event(
                    job_id, "BATCH_RELEASED", consumer_id, batch_id
                )

                print(
                    "[TRANSLATION BOT DISABLED] "
                    f"worker={consumer_id} "
                    f"status={status} "
                    f"batch={batch_id}"
                )
                break

            results.append(result)

            print(
                "[TRANSLATION BATCH] "
                f"worker={consumer_id} "
                f"saved={result['saved_count']}/"
                f"{result['requested_count']} "
                f"missing={result['missing_ids']}"
            )

        except Exception as exc:

            record_bot_event(
                job_id, batch_id, consumer_id, "BATCH_FAILED"
            )
            record_job_event(
                job_id, "BATCH_FAILED", consumer_id, batch_id
            )

            # Any request/processing exception disables this bot
            # for the remainder of the current cycle.
            with scheduler_lock:
                scheduler["disabled_bots"].add(consumer_id)
                scheduler["pending_batches"].insert(0, batch)

            record_bot_event(
                job_id, batch_id, consumer_id, "BATCH_RELEASED"
            )
            record_job_event(
                job_id, "BATCH_RELEASED", consumer_id, batch_id
            )

            print(
                "[TRANSLATION BOT DISABLED] "
                f"worker={consumer_id}: {exc}"
            )

            results.append({
                "consumer_id": consumer_id,
                "saved_count": 0,
                "error": str(exc),
                "status": "ERROR",
            })

            break

        batch = _get_next_translation_batch(
            scheduler,
            scheduler_lock,
            stop_event,
            consumer_id,
        )

    record_bot_event(
        job_id, "", consumer_id, "BOT_IDLE"
    )
    record_job_event(
        job_id, "BOT_IDLE", consumer_id
    )

    return results



def _finalize_translation_job(job_id: str) -> dict:
    """
    Build final files only after every segment is translated.
    """

    with get_connection() as conn:
        job = conn.execute(
            """
            SELECT status
            FROM jobs
            WHERE id = ?
            """,
            (job_id,),
        ).fetchone()

        document = conn.execute(
            """
            SELECT cooked_content
            FROM documents
            WHERE job_id = ?
            """,
            (job_id,),
        ).fetchone()

        rows = conn.execute(
            """
            SELECT
                sequence,
                start_offset,
                end_offset,
                translated_text,
                status
            FROM segments
            WHERE job_id = ?
            ORDER BY sequence ASC
            """,
            (job_id,),
        ).fetchall()

    if job is None:
        raise ValueError(f"Job not found: {job_id}")

    if job["status"] != "TRANSLATING":
        raise RuntimeError(
            f"Job is not in TRANSLATING state: {job['status']}"
        )

    if document is None or document["cooked_content"] is None:
        raise ValueError("Cooked document not found.")

    pending = [
        row["sequence"]
        for row in rows
        if (
            row["status"] != "TRANSLATED"
            or not isinstance(row["translated_text"], str)
            or not row["translated_text"].strip()
        )
    ]

    if pending:
        return {
            "job_id": job_id,
            "status": "IN_PROGRESS",
            "pending_segments": pending,
            "translated_segments": len(rows) - len(pending),
            "total_segments": len(rows),
        }

    translated_content = document["cooked_content"]

    for row in reversed(rows):
        translated_content = (
            translated_content[:row["start_offset"]]
            + row["translated_text"]
            + translated_content[row["end_offset"]:]
        )

    theory_content, log_content = split_persian_documents(
        translated_content
    )

    output_dir = TRANSLATIONS_DIR / job_id
    output_dir.mkdir(parents=True, exist_ok=True)

    translated_path = output_dir / "translated.md"
    theory_path = output_dir / "debate_theory.md"
    log_path = output_dir / "room_log.md"

    translated_path.write_text(
        translated_content,
        encoding="utf-8",
    )
    theory_path.write_text(
        theory_content,
        encoding="utf-8",
    )
    log_path.write_text(
        log_content,
        encoding="utf-8",
    )

    now = utc_now()

    with get_connection() as conn:
        # Recheck completeness immediately before committing.
        remaining = conn.execute(
            """
            SELECT COUNT(*)
            FROM segments
            WHERE job_id = ?
              AND (
                    status != 'TRANSLATED'
                    OR translated_text IS NULL
                    OR TRIM(translated_text) = ''
              )
            """,
            (job_id,),
        ).fetchone()[0]

        if remaining:
            return {
                "job_id": job_id,
                "status": "IN_PROGRESS",
                "pending_count": remaining,
            }

        result = conn.execute(
            """
            UPDATE documents
            SET
                translated_content = ?,
                translated_at = ?,
                translated_path = ?,
                theory_path = ?,
                log_path = ?
            WHERE job_id = ?
            """,
            (
                translated_content,
                now,
                str(translated_path),
                str(theory_path),
                str(log_path),
                job_id,
            ),
        )

        if result.rowcount != 1:
            raise RuntimeError(
                "Could not save final translated document."
            )

        result = conn.execute(
            """
            UPDATE jobs
            SET
                status = 'COMPLETED',
                updated_at = ?,
                finished_at = ?,
                error = NULL
            WHERE id = ?
              AND status = 'TRANSLATING'
            """,
            (now, now, job_id),
        )

        if result.rowcount != 1:
            raise RuntimeError(
                "Could not mark translation job as COMPLETED."
            )
            
    trim_gateway_log()
    
    return {
        "job_id": job_id,
        "status": "COMPLETED",
        "translated_segments": len(rows),
        "translated_path": str(translated_path),
        "theory_path": str(theory_path),
        "log_path": str(log_path),
    }




def resume_translation_job(job_id: str) -> dict:
    """
    Start or resume translation until no pending segment remains.

    A manual Resume can recover a job left in TRANSLATING state.
    Already translated segments are never sent again.
    """

    if not claim_translation_job(job_id):
        return {
            "job_id": job_id,
            "status": "NOT_CLAIMED",
        }

    log_model_usage(
        consumer="translator",
        model="resume_started",
        provider="system",
        value="RESUME",
    )
    cycle = 0

    try:
        while True:

            # Stop immediately if this job no longer exists
            # or is no longer in TRANSLATING state.
            if not is_job_active(job_id):
                return {
                    "job_id": job_id,
                    "status": "JOB_INACTIVE",
                }

            cycle += 1

            pending = get_pending_translation_segments(job_id)

            if not pending:
                result = _finalize_translation_job(job_id)

                if result["status"] == "COMPLETED":
                    print(
                        f"[TRANSLATION COMPLETE] job={job_id}"
                    )
                    return result

                # A concurrent change left pending parts.
                time.sleep(3)
                continue

            batches = partition_segments(pending)

            if not batches:
                # Defensive: pending rows must be retried,
                # never finalized as a completed translation.
                print(
                    "[TRANSLATION WAIT] "
                    f"job={job_id}: pending rows produced no batches."
                )
                time.sleep(3)
                continue


            before_count = len(pending)
            ## bot_count = min(15, len(batches))
            active_bot_ids = list(FIXED_BOT_MODELS)

            if not active_bot_ids:
                raise RuntimeError("No fixed bot models configured for translation.")

            bot_count = min(len(active_bot_ids), len(batches))
            active_bot_ids = active_bot_ids[:bot_count]

            scheduler = {
                "pending_batches": list(batches[bot_count:]),
                "active_batches": {},
            }

            # Register the batches initially assigned to workers.
            for index, batch in enumerate(batches[:bot_count]):

                batch_key = tuple(
                    item["part_id"] for item in batch
                )

                scheduler["active_batches"][batch_key] = {
                    "batch": batch,
                    "attempts_started": 1,
                    "active_count": 1,
                }

                consumer_id = active_bot_ids[index]
                batch_id = make_batch_id(batch)

                record_bot_event(
                    job_id, batch_id, consumer_id, "BATCH_ASSIGNED"
                )
                record_job_event(
                    job_id, "BATCH_ASSIGNED", consumer_id, batch_id
                )

            scheduler_lock = Lock()


            print(
                "[TRANSLATION CYCLE] "
                f"job={job_id} cycle={cycle} "
                f"pending={before_count} "
                f"batches={len(batches)} "
                f"workers={bot_count}"
            )


            stop_event = Event()
            
            started_bots = start_translation_bots()
            
            log_model_usage(
                consumer="translator",
                model=f"bots_started_{started_bots}",
                provider="system",
                value="BOTS_ON",
            )
            
            executor = ThreadPoolExecutor(
                max_workers=bot_count
            )

            futures = []

            for index, consumer_id in enumerate(active_bot_ids):
                futures.append(
                    executor.submit(
                        _translate_worker,
                        job_id,
                        batches[index],
                        scheduler,
                        scheduler_lock,
                        stop_event,
                        consumer_id,
                    )
                )

            remaining_futures = set(futures)

            try:
                while remaining_futures:

                    # Stop if the job was deleted or deactivated.
                    if not is_job_active(job_id):
                        return {
                            "job_id": job_id,
                            "status": "JOB_INACTIVE",
                        }

                    # Check whether every segment is translated.
                    pending_now = get_pending_translation_segments(
                        job_id
                    )

                    if not pending_now:
                        print(
                            "[TRANSLATION ALL SEGMENTS READY] "
                            f"job={job_id}"
                        )

                        # Prevent workers from taking more batches.
                        # stop_event.set()

                        # Finalize without waiting for slow workers.
                        result = _finalize_translation_job(job_id)

                        executor.shutdown(
                            wait=False,
                            cancel_futures=True,
                        )

                        if result["status"] == "COMPLETED":
                            print(
                                f"[TRANSLATION COMPLETE] job={job_id}"
                            )
                            return result

                        # Defensive: if completeness changed,
                        # start another translation cycle.
                        break

                    done, remaining_futures = wait(
                        remaining_futures,
                        timeout=0.5,
                        return_when=FIRST_COMPLETED,
                    )

                    for future in done:
                        try:
                            future.result()
                        except Exception as exc:
                            print(
                                "[TRANSLATION WORKER ERROR] "
                                f"job={job_id}: {exc}"
                            )

            finally:
                # If workers have already finished, this returns
                # immediately. Otherwise, they continue in background.
                executor.shutdown(
                    wait=not bool(remaining_futures),
                    cancel_futures=True,
                )


            after_pending = get_pending_translation_segments(job_id)
            after_count = len(after_pending)

            print(
                "[TRANSLATION PROGRESS] "
                f"job={job_id} "
                f"translated={before_count - after_count} "
                f"remaining={after_count}"
            )

            if after_count == 0:
                continue

            if after_count >= before_count:
                # No progress: retry the still-pending parts.
                # This is intentionally unbounded.
                print(
                    "[TRANSLATION RETRY] "
                    f"job={job_id}: no progress; retrying in 3 seconds."
                )
                time.sleep(3)

    except Exception as exc:
        # Unexpected orchestration/database errors are visible.
        # The job remains resumable.
        fail_job(job_id, str(exc))

        return {
            "job_id": job_id,
            "status": "FAILED",
            "error": str(exc),
            "resume_available": True,
        }
   


# ============================================================
# INITIALIZE DATABASE ON IMPORT
# ============================================================

init_db()


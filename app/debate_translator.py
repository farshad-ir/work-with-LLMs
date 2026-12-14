
"""
Debate Translator
-----------------
Phase 1: SQLite job queue and document storage.

Database:
    app/translation.db

Job lifecycle:
    QUEUED -> PROCESSING -> COOKED
                         -> FAILED
"""

from __future__ import annotations

import json
import re
import hashlib
import sqlite3
import uuid

from datetime import datetime, timezone
from pathlib import Path
from typing import Optional


# ============================================================
# CONFIGURATION
# ============================================================

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "translation.db"

POLL_INTERVAL = 2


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
            """
        )


        # Database migration for translation results.
        document_columns = {
            row["name"]
            for row in conn.execute(
                "PRAGMA table_info(documents)"
            ).fetchall()
        }

        if "translated_content" not in document_columns:
            conn.execute(
                "ALTER TABLE documents ADD COLUMN translated_content TEXT"
            )

        if "translated_at" not in document_columns:
            conn.execute(
                "ALTER TABLE documents ADD COLUMN translated_at TEXT"
            )

        if "translated_path" not in document_columns:
            conn.execute(
                "ALTER TABLE documents ADD COLUMN translated_path TEXT"
            )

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
    """
    Submit a completed debate to the translator queue.

    Returns:
        job_id
    """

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

        conn.execute(
            """
            INSERT INTO jobs (
                id,
                source_name,
                content_hash,
                status,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, 'QUEUED', ?, ?)
            """,
            (
                job_id,
                source_name,
                content_hash,
                now,
                now,
            ),
        )

        conn.execute(
            """
            INSERT INTO documents (
                job_id,
                raw_content,
                created_at
            )
            VALUES (?, ?, ?)
            """,
            (
                job_id,
                raw_content,
                now,
            ),
        )

    return job_id


# ============================================================
# CLAIM NEXT JOB
# ============================================================

def claim_next_job() -> Optional[dict]:
    """
    Atomically claim the oldest QUEUED job.

    Returns:
        Job dictionary, or None if queue is empty.
    """

    with get_connection() as conn:

        conn.execute("BEGIN IMMEDIATE")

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
# EXTRACT TRANSLATABLE PARAGRAPHS
# ============================================================

MIN_TRANSLATION_WORDS = 8


def count_words(text: str) -> int:
    """Count words, including common hyphenated expressions."""

    return len(
        re.findall(
            r"\b[\w]+(?:['’\-][\w]+)*\b",
            text,
            flags=re.UNICODE,
        )
    )


def extract_translation_segments(markdown: str) -> list[dict]:
    """
    Extract ordinary Markdown paragraphs containing at least
    MIN_TRANSLATION_WORDS words.

    Excluded:
        - Headings
        - Tables
        - Record headers
        - Code blocks
        - Lists
        - Blockquotes
        - HTML/structural blocks

    Offsets refer to the exact cooked Markdown string.
    """

    lines = markdown.splitlines(keepends=True)

    protected = []
    inside_code = False

    for line in lines:
        stripped = line.strip()

        if re.match(r"^(```|~~~)", stripped):
            protected.append(True)
            inside_code = not inside_code
            continue

        is_protected = inside_code

        if re.match(r"^#{1,6}\s", stripped):
            is_protected = True

        elif re.match(r"^\[\d+\]\s*\|", stripped):
            is_protected = True

        elif stripped.startswith("|"):
            is_protected = True

        elif re.match(r"^(?:[-+*]\s+|\d+[.)]\s+)", stripped):
            is_protected = True

        elif stripped.startswith(">"):
            is_protected = True

        elif re.match(r"^(---+|\*\*\*+|___+)$", stripped):
            is_protected = True

        elif stripped.startswith("<"):
            is_protected = True

        protected.append(is_protected)

    segments = []

    current_lines = []
    current_start = None
    current_end = None
    current_protected = False

    offset = 0

    def flush_block():
        nonlocal current_lines
        nonlocal current_start
        nonlocal current_end
        nonlocal current_protected

        if not current_lines:
            return

        source_text = "".join(current_lines).rstrip("\r\n")

        if not current_protected:
            word_count = count_words(source_text)

            if word_count >= MIN_TRANSLATION_WORDS:
                segments.append({
                    "start_offset": current_start,
                    "end_offset": current_end,
                    "source_text": source_text,
                    "word_count": word_count,
                })

        current_lines = []
        current_start = None
        current_end = None
        current_protected = False

    for index, line in enumerate(lines):

        content = line.rstrip("\r\n")
        line_length = len(line)

        if not content.strip():
            flush_block()
            offset += line_length
            continue

        if current_start is None:
            current_start = offset

        current_lines.append(line)

        current_end = offset + len(content)

        if protected[index]:
            current_protected = True

        offset += line_length

    flush_block()

    return segments

# ============================================================
# PROCESS NEXT QUEUED JOB
# ============================================================

def process_next_job():
    """
    Claim and cook one queued debate.

    Returns:
        job_id if processed
        None if queue is empty
    """

    job = claim_next_job()

    if job is None:
        return None

    job_id = job["id"]

    try:
        cooked, converted, preserved = source_to_markdown(
            job["raw_content"]
        )
        
        segments = extract_translation_segments(cooked)
        
        complete_job(
            job_id=job_id,
            cooked_content=cooked,
            segments=segments,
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

def build_translation_prompt(source_text: str) -> str:

    return (
        TRANSLATION_CONTEXT
        + "\n\n"
        + TRANSLATION_TASK
        + "\n\n"
        + "Translate ONLY the following extracted paragraph.\n"
        + "Do not translate any other part of the document.\n"
        + "Return only the Persian translation.\n\n"
        + source_text
    )


# ============================================================
# TRANSLATE ONE COMPLETE JOB
# ============================================================

def translate_job(job_id: str) -> dict:
    """
    Translate segments sequentially.

    Exactly one consult_mt5 call is active at a time.
    The next segment starts only after the previous result
    has been saved successfully.
    """

    from app.mt5_thinker_room import consult_mt5

    with get_connection() as conn:

        job = conn.execute(
            """
            SELECT
                jobs.id,
                jobs.source_name,
                jobs.status,
                documents.cooked_content

            FROM jobs

            JOIN documents
                ON documents.job_id = jobs.id

            WHERE jobs.id = ?
            """,
            (job_id,),
        ).fetchone()

        if job is None:
            raise ValueError(f"Unknown job: {job_id}")

        if job["status"] != "COOKED":
            raise ValueError(
                f"Job must be COOKED, got {job['status']}"
            )

        if not job["cooked_content"]:
            raise ValueError("Cooked document is empty.")

        cooked_content = job["cooked_content"]
        source_name = job["source_name"]

        conn.execute(
            """
            UPDATE jobs
            SET status = 'TRANSLATING',
                updated_at = ?,
                error = NULL
            WHERE id = ?
            """,
            (utc_now(), job_id),
        )

    try:

        # ----------------------------------------------------
        # Sequential translation
        # ----------------------------------------------------

        while True:

            with get_connection() as conn:

                segment = conn.execute(
                    """
                    SELECT *
                    FROM segments
                    WHERE job_id = ?
                      AND status = 'PENDING'
                    ORDER BY sequence ASC
                    LIMIT 1
                    """,
                    (job_id,),
                ).fetchone()

                if segment is None:
                    break

                segment_id = segment["id"]

                conn.execute(
                    """
                    UPDATE segments
                    SET status = 'PROCESSING'
                    WHERE id = ?
                    """,
                    (segment_id,),
                )

            # Only one request is sent at a time.
            prompt = build_translation_prompt(
                segment["source_text"]
            )

            result = consult_mt5({
                "question": prompt
            })

            if not isinstance(result, dict):
                raise RuntimeError(
                    "consult_mt5 returned an invalid result."
                )

            if not result.get("success"):
                raise RuntimeError(
                    "consult_mt5 did not report success."
                )

            translated_text = result.get("answer")
            model_key = result.get("model_key")

            if not isinstance(translated_text, str):
                raise RuntimeError(
                    "Translation answer is not text."
                )

            translated_text = translated_text.strip()

            if not translated_text:
                raise RuntimeError(
                    f"Empty translation for segment {segment['sequence']}"
                )

            if not model_key:
                raise RuntimeError(
                    "The model_key was not returned."
                )

            # Save before requesting the next segment.
            with get_connection() as conn:

                conn.execute(
                    """
                    UPDATE segments

                    SET
                        translated_text = ?,
                        model_key = ?,
                        status = 'TRANSLATED'

                    WHERE id = ?
                    """,
                    (
                        translated_text,
                        str(model_key),
                        segment_id,
                    ),
                )

            print(
                f"[TRANSLATION] "
                f"Part {segment['sequence'] + 1} "
                f"completed | Model: {model_key}"
            )

        # ----------------------------------------------------
        # Reconstruct the complete Persian document
        # ----------------------------------------------------

        with get_connection() as conn:

            rows = conn.execute(
                """
                SELECT *
                FROM segments
                WHERE job_id = ?
                ORDER BY sequence ASC
                """,
                (job_id,),
            ).fetchall()

        translated_content = cooked_content

        # Apply replacements from the end to preserve offsets.
        for segment in reversed(rows):

            if segment["status"] != "TRANSLATED":
                raise RuntimeError(
                    f"Segment {segment['sequence']} "
                    "has not been translated."
                )

            translated_content = (
                translated_content[:segment["start_offset"]]
                + segment["translated_text"]
                + translated_content[segment["end_offset"]:]
            )

        # ----------------------------------------------------
        # Collect unique model names in first-use order
        # ----------------------------------------------------

        used_models = []
        seen_models = set()

        for segment in rows:

            model_key = segment["model_key"]

            if model_key and model_key not in seen_models:
                seen_models.add(model_key)
                used_models.append(model_key)

        # ----------------------------------------------------
        # Insert model list below document identity
        # and before the first debate record
        # ----------------------------------------------------

        first_record = re.search(
            r"(?m)^\[\d+\]\s*\|",
            translated_content,
        )

        if first_record is None:
            raise RuntimeError(
                "Could not locate the first debate record."
            )

        model_section = (
            "## Persian Translation Models\n\n"
            + "\n".join(
                f"- `{model}`"
                for model in used_models
            )
            + "\n\n"
        )

        translated_content = (
            translated_content[:first_record.start()]
            + model_section
            + translated_content[first_record.start():]
        )

        # ----------------------------------------------------
        # Write final file beside source file
        # ----------------------------------------------------

        source_path = Path(source_name)

        if not source_path.is_absolute():
            source_path = BASE_DIR.parent / source_path

        output_path = source_path.with_name(
            source_path.stem + "_FA" + source_path.suffix
        )

        output_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        temporary_path = output_path.with_name(
            output_path.name + ".tmp"
        )

        temporary_path.write_text(
            translated_content,
            encoding="utf-8",
            newline="",
        )

        temporary_path.replace(output_path)

        # ----------------------------------------------------
        # Mark job as translated
        # ----------------------------------------------------

        now = utc_now()

        with get_connection() as conn:

            conn.execute(
                """
                UPDATE documents

                SET
                    translated_content = ?,
                    translated_at = ?,
                    translated_path = ?

                WHERE job_id = ?
                """,
                (
                    translated_content,
                    now,
                    str(output_path),
                    job_id,
                ),
            )

            conn.execute(
                """
                UPDATE jobs

                SET
                    status = 'TRANSLATED',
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

        return {
            "job_id": job_id,
            "status": "TRANSLATED",
            "source_name": source_name,
            "output_path": str(output_path),
            "translated_segments": len(rows),
            "models_used": used_models,
        }

    except Exception as exc:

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
                  AND status = 'TRANSLATING'
                """,
                (
                    str(exc),
                    utc_now(),
                    utc_now(),
                    job_id,
                ),
            )

        raise

# ============================================================
# INITIALIZE DATABASE ON IMPORT
# ============================================================

init_db()


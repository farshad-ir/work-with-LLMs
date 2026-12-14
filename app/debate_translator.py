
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
TRANSLATION_BATCH_COUNT = 6


def count_words(text: str) -> int:
    return len(re.findall(
        r"\b[\w]+(?:['’\-][\w]+)*\b",
        text,
        flags=re.UNICODE,
    ))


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
    batch_count: int = TRANSLATION_BATCH_COUNT,
) -> list[list[dict]]:

    count = len(segments)

    if count == 0:
        return []

    groups = min(batch_count, count)

    # Character count is our approximate token-volume measure.
    weights = [
        max(1, len(item["source_text"]))
        for item in segments
    ]

    prefix = [0]

    for weight in weights:
        prefix.append(prefix[-1] + weight)

    target = prefix[-1] / groups

    dp = [
        [float("inf")] * (count + 1)
        for _ in range(groups + 1)
    ]

    previous = [
        [None] * (count + 1)
        for _ in range(groups + 1)
    ]

    dp[0][0] = 0.0

    for group in range(1, groups + 1):
        for end in range(group, count + 1):
            for start in range(group - 1, end):

                batch_size = prefix[end] - prefix[start]

                cost = (
                    dp[group - 1][start]
                    + (batch_size - target) ** 2
                )

                if cost < dp[group][end]:
                    dp[group][end] = cost
                    previous[group][end] = start

    boundaries = []
    end = count

    for group in range(groups, 0, -1):
        start = previous[group][end]
        boundaries.append((start, end))
        end = start

    boundaries.reverse()

    return [
        segments[start:end]
        for start, end in boundaries
    ]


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


def build_batch_translation_prompt(items: list[dict]) -> str:

    payload = [
        {
            "id": item["part_id"],
            "text": item["source_text"],
        }
        for item in items
    ]

    return (
        TRANSLATION_CONTEXT
        + "\n\n"
        + TRANSLATION_TASK
        + "\n\n"
        + "BATCH TRANSLATION INSTRUCTIONS\n"
        + "Translate the natural-language text in EVERY item.\n"
        + "Do not omit, summarize, merge, or reorder any item.\n"
        + "Keep each id exactly unchanged.\n"
        + "Return ONLY a valid JSON array.\n"
        + 'Format: [{"id": 1, "translation": "Persian text"}]\n'
        + "Return one object for each input id.\n"
        + "Preserve Markdown emphasis and internal line breaks.\n"
        + "Preserve technical identifiers, prices, timestamps,\n"
        + "symbols, commands, and model names.\n"
        + "Do not add explanations or Markdown fences.\n\n"
        + json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
        )
    )


def translate_job(job_id: str) -> dict:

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
            JOIN documents ON documents.job_id = jobs.id
            WHERE jobs.id = ?
            """,
            (job_id,),
        ).fetchone()

        if job is None:
            raise ValueError(f"Unknown job: {job_id}")

        if job["status"] not in (
            "COOKED",
            "TRANSLATING",
            "FAILED",
        ):
            raise ValueError(
                f"Invalid job status: {job['status']}"
            )

        cooked_content = job["cooked_content"]
        source_name = job["source_name"]

        if not cooked_content:
            raise ValueError("Cooked document is empty.")

        # Reset only unfinished requests.
        # Already translated parts remain untouched.
        conn.execute(
            """
            UPDATE segments
            SET status = 'PENDING'
            WHERE job_id = ?
              AND status = 'PROCESSING'
            """,
            (job_id,),
        )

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

        all_segments = [
            dict(row)
            for row in conn.execute(
                """
                SELECT sequence, start_offset, end_offset,
                       source_text, status
                FROM segments
                WHERE job_id = ?
                ORDER BY sequence
                """,
                (job_id,),
            ).fetchall()
        ]

    batches = partition_segments(all_segments, 6)

    if not batches:
        raise RuntimeError("No translation segments found.")

    batch_report = []

    try:

        for batch_number, batch in enumerate(batches, start=1):

            first_sequence = batch[0]["sequence"]
            last_sequence = batch[-1]["sequence"]

            batch_chars = sum(
                len(item["source_text"])
                for item in batch
            )

            batch_words = sum(
                count_words(item["source_text"])
                for item in batch
            )

            batch_report.append({
                "batch": batch_number,
                "parts": len(batch),
                "characters": batch_chars,
                "words": batch_words,
            })

            print(
                f"[TRANSLATION] Batch {batch_number}/6 "
                f"| Parts: {len(batch)} "
                f"| Characters: {batch_chars} "
                f"| Words: {batch_words}"
            )

            # If a response was truncated, this loop sends
            # only the parts that have not been saved yet.
            while True:

                with get_connection() as conn:

                    pending_rows = conn.execute(
                        """
                        SELECT sequence, source_text
                        FROM segments
                        WHERE job_id = ?
                          AND sequence BETWEEN ? AND ?
                          AND status != 'TRANSLATED'
                        ORDER BY sequence
                        """,
                        (
                            job_id,
                            first_sequence,
                            last_sequence,
                        ),
                    ).fetchall()

                    if not pending_rows:
                        break

                    pending_items = [
                        {
                            "part_id": int(row["sequence"]) + 1,
                            "sequence": int(row["sequence"]),
                            "source_text": row["source_text"],
                        }
                        for row in pending_rows
                    ]

                    conn.execute(
                        """
                        UPDATE segments
                        SET status = 'PROCESSING'
                        WHERE job_id = ?
                          AND sequence BETWEEN ? AND ?
                          AND status != 'TRANSLATED'
                        """,
                        (
                            job_id,
                            first_sequence,
                            last_sequence,
                        ),
                    )

                result = consult_mt5({
                    "question": build_batch_translation_prompt(
                        pending_items
                    )
                })

                if not isinstance(result, dict):
                    raise RuntimeError("Invalid Gateway result.")

                if not result.get("success"):
                    raise RuntimeError(
                        f"Gateway failed in batch {batch_number}"
                    )

                answer = result.get("answer")
                model_key = result.get("model_key")

                if not isinstance(answer, str) or not model_key:
                    raise RuntimeError(
                        "Invalid translation answer or missing model_key."
                    )

                print(
                    f"[TRANSLATION DEBUG] "
                    f"Batch: {batch_number} | "
                    f"Answer chars: {len(answer)} | "
                    f"Finish: {result.get('finish_reason')} | "
                    f"Usage: {result.get('usage')} | "
                    f"Preview: {answer[:500]!r}"
                )

                requested_ids = {
                    item["part_id"]
                    for item in pending_items
                }

                saved_ids = set()
                save_rows = []

                for item in parsed_items:

                    try:
                        part_id = int(item.get("id"))
                    except (TypeError, ValueError):
                        continue

                    if (
                        part_id not in requested_ids
                        or part_id in saved_ids
                    ):
                        continue

                    translated_text = item.get("translation")

                    if not isinstance(translated_text, str):
                        continue

                    translated_text = translated_text.strip()

                    if not translated_text:
                        continue

                    saved_ids.add(part_id)

                    save_rows.append((
                        translated_text,
                        str(model_key),
                        job_id,
                        part_id - 1,
                    ))

                if not save_rows:
                    raise RuntimeError(
                        f"Batch {batch_number}: no complete JSON "
                        f"translation objects were received. "
                        f"Answer chars={len(answer)}, "
                        f"finish_reason={result.get('finish_reason')}, "
                        f"usage={result.get('usage')}, "
                        f"preview={answer[:1000]!r}"
                    )

                # Save all complete translations immediately.
                with get_connection() as conn:

                    conn.executemany(
                        """
                        UPDATE segments
                        SET translated_text = ?,
                            model_key = ?,
                            status = 'TRANSLATED'
                        WHERE job_id = ?
                          AND sequence = ?
                        """,
                        save_rows,
                    )

                for part_id in sorted(saved_ids):
                    print(
                        f"[TRANSLATION] Part {part_id} completed "
                        f"| Model: {model_key}"
                    )

                remaining = len(pending_items) - len(saved_ids)

                if remaining:
                    print(
                        f"[TRANSLATION] Batch {batch_number}: "
                        f"{remaining} parts remain."
                    )

        # Reconstruct the document.
        with get_connection() as conn:

            rows = conn.execute(
                """
                SELECT *
                FROM segments
                WHERE job_id = ?
                ORDER BY sequence
                """,
                (job_id,),
            ).fetchall()

        translated_content = cooked_content

        for segment in reversed(rows):

            if segment["status"] != "TRANSLATED":
                raise RuntimeError(
                    f"Part {segment['sequence'] + 1} is incomplete."
                )

            translated_content = (
                translated_content[:segment["start_offset"]]
                + segment["translated_text"]
                + translated_content[segment["end_offset"]:]
            )

        # Collect unique models.
        used_models = []
        seen_models = set()

        for segment in rows:

            model_key = segment["model_key"]

            if model_key and model_key not in seen_models:
                seen_models.add(model_key)
                used_models.append(model_key)

        first_record = re.search(
            r"(?m)^\[\d+\]\s*\|",
            translated_content,
        )

        if first_record is None:
            raise RuntimeError("First debate record not found.")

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

        # Write final file.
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

        now = utc_now()

        with get_connection() as conn:

            conn.execute(
                """
                UPDATE documents
                SET translated_content = ?,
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
                SET status = 'TRANSLATED',
                    updated_at = ?,
                    finished_at = ?,
                    error = NULL
                WHERE id = ?
                """,
                (now, now, job_id),
            )

        return {
            "job_id": job_id,
            "status": "TRANSLATED",
            "source_name": source_name,
            "output_path": str(output_path),
            "translated_segments": len(rows),
            "batches": batch_report,
            "models_used": used_models,
        }

    except Exception as exc:

        with get_connection() as conn:

            conn.execute(
                """
                UPDATE jobs
                SET status = 'FAILED',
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
            prompt = build_batch_translation_prompt(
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


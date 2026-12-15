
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
from concurrent.futures import ThreadPoolExecutor, as_completed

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

        if "theory_path" not in document_columns:
            conn.execute(
                "ALTER TABLE documents ADD COLUMN theory_path TEXT"
            )

        if "log_path" not in document_columns:
            conn.execute(
                "ALTER TABLE documents ADD COLUMN log_path TEXT"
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

    Rules:

    THEORY:
        - Shared preamble and metadata.
        - BUYER MESSAGE records, including their bodies.
        - SELLER MESSAGE records, including their bodies.
        - CRITIC FINAL_RESULT records.

    LOG:
        - Shared preamble and metadata.
        - All operational records.
        - BUYER/SELLER MESSAGE headers, without their bodies.
        - CRITIC FINAL_RESULT records.

    Record sequence numbers, headers and ordering are preserved.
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

    for record in records:

        role = record["role"]
        event = record["event"]

        header = record["header"]
        body = record["body"]

        is_debate_message = (
            role in ("BUYER", "SELLER")
            and event == "MESSAGE"
        )

        is_final_result = (
            role == "CRITIC"
            and event == "FINAL_RESULT"
        )

        # THEORY:
        # Keep participant messages and final conclusion.
        if is_debate_message or is_final_result:
            theory.append(header)
            theory.extend(body)

        # LOG:
        # Keep every operational record.
        # Participant message bodies are deliberately omitted.
        if is_debate_message:
            room_log.append(header)
            room_log.append("\n")
        else:
            room_log.append(header)
            room_log.extend(body)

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

def process_batch(batch_number, batch, consumer_id):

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

    batches = partition_segments(all_segments)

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
                f"[TRANSLATION] Batch {batch_number}/{len(batches)} "
                f"| Parts: {len(batch)} "
                f"| Characters: {batch_chars} "
                f"| Words: {batch_words}"
            )


            # Keep the conversation and recovery counter for the
            # entire batch, not for each iteration of the while loop.
            conversation = []
            MAX_RECOVERY_ATTEMPTS = 5
            recovery_attempt = 0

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

                # Every request includes the current remaining items.
                current_prompt = build_batch_translation_prompt(
                    pending_items
                )

                conversation.append({
                    "role": "user",
                    "content": current_prompt,
                })

                # consult_mt5 currently sends only inquiry["question"].
                # Therefore serialize the complete conversation into
                # that question to preserve context across recovery calls.
                history_prompt = "\n\n".join(
                    (
                        "USER:\n" if message["role"] == "user"
                        else "ASSISTANT:\n"
                    ) + message["content"]
                    for message in conversation
                )

                result = consult_mt5(
                    {
                        "question": history_prompt,
                        "expected_part_ids": [
                            item["part_id"]
                            for item in pending_items
                        ],
                    },
                    consumer_id=consumer_id,
                )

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

                conversation.append({
                    "role": "assistant",
                    "content": answer if answer.strip()
                    else "[Empty response]",
                })

                parsed_items = parse_partial_json_array(answer)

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
                        translated_text = item.get("text")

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

                # Recovery belongs OUTSIDE the item-processing loop.
                # An empty or wholly invalid response triggers dialogue.
                if not save_rows:

                    if recovery_attempt >= MAX_RECOVERY_ATTEMPTS:
                        raise RuntimeError(
                            f"Batch {batch_number}: recovery failed after "
                            f"{MAX_RECOVERY_ATTEMPTS} attempts. "
                            f"Last answer chars={len(answer)}"
                        )

                    recovery_attempt += 1

                    print(
                        f"[TRANSLATION RECOVERY] "
                        f"Batch {batch_number} | "
                        f"Attempt {recovery_attempt}/"
                        f"{MAX_RECOVERY_ATTEMPTS} | "
                        f"Answer chars: {len(answer)}"
                    )

                    conversation.append({
                        "role": "user",
                        "content": (
                            "Your previous response was empty or did not "
                            "contain any valid translation objects.\n"
                            "Please briefly explain why you could not "
                            "provide a valid answer, then correct the problem.\n"
                            "Translate the requested items again.\n"
                            "Return ONLY a valid JSON array in this format:\n"
                            '[{"id": 1, "translation": "Persian text"}]\n'
                            "Preserve every original ID. Do not omit any item. "
                            "The original request and input items are included "
                            "in the conversation above."
                        ),
                    })

                    continue

                # Save every valid translation immediately.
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

        # ====================================================
        # WRITE COMPLETE PERSIAN TRANSLATION
        # ====================================================

        source_path = Path(source_name)

        if not source_path.is_absolute():
            source_path = BASE_DIR.parent / source_path

        output_path = source_path.with_name(
            source_path.stem + "_FA" + source_path.suffix
        )

        theory_path = source_path.with_name(
            source_path.stem + "_Theory_FA.md"
        )

        log_path = source_path.with_name(
            source_path.stem + "_Log_FA.md"
        )

        output_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        # Preserve the complete translation as the canonical
        # source for both separated documents.
        temporary_path = output_path.with_name(
            output_path.name + ".tmp"
        )

        temporary_path.write_text(
            translated_content,
            encoding="utf-8",
            newline="",
        )

        temporary_path.replace(output_path)

        # ====================================================
        # SPLIT INTO TWO PERSIAN DOCUMENTS
        # ====================================================

        theory_content, log_content = split_persian_documents(
            translated_content
        )

        # Write both documents through temporary files.
        theory_temp = theory_path.with_name(
            theory_path.name + ".tmp"
        )

        log_temp = log_path.with_name(
            log_path.name + ".tmp"
        )

        theory_temp.write_text(
            theory_content,
            encoding="utf-8",
            newline="",
        )

        log_temp.write_text(
            log_content,
            encoding="utf-8",
            newline="",
        )

        theory_temp.replace(theory_path)
        log_temp.replace(log_path)

        # ====================================================
        # SAVE ALL DOCUMENT PATHS IN SQLITE
        # ====================================================

        now = utc_now()

        with get_connection() as conn:

            conn.execute(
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
                    str(output_path),
                    str(theory_path),
                    str(log_path),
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
                (now, now, job_id),
            )

        return {
            "job_id": job_id,
            "status": "TRANSLATED",
            "source_name": source_name,
            "output_path": str(output_path),
            "theory_path": str(theory_path),
            "log_path": str(log_path),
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
# INITIALIZE DATABASE ON IMPORT
# ============================================================

init_db()


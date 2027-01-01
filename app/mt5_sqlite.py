import os
import re
import sqlite3
import json

from datetime import datetime, timezone
from pathlib import Path


PROJECT_DIR = Path(__file__).resolve().parent.parent

DB_PATH = Path(
    os.getenv(
        "MT5_SQLITE_DB",
        str(PROJECT_DIR / "data" / "mt5_market.sqlite3"),
    )
)

IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,31}$")

SUPPORTED_TYPES = {
    "TEXT",
    "INTEGER",
    "REAL",
    "NUMERIC",
    "BLOB",
}


def _connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")

    return conn

def _ensure_operation_table(conn):

    conn.execute("""
        CREATE TABLE IF NOT EXISTS mt5_operation_results (
            execution_id TEXT PRIMARY KEY,
            command TEXT NOT NULL,
            result_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)

def _record_operation(conn, execution_id, command, response):
    _ensure_operation_table(conn)

    result_json = json.dumps(
        response,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )

    created_at = datetime.now(timezone.utc).isoformat()

    conn.execute(
        """
        INSERT INTO mt5_operation_results (
            execution_id,
            command,
            result_json,
            created_at
        )
        VALUES (?, ?, ?, ?)
        """,
        (
            execution_id,
            command,
            result_json,
            created_at,
        ),
    )
    
def _validate_identifier(value):
    if not isinstance(value, str):
        raise ValueError("Identifier must be a string.")

    if not IDENTIFIER_PATTERN.fullmatch(value):
        raise ValueError(f"Invalid identifier: {value}")

    return value


def _get_table_columns(conn, table):
    table = _validate_identifier(table)

    rows = conn.execute(
        f"PRAGMA table_info('{table}')"
    ).fetchall()

    if not rows:
        raise ValueError(f"Table does not exist: {table}")

    return {
        row["name"]: row
        for row in rows
    }


def _make(payload, conn=None):
    table = _validate_identifier(payload.get("table"))

    columns = payload.get("columns")

    if not isinstance(columns, list) or not columns:
        raise ValueError(
            "MAKE requires a non-empty columns array."
        )

    definitions = [
        '"id" INTEGER PRIMARY KEY AUTOINCREMENT'
    ]

    column_names = []

    for column in columns:
        if not isinstance(column, dict):
            raise ValueError("Each column must be an object.")

        name = _validate_identifier(column.get("name"))

        if name.lower() == "id":
            raise ValueError("The id column is managed automatically.")

        if any(
            existing_name.lower() == name.lower()
            for existing_name in column_names
        ):
            raise ValueError(f"Duplicate column: {name}")

        column_names.append(name)

        column_type = str(column.get("type", "")).upper()

        if column_type not in SUPPORTED_TYPES:
            raise ValueError(
                f"Unsupported SQLite type: {column_type}"
            )

        definition = f'"{name}" {column_type}'

        if column.get("not_null", False):
            definition += " NOT NULL"

        definitions.append(definition)


    if table.lower() == "smallboxes":
        mapping_columns = [
            ("StartH1ID", "INTEGER"),
            ("EndH1ID", "INTEGER"),
            ("H1MappingError", "INTEGER"),
        ]

        for name, column_type in mapping_columns:
            if name.lower() not in {
                existing.lower() for existing in column_names
            }:
                column_names.append(name)
                definitions.append(
                    f'"{name}" {column_type}'
                )


    
    
    unique_groups = payload.get("unique", [])

    if not isinstance(unique_groups, list):
        raise ValueError("unique must be an array.")

    index_names = []
    index_definitions = []

    for group in unique_groups:
        if not isinstance(group, dict):
            raise ValueError("Each unique index must be an object.")

        index_name = _validate_identifier(group.get("name"))

        if any(
            existing.lower() == index_name.lower()
            for existing in index_names
        ):
            raise ValueError(
                f"Duplicate unique index name: {index_name}"
            )

        index_names.append(index_name)

        group_columns = group.get("columns")

        if not isinstance(group_columns, list) or not group_columns:
            raise ValueError(
                f"Unique index '{index_name}' "
                "requires a non-empty columns array."
            )

        validated = []

        for name in group_columns:
            name = _validate_identifier(name)

            matched_name = next(
                (
                    existing_name
                    for existing_name in column_names
                    if existing_name.lower() == name.lower()
                ),
                None,
            )

            if matched_name is None:
                raise ValueError(
                    f"Unknown column in unique index: {name}"
                )

            if any(
                existing.lower() == matched_name.lower()
                for existing in validated
            ):
                raise ValueError(
                    f"Duplicate column in unique index: {name}"
                )

            validated.append(matched_name)

        index_definitions.append(
            (index_name, validated)
        )

    sql = (
        f'CREATE TABLE "{table}" ('
        + ", ".join(definitions)
        + ")"
    )

    if conn is None:
        with _connect() as connection:
            return _make(payload, conn=connection)

    conn.execute("SAVEPOINT mt5_make")

    try:
        conn.execute(f'DROP TABLE IF EXISTS "{table}"')
        conn.execute(sql)

        for index_name, index_columns in index_definitions:
            index_sql = (
                f'CREATE UNIQUE INDEX "{index_name}" '
                f'ON "{table}" ('
                + ", ".join(
                    f'"{name}"' for name in index_columns
                )
                + ")"
            )

            conn.execute(index_sql)

        conn.execute("RELEASE SAVEPOINT mt5_make")

    except Exception:
        conn.execute("ROLLBACK TO SAVEPOINT mt5_make")
        conn.execute("RELEASE SAVEPOINT mt5_make")
        raise

    return {
        "table": table,
        "columns": ["id"] + list(column_names),
        "recreated": True,
    }


def _prepare_smallbox_h1_mapping(limit, conn=None):
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("limit must be a positive integer.")

    def _run(connection):
        h1_columns = _get_table_columns(connection, "h1Candles")
        box_columns = _get_table_columns(connection, "SmallBoxes")

        required_h1 = {"id", "time"}
        required_boxes = {
            "id",
            "StartTime",
            "EndTime",
            "StartH1ID",
            "EndH1ID",
            "H1MappingError",
        }

        if not required_h1.issubset(h1_columns):
            raise ValueError("h1Candles is missing required columns.")

        if not required_boxes.issubset(box_columns):
            raise ValueError("SmallBoxes is missing required columns.")

        recent_candles = connection.execute(
            """
            SELECT id, time
            FROM (
                SELECT id, time
                FROM h1Candles
                ORDER BY id DESC
                LIMIT ?
            )
            ORDER BY id ASC
            """,
            (limit,),
        ).fetchall()

        if not recent_candles:
            raise ValueError("No H1 candles are available.")

        window_start = recent_candles[0]["time"]
        window_end = recent_candles[-1]["time"]

        candle_rows = connection.execute(
            """
            SELECT id, time
            FROM h1Candles
            WHERE time IS NOT NULL
            ORDER BY id ASC
            """
        ).fetchall()

        time_to_id = {}

        for candle in candle_rows:
            candle_time = candle["time"]

            if candle_time in time_to_id:
                time_to_id[candle_time] = None
            else:
                time_to_id[candle_time] = candle["id"]

        boxes = connection.execute(
            """
            SELECT
                id,
                StartTime,
                EndTime,
                StartH1ID,
                EndH1ID
            FROM SmallBoxes
            WHERE EndTime >= ?
              AND EndTime <= ?
              AND H1MappingError IS NULL
            ORDER BY id ASC
            """,
            (window_start, window_end),
        ).fetchall()

        mapped = 0
        failed = 0
        already_mapped = 0

        for box in boxes:
            if (
                box["StartH1ID"] is not None
                and box["EndH1ID"] is not None
            ):
                already_mapped += 1
                continue

            start_id = time_to_id.get(box["StartTime"])
            end_id = time_to_id.get(box["EndTime"])

            valid = (
                start_id is not None
                and end_id is not None
                and box["StartTime"] <= box["EndTime"]
                and start_id <= end_id
            )

            if valid:
                connection.execute(
                    """
                    UPDATE SmallBoxes
                    SET StartH1ID = ?,
                        EndH1ID = ?
                    WHERE id = ?
                    """,
                    (start_id, end_id, box["id"]),
                )
                mapped += 1

            else:
                connection.execute(
                    """
                    UPDATE SmallBoxes
                    SET StartH1ID = NULL,
                        EndH1ID = NULL,
                        H1MappingError = 1
                    WHERE id = ?
                    """,
                    (box["id"],),
                )
                failed += 1

        return {
            "requested_h1_count": limit,
            "actual_h1_count": len(recent_candles),
            "boxes_checked": len(boxes),
            "mapped": mapped,
            "failed": failed,
            "already_mapped": already_mapped,
        }

    if conn is None:
        with _connect() as connection:
            return _run(connection)

    return _run(conn)



def _insert(payload, conn=None, ignore_conflicts=False):
    table = _validate_identifier(payload.get("table"))
    records = payload.get("records")

    if not isinstance(records, list) or not records:
        raise ValueError(
            "INSR requires a non-empty records array."
        )

    def _run(connection):
        columns = _get_table_columns(connection, table)

        inserted_ids = []

        connection.execute("SAVEPOINT mt5_insr_batch")

        try:
            for index, values in enumerate(records):

                if not isinstance(values, dict) or not values:
                    raise ValueError(
                        f"Record {index} must be a non-empty object."
                    )

                normalized_values = {}

                for name, value in values.items():
                    _validate_identifier(name)

                    if name.lower() == "id":
                        raise ValueError(
                            "The id column cannot be inserted manually."
                        )

                    matched_name = next(
                        (
                            existing_name
                            for existing_name in columns
                            if existing_name.lower() == name.lower()
                        ),
                        None,
                    )

                    if matched_name is None:
                        raise ValueError(
                            f"Unknown column '{name}' "
                            f"in table '{table}'."
                        )

                    if matched_name in normalized_values:
                        raise ValueError(
                            f"Duplicate column reference: {name}"
                        )

                    normalized_values[matched_name] = value

                values = normalized_values
                names = list(values.keys())

                

                quoted_names = ", ".join(
                    f'"{name}"' for name in names
                )

                placeholders = ", ".join(
                    "?" for _ in names
                )

                sql = (
                    f'INSERT INTO "{table}" ({quoted_names}) '
                    f"VALUES ({placeholders})"
                )
                
                if ignore_conflicts:
                    sql += " ON CONFLICT DO NOTHING"

                cursor = connection.execute(
                    sql,
                    [values[name] for name in names],
                )

                if cursor.rowcount > 0:
                    inserted_ids.append(cursor.lastrowid)

            connection.execute("RELEASE SAVEPOINT mt5_insr_batch")

        except Exception:
            connection.execute(
                "ROLLBACK TO SAVEPOINT mt5_insr_batch"
            )
            connection.execute(
                "RELEASE SAVEPOINT mt5_insr_batch"
            )
            raise

        return {
            "table": table,
            "inserted_count": len(inserted_ids),
            "inserted_ids": inserted_ids,
        }

    if conn is None:
        with _connect() as connection:
            return _run(connection)

    return _run(conn)



def _select_all(payload, conn=None):
    table = _validate_identifier(payload.get("table"))

    selected_columns = payload.get("columns")

    if (
        not isinstance(selected_columns, list)
        or not selected_columns
    ):
        raise ValueError(
            "SELA requires a non-empty columns array."
        )

    limit = payload.get("limit")

    if limit is not None:
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise ValueError("limit must be an integer.")

        if limit < 1:
            raise ValueError("limit must be greater than zero.")

    def _run(connection):
        table_columns = _get_table_columns(connection, table)

        if selected_columns == ["*"]:
            column_names = list(table_columns.keys())
        else:
            if "*" in selected_columns:
                raise ValueError(
                    "'*' must be used alone in columns."
                )

            column_names = []

            for name in selected_columns:
                name = _validate_identifier(name)

                matched_name = next(
                    (
                        existing_name
                        for existing_name in table_columns
                        if existing_name.lower() == name.lower()
                    ),
                    None,
                )

                if matched_name is None:
                    raise ValueError(
                        f"Unknown column '{name}' in table '{table}'."
                    )

                if matched_name in column_names:
                    raise ValueError(
                        f"Duplicate column reference: {name}"
                    )

                column_names.append(matched_name)

        quoted_columns = ", ".join(
            f'"{name}"' for name in column_names
        )

        if limit is not None:
            sql = (
                f'SELECT {quoted_columns} '
                f'FROM ('
                f'SELECT * FROM "{table}" '
                f'ORDER BY "id" DESC LIMIT ?'
                f') AS recent '
                f'ORDER BY "id" ASC'
            )
            params = (limit,)
        else:
            sql = (
                f'SELECT {quoted_columns} '
                f'FROM "{table}" ORDER BY "id" ASC'
            )
            params = ()

        rows = connection.execute(
            sql,
            params,
        ).fetchall()
        
        return {
            "table": table,
            "columns": column_names,
            "count": len(rows),
            "records": [dict(row) for row in rows],
        }

    if conn is None:
        with _connect() as connection:
            return _run(connection)

    return _run(conn)



def _list_tables(conn=None):

    def _run(connection):
        rows = connection.execute(
            """
            SELECT name
            FROM sqlite_master
            WHERE type = 'table'
              AND name NOT LIKE 'sqlite_%'
            ORDER BY name
            """
        ).fetchall()

        return {
            "tables": [row["name"] for row in rows],
            "count": len(rows),
        }

    if conn is None:
        with _connect() as connection:
            return _run(connection)

    return _run(conn)



def execute_command(payload, execution_id=None):
    if not isinstance(payload, dict):
        return {
            "success": False,
            "error": "Request body must be a JSON object.",
        }

    command = str(payload.get("command", "")).upper()

    handlers = {
        "MAKE": _make,
        "INSR": _insert,
        "INSR-IGNORE": lambda payload, conn=None: _insert(
            payload,
            conn=conn,
            ignore_conflicts=True,
        ),
        "SELA": _select_all,
        "LIST-TABL": lambda _, conn=None: _list_tables(conn=conn),
    }

    handler = handlers.get(command)

    if handler is None:
        return {
            "success": False,
            "command": command,
            "error": f"Unsupported command: {command}",
        }

    if execution_id is None:
        try:
            result = handler(payload)

            return {
                "success": True,
                "command": command,
                "result": result,
            }

        except (ValueError, sqlite3.Error) as exc:
            return {
                "success": False,
                "command": command,
                "error": str(exc),
            }

    if not isinstance(execution_id, str) or not execution_id.strip():
        return {
            "success": False,
            "command": command,
            "error": "execution_id must be a non-empty string.",
        }

    try:
        with _connect() as conn:
            _ensure_operation_table(conn)

            existing = conn.execute(
                """
                SELECT command, result_json
                FROM mt5_operation_results
                WHERE execution_id = ?
                """,
                (execution_id,),
            ).fetchone()

            if existing is not None:
                if existing["command"] != command:
                    raise ValueError(
                        "execution_id already exists for another command."
                    )

                return json.loads(existing["result_json"])

            try:
                result = handler(payload, conn=conn)

                response = {
                    "success": True,
                    "command": command,
                    "result": result,
                }

            except (ValueError, sqlite3.Error) as exc:
                response = {
                    "success": False,
                    "command": command,
                    "error": str(exc),
                }

            _record_operation(
                conn,
                execution_id,
                command,
                response,
            )

            return response

    except (ValueError, sqlite3.Error) as exc:
        return {
            "success": False,
            "command": command,
            "error": str(exc),
        }


def execute_commands_atomic(operations, execution_id):
    """
    Execute a list of SQLite operations in one transaction.

    If any operation fails, all changes in the batch are rolled back.
    Successful batches are protected by one idempotency key.
    """

    if not isinstance(operations, list) or not operations:
        return {
            "success": False,
            "command": "CHART-INIT",
            "error": "operations must be a non-empty array.",
        }

    if not isinstance(execution_id, str) or not execution_id.strip():
        return {
            "success": False,
            "command": "CHART-INIT",
            "error": "execution_id must be a non-empty string.",
        }

    handlers = {
        "MAKE": _make,
        "INSR": _insert,
        "INSR-IGNORE": lambda payload, conn=None: _insert(
            payload,
            conn=conn,
            ignore_conflicts=True,
        ),
        "SELA": _select_all,
        "LIST-TABL": lambda payload, conn=None: _list_tables(conn=conn),
    }

    try:
        with _connect() as conn:
            _ensure_operation_table(conn)

            # Check whether this batch has already been executed.
            existing = conn.execute(
                """
                SELECT command, result_json
                FROM mt5_operation_results
                WHERE execution_id = ?
                """,
                (execution_id,),
            ).fetchone()

            if existing is not None:
                if existing["command"] != "CHART-INIT-ATOMIC":
                    raise ValueError(
                        "execution_id already exists for another command."
                    )

                return json.loads(existing["result_json"])

            results = []

            # Execute every operation using the SAME connection.
            for index, operation in enumerate(operations):

                if not isinstance(operation, dict):
                    raise ValueError(
                        f"Operation {index} must be an object."
                    )

                command = str(
                    operation.get("command", "")
                ).upper()

                handler = handlers.get(command)

                if handler is None:
                    raise ValueError(
                        f"Unsupported command in operation {index}: {command}"
                    )

                result = handler(operation, conn=conn)

                results.append({
                    "index": index,
                    "success": True,
                    "command": command,
                    "result": result,
                })

            response = {
                "success": True,
                "command": "CHART-INIT",
                "operations": results,
            }

            # Record the successful batch in the SAME transaction.
            _record_operation(
                conn,
                execution_id,
                "CHART-INIT-ATOMIC",
                response,
            )

            return response

    except (ValueError, sqlite3.Error) as exc:
        return {
            "success": False,
            "command": "CHART-INIT",
            "error": str(exc),
        }


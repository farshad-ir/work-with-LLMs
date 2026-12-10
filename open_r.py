import sqlite3
import json
from pathlib import Path

TARGET_REQUEST_ID = (
    "mt5_terminal_01-072A1BBC5BC87E0A1D006819234E1EDE"
)

DB_PATH = Path("data") / "mt5_delivery.sqlite3"

conn = sqlite3.connect(DB_PATH)
conn.row_factory = sqlite3.Row

try:
    row = conn.execute(
        """
        SELECT *
        FROM mt5_delivery_requests
        WHERE request_id = ?
        """,
        (TARGET_REQUEST_ID,),
    ).fetchone()

    if row is None:
        print("Request not found.")
    else:
        for key in row.keys():
            value = row[key]

            if key == "response_json" and value:
                try:
                    value = json.dumps(
                        json.loads(value),
                        indent=2,
                        ensure_ascii=False,
                    )
                except Exception:
                    pass

            print(f"\n--- {key} ---")
            print(value)

finally:
    conn.close()

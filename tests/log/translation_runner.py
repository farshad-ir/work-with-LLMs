import re
import argparse
import json
import os
import sys
import time
from pathlib import Path

import translation_protocol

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

# ------------------------------------------------------------
# File helpers
# ------------------------------------------------------------

def read_text_auto(path: Path) -> str:
    raw = path.read_bytes()

    if raw.startswith(b"\xff\xfe"):
        return raw.decode("utf-16")
    if raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig")

    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("utf-16")




def atomic_write_json(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)

    temp_path = path.with_name(path.name + ".runner.tmp")

    content = json.dumps(
        data,
        ensure_ascii=False,
        separators=(",", ":"),
    )

    with open(temp_path, "w", encoding="utf-8", newline="") as file:
        file.write(content)
        file.flush()
        os.fsync(file.fileno())

    os.replace(temp_path, path)



def read_json(path: Path):
    return json.loads(read_text_auto(path))





def load_env() -> Path:
    env_path = Path(__file__).resolve().parent / ".env"

    if not env_path.is_file():
        raise RuntimeError(f".env file not found:\n{env_path}")

    values = {}

    for line in read_text_auto(env_path).splitlines():
        line = line.strip()

        if not line or line.startswith("#") or "=" not in line:
            continue

        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")

    root_value = values.get("MT5_GATEWAY_ROOT", "").strip()

    if not root_value:
        raise RuntimeError(
            "MT5_GATEWAY_ROOT is missing from .env"
        )

    root = Path(root_value).expanduser()

    return root.resolve()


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

# ------------------------------------------------------------
# Gateway paths and status
# ------------------------------------------------------------

class TranslationRunner:

    def __init__(
        self,
        root: Path,
        source: Path,
        request_timeout: int = 120,
        response_timeout: int = 600,
        poll_interval: float = 0.5,
    ):
        self.root = root.resolve()
        self.source = source.resolve()

        self.gateway_dir = self.root / "Gateway"

        self.commands_file = (
            self.gateway_dir / "commands" / "commands.json"
        )

        self.state_file = (
            self.gateway_dir / "temp" / "current_state.txt"
        )

        self.request_file = (
            self.gateway_dir / "temp" / "current_request.json"
        )

        self.received_dir = self.gateway_dir / "received"

        self.request_timeout = request_timeout
        self.response_timeout = response_timeout
        self.poll_interval = poll_interval

    def get_state(self):
        if not self.state_file.is_file():
            return "UNKNOWN"

        return self.state_file.read_text(
            encoding="utf-8",
            errors="replace",
        ).strip()

    def get_current_request(self):
        if not self.request_file.is_file():
            return None

        try:
            data = read_json(self.request_file)
            return data.get("request_id")
        except Exception:
            return "UNREADABLE"

    def has_pending_command(self):
        if not self.commands_file.is_file():
            return False

        data = read_json(self.commands_file)

        for command in data.get("commands", []):
            if command.get("status") == "":
                return True

        return False

    # --------------------------------------------------------
    # Source and marker request
    # --------------------------------------------------------
    def read_source(self):
        if not self.source.is_file():
            raise RuntimeError(
                f"Source file not found:\n{self.source}"
            )

        content = read_text_auto(self.source)

        if not content.strip():
            raise RuntimeError("The selected source file is empty.")

        return content

    def build_marker_command(self):
        source_text = self.read_source()

        blocks = translation_protocol.split_sequences(
            source_text
        )

        markers = translation_protocol.build_marker_catalog(
            blocks
        )

        marker_request = (
            translation_protocol.build_marker_translation_request(
                markers
            )
        )

        # Same Cabin-specific marker instructions.
        marker_request["instructions"] = [
            "Process every marker independently.",
            "Preserve every marker_id exactly.",
            "For each non-empty source_phrase, suggest "
            "more than one natural Persian equivalent whenever possible.",
            "If only one equivalent is genuinely available, "
            "return that one equivalent.",
            "For each equivalent, provide a short usage_note.",
            "Explain ambiguity when relevant.",
            "Do not omit, merge, or reorder markers.",
            "For an empty source_phrase, return an empty equivalents list.",
            "Return valid JSON only, without Markdown fences.",
        ]

        question = (
            "Generate Persian equivalents for the English boundary "
            "phrases in the following JSON request.\n\n"
            "Do not translate the complete source document yet.\n"
            "Return only the requested JSON response.\n\n"
            + json.dumps(
                marker_request,
                ensure_ascii=False,
                indent=2,
            )
        )

        command_data = {
            "commands": [
                {
                    "command": "CONSULT-LLM",
                    "inquiry": {
                        "question": question,
                    },
                    "status": "",
                }
            ]
        }

        return command_data, blocks, markers






    def build_marker_followup_command(
        self,
        single_markers,
        original_marker_items,
    ):
        marker_request = (
            translation_protocol.build_marker_translation_request(
                single_markers
            )
        )

        original_by_id = {
            item["marker_id"]: item
            for item in original_marker_items
        }

        for item in marker_request["markers"]:
            original = original_by_id[item["marker_id"]]

            item["existing_equivalents"] = (
                original.get("equivalents", [])
            )

        marker_request["instructions"] = [
            "Process only the markers provided in this request.",
            "Preserve every marker_id exactly.",
            "Each marker already has one Persian equivalent.",
            "Read the existing_equivalents provided for each marker.",
            "Suggest additional natural Persian equivalents "
            "that are genuinely different from all existing ones.",
            "Do not omit or change any existing equivalent.",
            "Return both the existing equivalents and any "
            "additional equivalents in the equivalents list.",
            "If no additional equivalent is available, return "
            "the existing equivalent unchanged.",
            "For every equivalent, provide a short usage_note.",
            "Preserve marker order.",
            "Return valid JSON only, without Markdown fences.",
        ]

        question = (
            "This is a follow-up request for markers that received "
            "only one Persian equivalent.\n\n"
            "Try to provide additional natural equivalents.\n"
            "Preserve all existing equivalents.\n\n"
            + json.dumps(
                marker_request,
                ensure_ascii=False,
                indent=2,
            )
        )

        return {
            "commands": [
                {
                    "command": "CONSULT-LLM",
                    "inquiry": {
                        "question": question,
                    },
                    "status": "",
                }
            ]
        }

   
    # --------------------------------------------------------
    # Send and identify the actual request
    # --------------------------------------------------------

    
    def check_gateway_ready(self):
        print(
            "\nWaiting for Gateway to become ready "
            "(maximum 10 seconds)..."
        )

        for attempt in range(11):
            try:
                state = self.get_state()
                request_id = self.get_current_request()
                pending = self.has_pending_command()

            except Exception as exc:
                print(
                    f"Gateway readiness check failed "
                    f"({attempt}/10): "
                    f"{type(exc).__name__}: {exc}"
                )

                if attempt < 10:
                    time.sleep(1)

                continue

            if request_id == "UNREADABLE":
                print(
                    "current_request.json is temporarily unreadable."
                )

                if attempt < 10:
                    time.sleep(1)

                continue

            if (
                state == "IDLE"
                and not request_id
                and not pending
            ):
                print(
                    f"Gateway is ready. "
                    f"(check {attempt + 1})"
                )
                return True

            print(
                f"Gateway not ready "
                f"({attempt}/10): "
                f"state={state}, "
                f"request_id={request_id}, "
                f"pending={pending}"
            )

            if attempt < 10:
                time.sleep(1)

        raise TimeoutError(
            "Gateway did not become ready within 10 seconds."
        )



    def wait_for_gateway_idle(self):
        return self.check_gateway_ready()

    def wait_for_request_id(self):
        deadline = time.monotonic() + self.request_timeout

        while time.monotonic() < deadline:
            request_id = self.get_current_request()

            if request_id == "UNREADABLE":
                time.sleep(self.poll_interval)
                continue

            if request_id:
                print(f"Gateway request ID: {request_id}")
                return request_id

            time.sleep(self.poll_interval)

        raise TimeoutError(
            "Timed out waiting for Gateway to create current_request.json."
        )


    def find_matching_response(self, request_id):
        if not self.received_dir.is_dir():
            return None

        for path in self.received_dir.glob("*.json"):
            try:
                data = read_json(path)
            except Exception:
                continue

            if data.get("request_id") != request_id:
                continue

            status = data.get("status")

            if status == "COMPLETED":
                return path, data

            if status in ("FAILED", "CANCELLED"):
                raise RuntimeError(
                    f"Gateway request {request_id} ended with "
                    f"status={status}. Response file: {path.name}"
                )

        return None



    def wait_for_response(self, request_id):

        print(f"Waiting for response with request_id={request_id}...")

        while True:
            result = self.find_matching_response(request_id)

            if result:
                response_path, response_data = result

                print("\nMatching response found:")
                print(f"File       : {response_path.name}")
                print(f"Request ID : {response_data.get('request_id')}")
                print(f"Status     : {response_data.get('status')}")

                return response_path, response_data

            time.sleep(self.poll_interval)


    def build_translation_question(
        self,
        part,
        blocks,
        marker_equivalents,
    ):
        sequence = next(
            block
            for block in blocks
            if block.sequence_id == part.sequence_id
        )

        request_payload = {
            "sequence_id": part.sequence_id,
            "part_id": part.part_id,
            "role": sequence.role,
            "event_type": sequence.event_type,
            "source_path": part.source_path,
            "source_text": part.source_text,
            "marker_equivalents": marker_equivalents,
        }

        return (
            TRANSLATION_CONTEXT
            + "\n\n"
            + TRANSLATION_TASK
            + "\n\n"
            + "Translate the following source part.\n"
            + "Return only the complete Persian translation.\n"
            + "Do not return JSON or explanations.\n\n"
            + json.dumps(
                request_payload,
                ensure_ascii=False,
                indent=2,
            )
        )



    # --------------------------------------------------------
    # Display marker response
    # --------------------------------------------------------

    def display_response(self, response_path, response_data):
 
    
        payload = response_data.get("payload")

        if not isinstance(payload, dict):
            raise RuntimeError("Response payload is not a JSON object.")


        answer = payload.get("answer")

        if isinstance(answer, dict):
            marker_data = answer

        elif isinstance(answer, str):
            try:
                marker_data = (
                    translation_protocol.parse_marker_translation_response(
                        answer
                    )
                )
            except ValueError as exc:
                raise RuntimeError(
                    f"Could not parse marker response: {exc}"
                )

        else:
            raise RuntimeError(
                "Marker response answer is neither a JSON object "
                "nor a JSON string."
            )

        markers = marker_data.get("markers")
       
        if not isinstance(markers, list):
            raise RuntimeError(
                "The model response does not contain a markers list."
            )

        single_equivalent = []

        for marker in markers:
            if not isinstance(marker, dict):
                continue

            equivalents = marker.get("equivalents", [])

            if isinstance(equivalents, list) and len(equivalents) == 1:
                single_equivalent.append(marker)

        print("\n" + "=" * 65)
        print("MARKER RESPONSE RECEIVED")
        print("=" * 65)

        print(f"Response file : {response_path.name}")
        print(f"Request ID    : {response_data.get('request_id')}")
        print(f"Response ID   : {response_data.get('response_id')}")
        print(f"Status        : {response_data.get('status')}")
        print(f"Marker count  : {len(markers)}")
        print(f"Single-equivalent markers: {len(single_equivalent)}")

        if single_equivalent:
            print("\nMarkers with only one equivalent:")

            for marker in single_equivalent:
                marker_id = marker.get("marker_id", "?")
                equivalents = marker.get("equivalents", [])
                text = equivalents[0].get("text", "") if equivalents else ""

                print(f"  {marker_id}: {text}")

        print("\nComplete marker response:")
        print(
            json.dumps(
                marker_data,
                ensure_ascii=False,
                indent=2,
            )
        )

        print("\n" + "=" * 65)
        print("MARKER PHASE COMPLETED")
        print("=" * 65)
        return marker_data


    def display_translation_response(
        self,
        response_path,
        response_data,
    ):
        payload = response_data.get("payload", {})

        answer = (
            payload.get("answer")
            if isinstance(payload, dict)
            else None
        )

        print("\n" + "=" * 65)
        print("FIRST TRANSLATION RESPONSE RECEIVED")
        print("=" * 65)

        print(f"Response file : {response_path.name}")
        print(f"Request ID    : {response_data.get('request_id')}")
        print(f"Response ID   : {response_data.get('response_id')}")
        print(f"Status        : {response_data.get('status')}")

        print("\nTranslation result:")

        if isinstance(answer, str):
            print(answer)

        elif answer is not None:
            print(
                json.dumps(
                    answer,
                    ensure_ascii=False,
                    indent=2,
                )
            )

        else:
            print(
                json.dumps(
                    payload,
                    ensure_ascii=False,
                    indent=2,
                )
            )

        print("\n" + "=" * 65)
        print("FIRST TRANSLATION ROUND-TRIP COMPLETED")
        print("=" * 65)



    
    # --------------------------------------------------------
    # Main operation
    # --------------------------------------------------------

    
    def run(self):

        print("Translation Runner")
        print(f"Gateway root: {self.root}")
        print(f"Source file : {self.source}")

        source_text = self.read_source()

        output_path = self.source.with_name(
            "SourceMarkdown.md"
        )

        output_text, converted_count, preserved_count = (
            source_to_markdown(source_text)
        )

        with output_path.open(
            "w",
            encoding="utf-8",
            newline="",
        ) as file:
            file.write(output_text)

        print("\n" + "=" * 65)
        print("SOURCE MARKDOWN CONVERSION COMPLETED")
        print("=" * 65)

        print(f"Source file       : {self.source}")
        print(f"Output file       : {output_path}")
        print(f"Source characters : {len(source_text)}")
        print(f"Output characters : {len(output_text)}")
        print(f"JSON converted    : {converted_count}")
        print(f"Raw preserved     : {preserved_count}")

        print("Gateway           : NOT USED")
        print("Markers           : NOT STARTED")
        print("Translation       : NOT STARTED")

        return





# ------------------------------------------------------------
# CLI
# ------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Translation marker round-trip test."
    )

    parser.add_argument(
        "--source",
        required=True,
        help="Full path to the source file selected in Cabin Viewer",
    )

    parser.add_argument(
        "--request-timeout",
        type=int,
        default=120,
    )

    parser.add_argument(
        "--response-timeout",
        type=int,
        default=600,
    )

    args = parser.parse_args()

    try:
        root = load_env()

        runner = TranslationRunner(
            root=root,
            source=Path(args.source),
            request_timeout=args.request_timeout,
            response_timeout=args.response_timeout,
        )

        runner.run()

    except KeyboardInterrupt:
        print("\nInterrupted by user.")
        sys.exit(130)

    except Exception as exc:
        print(f"\nERROR: {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()

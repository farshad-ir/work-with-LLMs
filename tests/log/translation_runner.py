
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
        ensure_ascii=True,
        separators=(",", ":"),
    )

    with open(temp_path, "w", encoding="ascii", newline="") as file:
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

        if self.source.suffix.lower() == ".md":
            content = content.replace("\\n\\n", "\n\n")
            content = content.replace("\\n", "\n")

            import re
            content = re.sub(
                r"\\[ \t]*(?=\r?$)",
                "",
                content,
                flags=re.MULTILINE,
            )

        elif self.source.suffix.lower() == ".json":
            parsed = json.loads(content)
            content = json.dumps(
                parsed,
                ensure_ascii=False,
                indent=2,
            )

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
        state = self.get_state()

        if state != "IDLE":
            raise RuntimeError(
                f"Gateway is not IDLE. Current state: {state}"
            )

        request_id = self.get_current_request()

        if request_id == "UNREADABLE":
            raise RuntimeError(
                "current_request.json cannot be read."
            )

        if request_id:
            raise RuntimeError(
                f"A current request already exists: {request_id}"
            )

        if self.has_pending_command():
            raise RuntimeError(
                "commands.json already contains an unprocessed command."
            )

   

    def check_gateway_ready(self):
        print(
            "\nWaiting for Gateway to become ready "
            "(maximum 10 seconds)..."
        )

        for attempt in range(11):
            state = self.get_state()
            request_id = self.get_current_request()
            try:
                pending = self.has_pending_command()
            except (UnicodeError, json.JSONDecodeError, OSError) as exc:
                print(
                    "commands.json is temporarily unreadable "
                    f"({attempt}/10): {exc}"
                )

                if attempt < 10:
                    time.sleep(1)

                continue

            if request_id == "UNREADABLE":
                raise RuntimeError(
                    "current_request.json cannot be read."
                )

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

        if not self.gateway_dir.is_dir():
            raise RuntimeError(
                f"Gateway directory not found:\n{self.gateway_dir}"
            )

        if not self.received_dir.is_dir():
            raise RuntimeError(
                f"Received directory not found:\n{self.received_dir}"
            )

        self.check_gateway_ready()

       
        # --- Marker phase: one request, one response ---

        self.check_gateway_ready()

        command_data, blocks, markers = (
            self.build_marker_command()
        )

        atomic_write_json(
            self.commands_file,
            command_data,
        )

        print("\nMarker request written to commands.json.")

        request_id = self.wait_for_request_id()

        response_path, response_data = (
            self.wait_for_response(request_id)
        )

        marker_data = self.display_response(
            response_path,
            response_data,
        )


        # Validate marker response using protocol
        try:
            translation_protocol.validate_marker_translation_response(
                markers, marker_data
            )
        except ValueError as exc:
            raise RuntimeError(f"Marker response validation failed: {exc}")


        # --- Follow-up for single-equivalent markers ---

        single_markers = []

        for marker in marker_data["markers"]:
            equivalents = marker.get("equivalents", [])

            if (
                isinstance(equivalents, list)
                and len(equivalents) == 1
            ):
                single_markers.append(marker)

        if single_markers:
            print(
                f"\nRequesting additional equivalents for "
                f"{len(single_markers)} markers."
            )

            followup_markers = [
                marker
                for marker in markers
                if any(
                    marker.marker_id == item.get("marker_id")
                    for item in single_markers
                )
            ]


           

            followup_sent = False

            try:
                followup_command = (
                    self.build_marker_followup_command(
                        followup_markers,
                        single_markers,
                    )
                )

                self.check_gateway_ready()

                atomic_write_json(
                    self.commands_file,
                    followup_command,
                )

                followup_sent = True

                print("Marker follow-up request written.")

                followup_request_id = (
                    self.wait_for_request_id()
                )

                followup_path, followup_response = (
                    self.wait_for_response(
                        followup_request_id
                    )
                )

                followup_data = self.display_response(
                    followup_path,
                    followup_response,
                )

                translation_protocol.validate_marker_translation_response(
                    followup_markers,
                    followup_data,
                )

                original_by_id = {
                    item["marker_id"]: item
                    for item in marker_data["markers"]
                }

                for item in followup_data["markers"]:
                    marker_id = item["marker_id"]

                    old_equivalents = (
                        original_by_id[marker_id]["equivalents"]
                    )

                    new_equivalents = item["equivalents"]

                    merged = []
                    seen = set()

                    for equivalent in (
                        old_equivalents + new_equivalents
                    ):
                        text = equivalent["text"].strip()
                        normalized = text.casefold()

                        if normalized in seen:
                            continue

                        seen.add(normalized)
                        merged.append(equivalent)

                    original_by_id[marker_id]["equivalents"] = merged

                print(
                    "Marker follow-up completed. "
                    "Original equivalents retained where "
                    "no additional equivalent was provided."
                )

            except Exception as exc:

                print(
                    "WARNING: Marker follow-up failed. "
                    "Original marker equivalents will be used. "
                    f"Reason: {exc}"
                )

                if followup_sent:
                    self.wait_for_gateway_idle()

                    print(
                        "Gateway is clean and IDLE. "
                        "Continuing with original marker equivalents."
                    )


        marker_equivalents = marker_data

        # --- Translation phase: first 3 sequences ---


       
        # Build all translation parts
        all_parts = translation_protocol.build_translation_parts(blocks)

        # Filter for first 3 non-PREAMBLE sequences
        target_sequences = {"1", "2", "3"}
        parts_to_translate = [
            part for part in all_parts
            if part.sequence_id in target_sequences
        ]

        if not parts_to_translate:
            raise RuntimeError("No translation parts found for sequences 1-3")

        print(f"\nTranslating {len(parts_to_translate)} parts across sequences 1-3")


        # Collect translations by part_id
        translations = {}

        # Strictly sequential request/response processing
        for index, part in enumerate(parts_to_translate, start=1):

            print("\n" + "=" * 65)
            print(
                f"TRANSLATION PART {index}/{len(parts_to_translate)}"
            )
            print(f"Part ID     : {part.part_id}")
            print(f"Sequence ID : {part.sequence_id}")
            print("=" * 65)

            # 1. Build this part's request
            question = self.build_translation_question(
                part,
                blocks,
                marker_equivalents,
            )

            translation_command_data = {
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

            # 2. Make sure the previous request is finished
            self.check_gateway_ready()

            # 3. Send exactly one request
            atomic_write_json(
                self.commands_file,
                translation_command_data,
            )

            print(
                f"Request written for {part.part_id}."
            )

            # 4. Read the actual request ID from Gateway
            request_id = self.wait_for_request_id()

            print(
                f"Waiting for response to {part.part_id} "
                f"with request_id={request_id}"
            )

            # 5. Wait for the response with exactly this ID
            response_path, response_data = (
                self.wait_for_response(request_id)
            )

            # 6. Display the received response
            self.display_translation_response(
                response_path,
                response_data,
            )

            # 7. Extract the translation
            payload = response_data.get("payload", {})

            answer = (
                payload.get("answer")
                if isinstance(payload, dict)
                else None
            )

            if isinstance(answer, str) and answer.strip():

                translations[part.part_id] = answer.strip()

                print(
                    f"Translation stored for {part.part_id}."
                )

            else:

                translations[part.part_id] = (
                    part.source_text
                    + "\n\n[ترجمه موفق نبود]"
                )

                print(
                    f"WARNING: Empty response for {part.part_id}. "
                    "Original text preserved."
                )

            print(
                f"Completed part {part.part_id}. "
                "Proceeding to the next part."
            )

        # --- Assemble and write output ---
        try:
            translated_output = translation_protocol.assemble_translated_blocks(
                blocks,
                parts_to_translate,
                translations,
            )
        except ValueError as exc:
            raise RuntimeError(f"Failed to assemble translation: {exc}")

        # Write to separate output file (never overwrite source)
        output_path = self.source.with_name(
            self.source.stem + "_persian_translation" + self.source.suffix
        )

        output_path.write_text(translated_output, encoding="utf-8")

        print("\n" + "=" * 65)
        print("TRANSLATION COMPLETE")
        print("=" * 65)
        print(f"Output file: {output_path}")
        print(f"Sequences translated: 1, 2, 3")
        print(f"Parts translated: {len(parts_to_translate)}")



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

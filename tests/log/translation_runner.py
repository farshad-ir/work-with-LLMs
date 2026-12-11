
import argparse
import json
import os
import sys
import time
from pathlib import Path

import translation_protocol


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
                # Ignore files that are not completely written yet.
                continue

            if data.get("request_id") != request_id:
                continue

            if data.get("status") != "COMPLETED":
                continue

            return path, data

        return None

    def wait_for_response(self, request_id):
        deadline = time.monotonic() + self.response_timeout

        print("Waiting for the matching response...")

        while time.monotonic() < deadline:
            result = self.find_matching_response(request_id)

            if result:
                return result

            time.sleep(self.poll_interval)

        raise TimeoutError(
            "Timed out waiting for a COMPLETED response "
            f"with request_id={request_id}"
        )

    # --------------------------------------------------------
    # Display marker response
    # --------------------------------------------------------

    def display_response(self, response_path, response_data):
        payload = response_data.get("payload", {})

        if not isinstance(payload, dict):
            raise RuntimeError("Response payload is not a JSON object.")

        answer = payload.get("answer")

        if isinstance(answer, str):
            marker_data = translation_protocol.parse_marker_translation_response(
                answer
            )
        elif isinstance(answer, dict):
            marker_data = answer
        else:
            raise RuntimeError(
                "Response payload.answer is missing or has an invalid type."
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
        print("SMOKE TEST COMPLETED")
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

        command_data, blocks, markers = self.build_marker_command()

        sequence_count = sum(
            block.sequence_id != "PREAMBLE"
            for block in blocks
        )

        print(f"Sequences: {sequence_count}")
        print(f"Markers:   {len(markers)}")

        atomic_write_json(
            self.commands_file,
            command_data,
        )

        print("\nMarker request written to commands.json.")

        request_id = self.wait_for_request_id()

        response_path, response_data = self.wait_for_response(
            request_id
        )

        self.display_response(
            response_path,
            response_data,
        )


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

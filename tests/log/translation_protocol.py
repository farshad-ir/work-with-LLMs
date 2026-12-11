
import re
import json
from dataclasses import dataclass
from typing import Any, Dict, List


SEQUENCE_HEADER = re.compile(
    r"^\[(?P<number>\d+)\]\s*\|\s*"
    r"(?P<role>[^|]+?)\s*\|\s*"
    r"(?P<event>[^|]+?)\s*(?:\|.*)?$"
)

WORD_PATTERN = re.compile(
    r"[^\W\d_]+(?:['’\-][^\W\d_]+)*",
    re.UNICODE
)


@dataclass
class SequenceBlock:
    sequence_id: str
    role: str
    event_type: str
    header: str
    body: str


@dataclass
class BoundaryMarker:
    marker_id: str
    sequence_id: str
    position: str
    source_phrase: str


def split_sequences(source_text: str) -> List[SequenceBlock]:
    """
    Split a sequence-based log without changing its original content.

    The original header and body are retained separately.
    """

    lines = source_text.splitlines(keepends=True)

    blocks = []
    current_header = None
    current_number = None
    current_role = None
    current_event = None
    current_body = []

    for line in lines:
        match = SEQUENCE_HEADER.match(line.rstrip("\r\n"))

        if match:
            if current_header is not None:
                blocks.append(
                    SequenceBlock(
                        sequence_id=current_number,
                        role=current_role,
                        event_type=current_event,
                        header=current_header,
                        body="".join(current_body)
                    )
                )

            elif current_body:
                # Preserve document metadata before the first sequence.
                # This block is not translated.
                blocks.append(
                    SequenceBlock(
                        sequence_id="PREAMBLE",
                        role="DOCUMENT",
                        event_type="METADATA",
                        header="",
                        body="".join(current_body)
                    )
                )

            current_header = line
            current_number = match.group("number")
            current_role = match.group("role").strip()
            current_event = match.group("event").strip()
            current_body = []

        else:
            if current_header is None:
                current_body.append(line)
            else:
                current_body.append(line)

    if current_header is not None:
        blocks.append(
            SequenceBlock(
                sequence_id=current_number,
                role=current_role,
                event_type=current_event,
                header=current_header,
                body="".join(current_body)
            )
        )

    if not blocks:
        return [
            SequenceBlock(
                sequence_id="001",
                role="DOCUMENT",
                event_type="CONTENT",
                header="",
                body=source_text
            )
        ]

    return blocks


def _natural_words(text: str) -> List[str]:
    """
    Extract natural-language words.

    Code-fenced blocks are excluded so that code delimiters,
    identifiers and source code are not selected as markers.
    """

    text = re.sub(
        r"```.*?```",
        "",
        text,
        flags=re.DOTALL
    )

    return WORD_PATTERN.findall(text)


def extract_boundary_phrase(
    text: str,
    position: str,
    word_count: int = 4
) -> str:
    """
    Extract a short natural phrase from the beginning or end.

    This is a candidate marker, not a translation.
    """

    words = _natural_words(text)

    if not words:
        return ""

    if position == "BEGIN":
        selected = words[:word_count]

    elif position == "END":
        selected = words[-word_count:]

    else:
        raise ValueError(
            "position must be BEGIN or END"
        )

    return " ".join(selected)


def build_marker_catalog(
    blocks: List[SequenceBlock],
    word_count: int = 4
) -> List[BoundaryMarker]:

    markers = []

    for block in blocks:
        
        # Document metadata is preserved but excluded from translation markers.
        if block.sequence_id == "PREAMBLE":
            continue
            
        begin_phrase = extract_boundary_phrase(
            block.body,
            "BEGIN",
            word_count
        )

        end_phrase = extract_boundary_phrase(
            block.body,
            "END",
            word_count
        )

        markers.append(
            BoundaryMarker(
                marker_id=f"S{block.sequence_id}-BEGIN",
                sequence_id=block.sequence_id,
                position="BEGIN",
                source_phrase=begin_phrase
            )
        )

        markers.append(
            BoundaryMarker(
                marker_id=f"S{block.sequence_id}-END",
                sequence_id=block.sequence_id,
                position="END",
                source_phrase=end_phrase
            )
        )

    return markers

def build_marker_translation_request(
    markers: List[BoundaryMarker]
) -> dict:
    """
    Build a structured request for generating Persian equivalents
    of English boundary markers.

    The generated equivalents are suggestions only.
    They must not constrain the wording of later translations.
    """

    marker_items = [
        {
            "marker_id": marker.marker_id,
            "sequence_id": marker.sequence_id,
            "position": marker.position,
            "source_phrase": marker.source_phrase,
        }
        for marker in markers
    ]

    return {
        "task": "generate_marker_equivalents",
        "source_language": "English",
        "target_language": "Persian",

        "instructions": [
            "Process every marker independently.",
            "Preserve each marker_id exactly as provided.",
            "For each non-empty source_phrase, suggest 2 to 4 "
            "natural Persian equivalents.",
            "Briefly explain the contextual or semantic difference "
            "between the suggested equivalents.",
            "If a phrase is ambiguous without context, describe "
            "the ambiguity.",
            "Do not force one fixed translation for any marker.",
            "The equivalents are suggestions only. During the actual "
            "translation, choose the most appropriate wording freely "
            "according to the full context.",
            "Do not omit, merge, or reorder markers.",
            "If source_phrase is empty, return an empty equivalents "
            "list for that marker.",
            "Return valid JSON only, without Markdown fences."
        ],

        "markers": marker_items,

        "expected_response": {
            "markers": [
                {
                    "marker_id": "S001-BEGIN",
                    "equivalents": [
                        {
                            "text": "معادل فارسی",
                            "usage_note": "توضیح کوتاه درباره کاربرد"
                        }
                    ],
                    "ambiguity_note": None
                }
            ]
        }
    }

def parse_marker_translation_response(
    raw_response: str,
) -> Dict[str, Any]:
    """
    Parse raw model output as a JSON object.

    A single Markdown JSON code fence is accepted.
    Invalid JSON is never repaired heuristically.

    Raises ValueError when parsing fails.
    """

    if not isinstance(raw_response, str):
        raise ValueError(
            "Raw response must be a string."
        )

    content = raw_response.strip()

    if not content:
        raise ValueError(
            "Raw response is empty."
        )

    fence_match = re.fullmatch(
        r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n?```",
        content,
        flags=re.IGNORECASE | re.DOTALL,
    )

    if fence_match:
        content = fence_match.group(1).strip()

    try:
        parsed = json.loads(content)

    except json.JSONDecodeError as exc:
        raise ValueError(
            f"Invalid JSON response: {exc.msg} "
            f"(line {exc.lineno}, column {exc.colno})."
        ) from exc

    if not isinstance(parsed, dict):
        raise ValueError(
            "Parsed JSON must be an object."
        )

    return parsed


def validate_marker_translation_response(
    markers: List[BoundaryMarker],
    response: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Validate the model response for marker equivalents.

    The response must already be parsed into a Python dictionary.
    JSON parsing is intentionally handled outside this function.

    Raises ValueError when the response is invalid.
    Returns the original response when validation succeeds.
    """

    if not isinstance(response, dict):
        raise ValueError(
            "Response must be a dictionary."
        )

    if not isinstance(response.get("markers"), list):
        raise ValueError(
            "Response must contain a 'markers' list."
        )

    expected_ids = [
        marker.marker_id
        for marker in markers
    ]

    if len(expected_ids) != len(set(expected_ids)):
        raise ValueError(
            "Input markers contain duplicate marker_id values."
        )

    response_items = response["markers"]
    response_ids = []

    for index, item in enumerate(response_items):

        if not isinstance(item, dict):
            raise ValueError(
                f"Marker item at index {index} must be a dictionary."
            )

        marker_id = item.get("marker_id")

        if not isinstance(marker_id, str) or not marker_id.strip():
            raise ValueError(
                f"Marker item at index {index} has an invalid marker_id."
            )

        response_ids.append(marker_id)

    if len(response_ids) != len(set(response_ids)):
        raise ValueError(
            "Response contains duplicate marker_id values."
        )

    expected_set = set(expected_ids)
    response_set = set(response_ids)

    unexpected = response_set - expected_set
    missing = expected_set - response_set

    if unexpected:
        raise ValueError(
            f"Response contains unexpected marker IDs: "
            f"{sorted(unexpected)}"
        )

    if missing:
        raise ValueError(
            f"Response is missing marker IDs: "
            f"{sorted(missing)}"
        )

    if response_ids != expected_ids:
        raise ValueError(
            "Marker order does not match the request order."
        )

    expected_by_id = {
        marker.marker_id: marker
        for marker in markers
    }

    for item in response_items:

        marker_id = item["marker_id"]
        source_marker = expected_by_id[marker_id]

        equivalents = item.get("equivalents")

        if not isinstance(equivalents, list):
            raise ValueError(
                f"{marker_id}: equivalents must be a list."
            )

        if not source_marker.source_phrase.strip():

            if equivalents:
                raise ValueError(
                    f"{marker_id}: empty source_phrase "
                    "must have an empty equivalents list."
                )

        else:

            if not 2 <= len(equivalents) <= 4:
                raise ValueError(
                    f"{marker_id}: expected 2 to 4 equivalents."
                )

        for eq_index, equivalent in enumerate(equivalents):

            if not isinstance(equivalent, dict):
                raise ValueError(
                    f"{marker_id}: equivalent at index "
                    f"{eq_index} must be a dictionary."
                )

            text = equivalent.get("text")

            if not isinstance(text, str) or not text.strip():
                raise ValueError(
                    f"{marker_id}: equivalent at index "
                    f"{eq_index} has empty or invalid text."
                )

            usage_note = equivalent.get("usage_note")

            if (
                not isinstance(usage_note, str)
                or not usage_note.strip()
            ):
                raise ValueError(
                    f"{marker_id}: equivalent at index "
                    f"{eq_index} has empty or invalid usage_note."
                )

        if "ambiguity_note" not in item:
            raise ValueError(
                f"{marker_id}: ambiguity_note field is missing."
            )

        ambiguity_note = item["ambiguity_note"]

        if (
            ambiguity_note is not None
            and not isinstance(ambiguity_note, str)
        ):
            raise ValueError(
                f"{marker_id}: ambiguity_note must be "
                "a string or None."
            )

    return response

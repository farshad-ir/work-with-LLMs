
import re
from dataclasses import dataclass
from typing import List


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


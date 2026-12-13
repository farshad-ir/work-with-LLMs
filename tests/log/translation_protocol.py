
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
    r"(?<!\w)[^\W\d_]+(?:['’\-][^\W\d_]+)*(?!\w)",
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



@dataclass
class TranslationPart:
    part_id: str
    sequence_id: str
    source_path: str
    path: List[Any]
    source_text: str
    context: str
    prefix: str = ""
    suffix: str = ""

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

def _remove_short_delimited_segments(text: str) -> str:
    """
    Extract natural message content without deleting short text.

    Structural filtering is handled by the JSON-aware extractor.
    Short natural-language segments must be preserved.
    """

    extracted = _extract_actual_message_text(text)

    if extracted != text:
        return extracted

    # Support incomplete JSON-like message fragments.
    match = re.search(
        r'"content"\s*:\s*"((?:\\.|[^"\\])*)"',
        text,
        flags=re.DOTALL,
    )

    if match:
        try:
            return json.loads(
                '"' + match.group(1) + '"'
            )
        except json.JSONDecodeError:
            pass

    # Never discard plain text merely because it is short
    # or contains structural-looking punctuation.
    return text
def _extract_actual_message_text(value, depth=0):
    """
    Extract natural message content from nested JSON.

    Ignore tool messages, tool calls and technical metadata.
    Preserve short natural-language content.
    """

    if depth > 10:
        return ""

    if isinstance(value, str):
        try:
            nested = json.loads(value)

            if isinstance(nested, (dict, list)):
                return _extract_actual_message_text(
                    nested,
                    depth + 1
                )

        except json.JSONDecodeError:
            pass

        return value

    if isinstance(value, list):
        parts = []

        for item in value:
            extracted = _extract_actual_message_text(
                item,
                depth + 1
            )

            if extracted:
                parts.append(extracted)

        return "\n".join(parts)

    if isinstance(value, dict):

        role = str(value.get("role", "")).lower()

        # Tool responses are never boundary-marker sources.
        if role == "tool":
            return ""

        # A message object must contribute only its content.
        if "content" in value:
            content = value.get("content")

            if content is None:
                return ""

            return _extract_actual_message_text(
                content,
                depth + 1
            )

        parts = []

        ignored_keys = {
            "role",
            "type",
            "id",
            "name",
            "status",
            "created_at",
            "model",
            "action",
            "next_role",
            "tool_call_id",
            "tool_calls",
            "function",
            "arguments",
            "limit",
        }

        for key, item in value.items():

            if str(key).lower() in ignored_keys:
                continue

            extracted = _extract_actual_message_text(
                item,
                depth + 1
            )

            if extracted:
                parts.append(extracted)

        return "\n".join(parts)

    return ""

def _extract_boundary_pair(
    text: str,
    word_count: int = 4
) -> tuple[str, str]:
    """
    Extract BEGIN and END together from actual natural message content.

    Both markers must contain exactly word_count natural words.
    They must not overlap.
    """

    if word_count < 1:
        raise ValueError("word_count must be positive")

    # Extract actual message content only once.
    natural_text = _extract_actual_message_text(text)

    words = _natural_words(natural_text)

    # Two independent, non-overlapping markers are required.
    if len(words) < word_count * 2:
        return "", ""

    begin_words = words[:word_count]
    end_words = words[-word_count:]

    # Explicit non-overlap check.
    if len(words) < len(begin_words) + len(end_words):
        return "", ""

    begin_phrase = " ".join(begin_words)
    end_phrase = " ".join(end_words)

    return begin_phrase, end_phrase


def extract_boundary_phrase(
    text: str,
    position: str,
    word_count: int = 4
) -> str:
    """
    Backward-compatible single-marker interface.
    """

    begin_phrase, end_phrase = _extract_boundary_pair(
        text,
        word_count
    )

    if position == "BEGIN":
        return begin_phrase

    if position == "END":
        return end_phrase

    raise ValueError("position must be BEGIN or END")




def build_marker_catalog(
    blocks: List[SequenceBlock],
    word_count: int = 4
) -> List[BoundaryMarker]:

    markers = []

    for block in blocks:
        
        # Document metadata is preserved but excluded from translation markers.
        if block.sequence_id == "PREAMBLE":
            continue
            
        begin_phrase, end_phrase = _extract_boundary_pair(
            block.body,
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
            "For each non-empty source_phrase, suggest more than "
            "one natural Persian equivalent whenever possible.",
            "If only one equivalent is genuinely available, "
            "return that one equivalent.",
            "For each equivalent, provide a short usage_note.",
            "Explain ambiguity when relevant.",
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





    # --- NEW: Attempt to parse raw JSON string (if LLM returns JSON without fences) ---
    if content.startswith("{"):
        try:
            parsed = json.loads(content)
            # Verify it has the expected top-level structure.
            if isinstance(parsed, dict) and "markers" in parsed:
                return parsed
        except json.JSONDecodeError:
            # If direct parsing fails (e.g. control characters), try cleaning the string.
            try:
                # Remove control characters (0x00-0x1F) which json.loads cannot handle.
                cleaned = re.sub(r'[\x00-\x1f]', '', content)
                parsed = json.loads(cleaned)
                if isinstance(parsed, dict) and "markers" in parsed:
                    return parsed
            except json.JSONDecodeError:
                # If cleaning fails, fall through to fence parsing below.
                pass
    # ----------------------------------------------------------







    fence_match = re.fullmatch(
        r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n?```",
        content,
        flags=re.IGNORECASE | re.DOTALL,
    )

    if fence_match:
        content = fence_match.group(1).strip()

    try:
        parsed = json.loads(content)


    except json.JSONDecodeError:
        raise ValueError(
            "Invalid JSON response."
        )


    if not isinstance(parsed, dict):
        raise ValueError(
            "Parsed JSON must be an object."
        )

    return parsed


def _split_outer_whitespace(text: str):
    leading = len(text) - len(text.lstrip())
    trailing = len(text) - len(text.rstrip())

    end = len(text) - trailing if trailing else len(text)

    return (
        text[:leading],
        text[leading:end],
        text[end:],
    )

def _split_natural_chunks(text: str, max_chars: int):
    """
    Split oversized text at paragraph boundaries when possible.
    Keep the original text as one chunk when no useful boundary exists.
    """
    if len(text) <= max_chars:
        return [text]

    chunks = []
    current = ""

    paragraphs = re.split(r"(\n[ \t]*\n+)", text)

    for item in paragraphs:
        if not item:
            continue

        candidate = current + item

        if (
            current
            and re.fullmatch(r"\n[ \t]*\n+", item) is None
            and len(candidate) > max_chars
        ):
            chunks.append(current)
            current = item
        else:
            current = candidate

    if current:
        chunks.append(current)

    # If no actual split was possible, preserve the original unit.
    if len(chunks) <= 1:
        return [text]

    return chunks


def _add_translation_part(
    parts,
    block,
    path,
    source_text,
    context,
    max_chars,
):
    chunks = _split_natural_chunks(
        source_text,
        max_chars,
    )

    for chunk in chunks:
        prefix, core, suffix = _split_outer_whitespace(
            chunk
        )

        if not core:
            continue

        part_number = 1 + sum(
            part.sequence_id == block.sequence_id
            for part in parts
        )

        part_id = (
            f"S{int(block.sequence_id):03d}-P{part_number:02d}"
            if block.sequence_id.isdigit()
            else f"S{block.sequence_id}-P{part_number:02d}"
        )

        parts.append(
            TranslationPart(
                part_id=part_id,
                sequence_id=block.sequence_id,
                source_path=context,
                path=list(path),
                source_text=core,
                context=context,
                prefix=prefix,
                suffix=suffix,
            )
        )

def _collect_json_string_parts(
    value,
    path,
    block,
    parts,
    max_chars,
    context,
):
    reserved_keys = {
        "action",
        "next_role",
        "name",
        "id",
        "type",
        "tool_call_id",
        "role",
        "status",
        "limit",
    }

    if isinstance(value, str):
        _add_translation_part(
            parts,
            block,
            path,
            value,
            context,
            max_chars,
        )
        return

    if isinstance(value, list):
        for index, item in enumerate(value):
            _collect_json_string_parts(
                item,
                path + [index],
                block,
                parts,
                max_chars,
                f"{context}[{index}]",
            )
        return

    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).lower() in reserved_keys:
                continue

            _collect_json_string_parts(
                item,
                path + [key],
                block,
                parts,
                max_chars,
                f"{context}.{key}",
            )

def _extract_prompt_parts(
    block,
    parts,
    max_chars,
):
    prefix, body, suffix = _split_outer_whitespace(
        block.body
    )

    try:
        messages = json.loads(body)

    except json.JSONDecodeError as exc:
        raise ValueError(
            f"Sequence {block.sequence_id}: "
            "PROMPT is not valid JSON."
        ) from exc

    if not isinstance(messages, list):
        raise ValueError(
            f"Sequence {block.sequence_id}: "
            "PROMPT must contain a JSON message array."
        )

    for message_index, message in enumerate(messages):

        if not isinstance(message, dict):
            raise ValueError(
                f"Sequence {block.sequence_id}: "
                f"message {message_index} is not an object."
            )

        role = message.get("role", "unknown")
        content = message.get("content")

        if isinstance(content, str):

            nested = None

            if role == "user":
                try:
                    nested = json.loads(content)
                except (json.JSONDecodeError, TypeError):
                    pass

            if (
                isinstance(nested, list)
                and all(isinstance(item, str) for item in nested)
            ):
                for item_index, item in enumerate(nested):
                    _add_translation_part(
                        parts,
                        block,
                        [
                            message_index,
                            "content",
                            "$json",
                            item_index,
                        ],
                        item,
                        (
                            f"messages[{message_index}]."
                            f"content[{item_index}], role={role}"
                        ),
                        max_chars,
                    )

            else:
                _add_translation_part(
                    parts,
                    block,
                    [message_index, "content"],
                    content,
                    (
                        f"messages[{message_index}].content, "
                        f"role={role}"
                    ),
                    max_chars,
                )

        tool_calls = message.get("tool_calls")

        if isinstance(tool_calls, list):
            for call_index, tool_call in enumerate(tool_calls):

                arguments = (
                    tool_call.get("function", {}).get("arguments")
                    if isinstance(tool_call, dict)
                    else None
                )

                if not isinstance(arguments, str):
                    continue

                try:
                    parsed_arguments = json.loads(arguments)

                except json.JSONDecodeError:
                    _add_translation_part(
                        parts,
                        block,
                        [
                            message_index,
                            "tool_calls",
                            call_index,
                            "function",
                            "arguments",
                        ],
                        arguments,
                        (
                            f"messages[{message_index}]."
                            f"tool_calls[{call_index}].arguments"
                        ),
                        max_chars,
                    )
                    continue

                _collect_json_string_parts(
                    parsed_arguments,
                    [
                        message_index,
                        "tool_calls",
                        call_index,
                        "function",
                        "arguments",
                        "$json",
                    ],
                    block,
                    parts,
                    max_chars,
                    (
                        f"messages[{message_index}]."
                        f"tool_calls[{call_index}].arguments"
                    ),
                )


def _final_check_json_parts(
    value,
    path,
    block,
    parts,
    max_chars,
    context,
    existing_paths,
):
    """
    Final safety net: find long natural-language JSON string values
    that were not selected by the primary extraction algorithm.
    """

    reserved_keys = {
        "name",
        "action",
        "next_role",
        "role",
        "id",
        "type",
        "status",
        "tool_call_id",
        "tool_calls",
        "function",
        "model",
        "created_at",
        "limit",
    }

    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).lower() in reserved_keys:
                continue

            _final_check_json_parts(
                item,
                path + [key],
                block,
                parts,
                max_chars,
                f"{context}.{key}",
                existing_paths,
            )

    elif isinstance(value, list):
        for index, item in enumerate(value):
            _final_check_json_parts(
                item,
                path + [index],
                block,
                parts,
                max_chars,
                f"{context}[{index}]",
                existing_paths,
            )

    elif isinstance(value, str):
        path_key = tuple(path)

        if path_key in existing_paths:
            return

        if len(_natural_words(value)) <= 8:
            return

        _add_translation_part(
            parts,
            block,
            path,
            value,
            context,
            max_chars,
        )

        existing_paths.add(path_key)
        
def build_translation_parts(
    blocks: List[SequenceBlock],
    max_chars: int = 5000,
) -> List[TranslationPart]:

    parts = []

    for block in blocks:

        if block.sequence_id == "PREAMBLE":
            continue

        existing_paths = {
            tuple(part.path)
            for part in parts
            if part.sequence_id == block.sequence_id
        }

        if block.event_type == "PROMPT":
            _extract_prompt_parts(
                block,
                parts,
                max_chars,
            )

            existing_paths = {
                tuple(part.path)
                for part in parts
                if part.sequence_id == block.sequence_id
            }

            try:
                payload = json.loads(block.body.strip())
            except json.JSONDecodeError:
                continue

            _final_check_json_parts(
                payload,
                [],
                block,
                parts,
                max_chars,
                f"sequence[{block.sequence_id}]",
                existing_paths,
            )

            continue

        # First preserve the existing behavior for non-JSON bodies.
        try:
            payload = json.loads(block.body.strip())

        except json.JSONDecodeError:
            _add_translation_part(
                parts,
                block,
                ["$body"],
                block.body,
                f"sequence[{block.sequence_id}].body",
                max_chars,
            )
            continue

        # Final check for valid JSON in every other event type.
        _final_check_json_parts(
            payload,
            [],
            block,
            parts,
            max_chars,
            f"sequence[{block.sequence_id}]",
            existing_paths,
        )

    return parts

def _set_json_path(current, path, new_value):
    if not path:
        return new_value

    key = path[0]

    if key == "$json":
        try:
            parsed = json.loads(current)

        except (json.JSONDecodeError, TypeError) as exc:
            raise ValueError(
                "Cannot decode nested JSON while rebuilding."
            ) from exc

        parsed = _set_json_path(
            parsed,
            path[1:],
            new_value,
        )

        return json.dumps(
            parsed,
            ensure_ascii=False,
            separators=(",", ":"),
        )

    if isinstance(current, dict):
        if key not in current:
            raise ValueError(
                f"JSON path key does not exist: {key}"
            )

        current[key] = _set_json_path(
            current[key],
            path[1:],
            new_value,
        )

        return current

    if isinstance(current, list):
        if not isinstance(key, int) or not 0 <= key < len(current):
            raise ValueError(
                f"Invalid JSON array index: {key}"
            )

        current[key] = _set_json_path(
            current[key],
            path[1:],
            new_value,
        )

        return current

    raise ValueError(
        f"Cannot navigate JSON path at: {key}"
    )

def assemble_translated_blocks(
    blocks: List[SequenceBlock],
    parts: List[TranslationPart],
    translations: Dict[str, str],
) -> str:
    """
    Rebuild the complete source using translated part values.

    Missing, duplicate or unexpected translation IDs are rejected.
    """

    expected_ids = [part.part_id for part in parts]

    if len(expected_ids) != len(set(expected_ids)):
        raise ValueError(
            "Translation parts contain duplicate IDs."
        )

    if not isinstance(translations, dict):
        raise ValueError(
            "Translations must be a dictionary."
        )

    if set(translations) != set(expected_ids):
        missing = set(expected_ids) - set(translations)
        unexpected = set(translations) - set(expected_ids)

        raise ValueError(
            f"Translation ID mismatch. "
            f"Missing: {sorted(missing)}; "
            f"unexpected: {sorted(unexpected)}"
        )

    for part_id, translated_text in translations.items():
        if (
            not isinstance(translated_text, str)
            or not translated_text.strip()
        ):
            raise ValueError(
                f"{part_id}: translation is empty or invalid."
            )

    parts_by_sequence = {}

    for part in parts:
        parts_by_sequence.setdefault(
            part.sequence_id, []
        ).append(part)

    output = []

    for block in blocks:

        sequence_parts = parts_by_sequence.get(
            block.sequence_id,
            [],
        )

        if not sequence_parts:
            output.append(
                block.header + block.body
            )
            continue

        if sequence_parts[0].path == ["$body"]:
            translated_body = "".join(
                part.prefix
                + translations[part.part_id]
                + part.suffix
                for part in sequence_parts
            )

            output.append(
                block.header + translated_body
            )
            continue

        prefix, body, suffix = _split_outer_whitespace(
            block.body
        )

        try:
            payload = json.loads(body)

        except json.JSONDecodeError as exc:
            raise ValueError(
                f"Sequence {block.sequence_id}: "
                "cannot rebuild invalid JSON."
            ) from exc

        parts_by_path = {}

        for part in sequence_parts:
            path_key = tuple(part.path)

            parts_by_path.setdefault(
                path_key, []
            ).append(part)

        for path_key, path_parts in parts_by_path.items():
            replacement = "".join(
                part.prefix
                + translations[part.part_id]
                + part.suffix
                for part in path_parts
            )

            payload = _set_json_path(
                payload,
                list(path_key),
                replacement,
            )

        rebuilt_body = json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
        )

        output.append(
            block.header
            + prefix
            + rebuilt_body
            + suffix
        )

    return "".join(output)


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

            if len(equivalents) < 1:
                raise ValueError(
                    f"{marker_id}: at least one equivalent is required."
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

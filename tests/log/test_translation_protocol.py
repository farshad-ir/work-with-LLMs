import json

from translation_protocol import (
    split_sequences,
    build_marker_catalog,
    build_marker_translation_request,
    validate_marker_translation_response,
    parse_marker_translation_response,
    TranslationPart,
    build_translation_parts,
    assemble_translated_blocks,
)


def test_marker_catalog_excludes_preamble():
    source = (
        "# Debate table for H1 candle ID: 75\n\n"
        "[1] | SYSTEM | CONTEXT\n"
        "System content here.\n"
        "[2] | BUYER | MESSAGE\n"
        "Buyer content here.\n"
    )

    blocks = split_sequences(source)
    markers = build_marker_catalog(blocks)

    assert len(markers) == 4

    assert all(
        marker.sequence_id != "PREAMBLE"
        for marker in markers
    )

def test_split_sequences_preserves_preamble_and_all_content():
    source = (
        "# Debate table for H1 candle ID: 75\n"
        "\n"
        "## FULL DEBATE (RAW - COMPLETE)\n"
        "\n"
        "[1] | SYSTEM | CONTEXT\n"
        "System content.\n"
        "[2] | BUYER | MESSAGE\n"
        "Buyer content.\n"
        "[3] | CRITIC | FINAL_RESULT\n"
        "Final content.\n"
    )

    blocks = split_sequences(source)

    # PREAMBLE must be preserved as the first block.
    assert blocks[0].sequence_id == "PREAMBLE"
    assert blocks[0].role == "DOCUMENT"
    assert blocks[0].event_type == "METADATA"

    expected_preamble = (
        "# Debate table for H1 candle ID: 75\n"
        "\n"
        "## FULL DEBATE (RAW - COMPLETE)\n"
        "\n"
    )
    assert blocks[0].body == expected_preamble

    # All sequence headers must remain present and ordered.
    sequence_blocks = [
        block for block in blocks
        if block.sequence_id != "PREAMBLE"
    ]

    assert [b.sequence_id for b in sequence_blocks] == [
        "1", "2", "3"
    ]

    # Reassembling the blocks must reproduce the source exactly.
    reconstructed = "".join(
        block.header + block.body
        for block in blocks
    )

    assert reconstructed == source

def test_build_marker_translation_request():
    source = (
        "[1] | SYSTEM | CONTEXT\n"
        "System content here and this sentence provides enough natural words.\n"
        "[2] | BUYER | MESSAGE\n"
        "Buyer content here.\n"
    )

    blocks = split_sequences(source)
    markers = build_marker_catalog(blocks)

    request = build_marker_translation_request(markers)

    # All markers must be included in their original order.
    assert len(request["markers"]) == len(markers)

    assert [
        item["marker_id"]
        for item in request["markers"]
    ] == [
        marker.marker_id
        for marker in markers
    ]

    # Marker identity and position must be preserved.
    assert request["markers"][0] == {
        "marker_id": "S1-BEGIN",
        "sequence_id": "1",
        "position": "BEGIN",
        "source_phrase": "System content here",
    }

    # Language direction must be explicit.
    assert request["source_language"] == "English"
    assert request["target_language"] == "Persian"

    # Equivalents must remain suggestions, not fixed translations.
    instructions = " ".join(request["instructions"]).lower()

    assert "suggestions only" in instructions
    assert "fixed translation" in instructions
    assert "full context" in instructions

    # Expected response must preserve marker identity.
    assert "markers" in request["expected_response"]
    assert "marker_id" in (
        request["expected_response"]["markers"][0]
    )
    assert "equivalents" in (
        request["expected_response"]["markers"][0]
    )


def _make_valid_marker_response(markers):
    response_markers = []

    for marker in markers:

        equivalents = []

        if marker.source_phrase.strip():
            equivalents = [
                {
                    "text": "معادل اول",
                    "usage_note": "کاربرد اول",
                },
                {
                    "text": "معادل دوم",
                    "usage_note": "کاربرد دوم",
                },
            ]

        response_markers.append(
            {
                "marker_id": marker.marker_id,
                "equivalents": equivalents,
                "ambiguity_note": None,
            }
        )

    return {"markers": response_markers}

def test_validate_marker_translation_response_accepts_valid_response():
    source = (
        "[1] | SYSTEM | CONTEXT\n"
        "System content here and this sentence provides enough natural words.\n"
        "[2] | BUYER | MESSAGE\n"
        "Buyer content here.\n"
    )

    markers = build_marker_catalog(
        split_sequences(source)
    )

    response = _make_valid_marker_response(markers)

    result = validate_marker_translation_response(
        markers,
        response,
    )

    assert result is response

def test_validate_marker_translation_response_rejects_missing_id():
    source = (
        "[1] | SYSTEM | CONTEXT\n"
        "System content here.\n"
    )

    markers = build_marker_catalog(
        split_sequences(source)
    )

    response = _make_valid_marker_response(markers)
    response["markers"].pop()

    try:
        validate_marker_translation_response(markers, response)
        assert False, "Expected ValueError"
    except ValueError as exc:
        assert "missing marker IDs" in str(exc)

def test_validate_marker_translation_response_rejects_duplicate_id():
    source = (
        "[1] | SYSTEM | CONTEXT\n"
        "System content here.\n"
    )

    markers = build_marker_catalog(
        split_sequences(source)
    )

    response = _make_valid_marker_response(markers)
    response["markers"][1]["marker_id"] = (
        response["markers"][0]["marker_id"]
    )

    try:
        validate_marker_translation_response(markers, response)
        assert False, "Expected ValueError"
    except ValueError as exc:
        assert "duplicate marker_id" in str(exc)

def test_validate_marker_translation_response_rejects_unexpected_id():
    source = (
        "[1] | SYSTEM | CONTEXT\n"
        "System content here.\n"
    )

    markers = build_marker_catalog(
        split_sequences(source)
    )

    response = _make_valid_marker_response(markers)
    response["markers"][0]["marker_id"] = "S999-BEGIN"

    try:
        validate_marker_translation_response(markers, response)
        assert False, "Expected ValueError"
    except ValueError as exc:
        assert "unexpected marker IDs" in str(exc)
        
def test_validate_marker_translation_response_accepts_single_equivalent():
    source = (
        "[1] | SYSTEM | CONTEXT\n"
        "System content here and this sentence provides enough natural words.\n"
    )

    markers = build_marker_catalog(
        split_sequences(source)
    )

    response = _make_valid_marker_response(markers)
    response["markers"][0]["equivalents"] = [
        {
            "text": "معادل فارسی",
            "usage_note": "توضیح کاربرد",
        }
    ]

    result = validate_marker_translation_response(
        markers,
        response,
    )

    assert result["markers"][0]["equivalents"][0]["text"] == "معادل فارسی"


def test_validate_marker_translation_response_rejects_zero_equivalents():
    source = (
        "[1] | SYSTEM | CONTEXT\n"
        "System content here and this sentence provides enough natural words.\n"
    )

    markers = build_marker_catalog(
        split_sequences(source)
    )

    response = _make_valid_marker_response(markers)
    response["markers"][0]["equivalents"] = []

    try:
        validate_marker_translation_response(
            markers,
            response,
        )
        assert False, "Expected ValueError"
    except ValueError as exc:
        assert "at least one equivalent" in str(exc)
        
def test_validate_marker_translation_response_rejects_blank_text():
    source = (
        "[1] | SYSTEM | CONTEXT\n"
        "System content here and this sentence provides enough natural words.\n"
    )

    markers = build_marker_catalog(
        split_sequences(source)
    )

    response = _make_valid_marker_response(markers)
    response["markers"][0]["equivalents"][0]["text"] = "   "

    try:
        validate_marker_translation_response(markers, response)
        assert False, "Expected ValueError"
    except ValueError as exc:
        assert "empty or invalid text" in str(exc)

def test_validate_marker_translation_response_rejects_invalid_structure():
    source = (
        "[1] | SYSTEM | CONTEXT\n"
        "System content here.\n"
    )

    markers = build_marker_catalog(
        split_sequences(source)
    )

    invalid_responses = [
        [],
        {},
        {"markers": "invalid"},
        {"markers": [None]},
    ]

    for response in invalid_responses:

        try:
            validate_marker_translation_response(
                markers,
                response,
            )
            assert False, "Expected ValueError"
        except ValueError:
            pass

def test_validate_marker_translation_response_requires_empty_equivalents():
    source = (
        "[1] | SYSTEM | CONTEXT\n"
        "\n"
    )

    markers = build_marker_catalog(
        split_sequences(source)
    )

    response = _make_valid_marker_response(markers)

    assert all(
        not marker.source_phrase.strip()
        for marker in markers
    )

    response["markers"][0]["equivalents"] = [
        {
            "text": "نباید وجود داشته باشد",
            "usage_note": "توضیح",
        }
    ]

    try:
        validate_marker_translation_response(markers, response)
        assert False, "Expected ValueError"
    except ValueError as exc:
        assert "must have an empty equivalents list" in str(exc)
def test_parse_marker_translation_response_accepts_plain_json():
    raw = """
    {
        "markers": [],
        "status": "ok"
    }
    """

    result = parse_marker_translation_response(raw)

    assert result == {
        "markers": [],
        "status": "ok",
    }

def test_parse_marker_translation_response_accepts_json_fence():
    raw = """```json
{
    "markers": [],
    "status": "ok"
}
```"""

    result = parse_marker_translation_response(raw)

    assert result == {
        "markers": [],
        "status": "ok",
    }

def test_parse_marker_translation_response_accepts_generic_fence():
    raw = """```
{
    "markers": []
}
```"""

    result = parse_marker_translation_response(raw)

    assert result == {
        "markers": [],
    }

def test_parse_marker_translation_response_rejects_invalid_json():
    raw = '{"markers": [}'

    try:
        parse_marker_translation_response(raw)
        assert False, "Expected ValueError"
    except ValueError as exc:
        assert "Invalid JSON response" in str(exc)

def test_parse_marker_translation_response_rejects_empty_input():
    for raw in ("", "   ", "\n\t"):

        try:
            parse_marker_translation_response(raw)
            assert False, "Expected ValueError"
        except ValueError as exc:
            assert "empty" in str(exc)

def test_parse_marker_translation_response_rejects_non_object_json():
    for raw in ("[]", '"hello"', "null", "123"):

        try:
            parse_marker_translation_response(raw)
            assert False, "Expected ValueError"
        except ValueError as exc:
            assert "must be an object" in str(exc)

def test_parse_marker_translation_response_rejects_extra_text():
    raw = """Here is the result:
{"markers": []}
"""

    try:
        parse_marker_translation_response(raw)
        assert False, "Expected ValueError"
    except ValueError as exc:
        assert "Invalid JSON response" in str(exc)

def test_parse_marker_translation_response_rejects_non_string():
    try:
        parse_marker_translation_response({"markers": []})
        assert False, "Expected ValueError"
    except ValueError as exc:
        assert "must be a string" in str(exc)


def _make_prompt_source():
    inner_content = json.dumps(
        [
            "ROLE_INSTRUCTION: Review the market.",
            "BUYER: Analyze the available evidence.",
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    )

    arguments = json.dumps(
        {
            "action": "SPEAK",
            "next_role": "SELLER",
            "instruction": "Analyze the Buyer's conclusion.",
            "reason": "Additional evidence is required.",
            "final_result": "Pending further data.",
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )

    messages = [
        {
            "role": "system",
            "content": "You are acting as CRITIC.",
        },
        {
            "role": "user",
            "content": inner_content,
        },
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "function": {
                        "arguments": arguments,
                    }
                }
            ],
        },
    ]

    body = json.dumps(
        messages,
        ensure_ascii=False,
        separators=(",", ":"),
    )

    return (
        "[1] | SYSTEM | PROMPT\n"
        + body
        + "\n\n"
    )

def test_build_translation_parts_splits_prompt_structurally():

    source = _make_prompt_source()
    blocks = split_sequences(source)

    parts = build_translation_parts(blocks)

    assert [
        part.part_id for part in parts
    ] == [
        "S001-P01",
        "S001-P02",
        "S001-P03",
        "S001-P04",
        "S001-P05",
        "S001-P06",
    ]

    assert parts[0].source_text == (
        "You are acting as CRITIC."
    )

    assert parts[1].source_text == (
        "ROLE_INSTRUCTION: Review the market."
    )

    assert parts[2].source_text == (
        "BUYER: Analyze the available evidence."
    )

    assert parts[3].source_text == (
        "Analyze the Buyer's conclusion."
    )

    # Technical identifiers must not become translation units.
    assert all(
        part.source_text not in ("SPEAK", "SELLER")
        for part in parts
    )

def test_assemble_translation_parts_preserves_json_structure():

    source = _make_prompt_source()
    blocks = split_sequences(source)

    parts = build_translation_parts(blocks)

    # Identity translation must reproduce the original source.
    translations = {
        part.part_id: part.source_text
        for part in parts
    }

    rebuilt = assemble_translated_blocks(
        blocks,
        parts,
        translations,
    )

    assert rebuilt == source

def test_assemble_translation_parts_replaces_nested_values():

    source = _make_prompt_source()
    blocks = split_sequences(source)

    parts = build_translation_parts(blocks)

    translations = {
        part.part_id: f"ترجمه {index + 1}"
        for index, part in enumerate(parts)
    }

    rebuilt = assemble_translated_blocks(
        blocks,
        parts,
        translations,
    )

    rebuilt_body = rebuilt.split("\n", 1)[1].strip()
    messages = json.loads(rebuilt_body)

    assert messages[0]["content"] == "ترجمه 1"

    nested_content = json.loads(
        messages[1]["content"]
    )

    assert nested_content == [
        "ترجمه 2",
        "ترجمه 3",
    ]

    arguments = json.loads(
        messages[2]["tool_calls"][0]["function"]["arguments"]
    )

    assert arguments["instruction"] == "ترجمه 4"
    assert arguments["reason"] == "ترجمه 5"
    assert arguments["final_result"] == "ترجمه 6"

    assert arguments["action"] == "SPEAK"
    assert arguments["next_role"] == "SELLER"

def test_build_translation_parts_accepts_oversized_unit():

    long_text = (
        "This is a sentence that exceeds the limit. "
        * 500
    )

    source = (
        "[1] | BUYER | MESSAGE\n"
        + long_text
        + "\n"
    )

    blocks = split_sequences(source)

    parts = build_translation_parts(
        blocks,
        max_chars=10,
    )

    assert len(parts) == 1
    
    assert (
        parts[0].prefix
        + parts[0].source_text
        + parts[0].suffix
    ) == blocks[0].body



def test_build_translation_parts_splits_long_body_at_paragraph_boundaries():

    body = (
        "First paragraph contains enough English text.\n\n"
        "Second paragraph contains more English text.\n\n"
        "Third paragraph contains the final English text.\n"
    )

    source = (
        "[1] | BUYER | MESSAGE\n"
        + body
    )

    blocks = split_sequences(source)

    parts = build_translation_parts(
        blocks,
        max_chars=50,
    )

    assert len(parts) == 3

    assert [
        part.source_text
        for part in parts
    ] == [
        "First paragraph contains enough English text.",
        "Second paragraph contains more English text.",
        "Third paragraph contains the final English text.",
    ]

    translations = {
        part.part_id: part.source_text
        for part in parts
    }

    rebuilt = assemble_translated_blocks(
        blocks,
        parts,
        translations,
    )

    assert rebuilt == source



def test_assemble_translation_parts_rejoins_split_json_string():

    content = (
        "First instruction paragraph is sufficiently long.\n\n"
        "Second instruction paragraph is also sufficiently long.\n\n"
        "Third instruction paragraph completes the content.\n"
    )

    messages = [
        {
            "role": "user",
            "content": content,
        }
    ]

    body = json.dumps(
        messages,
        ensure_ascii=False,
        separators=(",", ":"),
    )

    source = (
        "[1] | SYSTEM | PROMPT\n"
        + body
        + "\n"
    )

    blocks = split_sequences(source)

    parts = build_translation_parts(
        blocks,
        max_chars=50,
    )

    assert len(parts) == 3

    assert all(
        part.path == [0, "content"]
        for part in parts
    )

    translations = {
        part.part_id: part.source_text
        for part in parts
    }

    rebuilt = assemble_translated_blocks(
        blocks,
        parts,
        translations,
    )

    assert rebuilt == source

    rebuilt_body = rebuilt.split("\n", 1)[1].strip()
    rebuilt_messages = json.loads(rebuilt_body)

    assert rebuilt_messages[0]["content"] == content





def test_build_translation_parts_rejects_invalid_prompt_json():

    source = (
        "[1] | SYSTEM | PROMPT\n"
        "This is not valid JSON.\n"
    )

    blocks = split_sequences(source)

    try:
        build_translation_parts(blocks)
        assert False, "Expected ValueError"

    except ValueError as exc:
        assert "PROMPT is not valid JSON" in str(exc)

def test_assemble_translation_parts_rejects_missing_part():

    source = _make_prompt_source()
    blocks = split_sequences(source)

    parts = build_translation_parts(blocks)

    translations = {
        part.part_id: part.source_text
        for part in parts[:-1]
    }

    try:
        assemble_translated_blocks(
            blocks,
            parts,
            translations,
        )
        assert False, "Expected ValueError"

    except ValueError as exc:
        assert "Translation ID mismatch" in str(exc)


def test_marker_catalog_extracts_actual_prompt_content():
    source = (
        '[24] | SYSTEM | PROMPT\n'
        '[{"role":"system","content":'
        '"You are acting as CRITIC in the MT5 Adversarial '
        'Deliberation System (MADS)"}]\n'
    )

    blocks = split_sequences(source)
    markers = build_marker_catalog(
        blocks,
        word_count=5,
    )

    assert markers[0].source_phrase == (
        "You are acting as CRITIC"
    )
    assert markers[1].source_phrase == (
        "in Adversarial Deliberation System MADS"
    )


def test_remove_short_delimited_segments():
    from translation_protocol import (
        _remove_short_delimited_segments
    )

    source = (
        '"role":"system",'
        '"content":"You are acting as CRITIC '
        'in the MADS deliberation system"'
    )

    result = _remove_short_delimited_segments(source)

    assert result == (
        "You are acting as CRITIC "
        "in the MADS deliberation system"
    )


def test_remove_short_segments_preserves_undelimited_text():
    from translation_protocol import (
        _remove_short_delimited_segments
    )

    source = "System content here."

    result = _remove_short_delimited_segments(source)

    assert result == source

def test_marker_pair_excludes_h1_identifier_and_tool_tail():

    from translation_protocol import _extract_boundary_pair

    messages = [
        {
            "role": "system",
            "content": "You are acting as BUYER."
        },
        {
            "role": "assistant",
            "content": (
                "Next Step: Request a larger batch "
                "(e.g., 15) to ensure sequential "
                "candle observation past H1 75."
            ),
            "tool_calls": [
                {
                    "id": "call-example",
                    "type": "function",
                    "function": {
                        "name": "LLM-SELQ",
                        "arguments": '{"limit": 15}'
                    }
                }
            ]
        },
        {
            "role": "tool",
            "content": '{"h1_candles": 15}'
        }
    ]

    source = (
        "[19] | SYSTEM | PROMPT\n"
        + json.dumps(messages)
        + "\n"
    )

    blocks = split_sequences(source)

    begin_phrase, end_phrase = _extract_boundary_pair(
        blocks[0].body,
        4
    )

    assert begin_phrase == "You are acting as BUYER"

    assert end_phrase == (
        "sequential candle observation past"
    )


def test_boundary_pair_requires_eight_non_overlapping_words():

    from translation_protocol import _extract_boundary_pair

    begin_phrase, end_phrase = _extract_boundary_pair(
        "one two three four five six seven",
        4
    )

    assert begin_phrase == ""
    assert end_phrase == ""

def test_boundary_pair_returns_exactly_four_words_each():

    from translation_protocol import _extract_boundary_pair

    source = (
        "The market is moving upward "
        "while the sellers remain active today."
    )

    begin_phrase, end_phrase = _extract_boundary_pair(
        source,
        4
    )

    assert begin_phrase == "The market is moving"
    assert end_phrase == "sellers remain active today"

    assert len(begin_phrase.split()) == 4
    assert len(end_phrase.split()) == 4
    


from translation_protocol import (
    split_sequences,
    build_marker_catalog,
    build_marker_translation_request,
    validate_marker_translation_response,
    parse_marker_translation_response,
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
        "System content here.\n"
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
        "System content here.\n"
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

def test_validate_marker_translation_response_rejects_wrong_order():
    source = (
        "[1] | SYSTEM | CONTEXT\n"
        "System content here.\n"
    )

    markers = build_marker_catalog(
        split_sequences(source)
    )

    response = _make_valid_marker_response(markers)
    response["markers"].reverse()

    try:
        validate_marker_translation_response(markers, response)
        assert False, "Expected ValueError"
    except ValueError as exc:
        assert "order" in str(exc)

def test_validate_marker_translation_response_rejects_wrong_count():
    source = (
        "[1] | SYSTEM | CONTEXT\n"
        "System content here.\n"
    )

    markers = build_marker_catalog(
        split_sequences(source)
    )

    for count in (0, 1, 5):

        response = _make_valid_marker_response(markers)
        response["markers"][0]["equivalents"] = [
            {
                "text": f"معادل {i}",
                "usage_note": f"کاربرد {i}",
            }
            for i in range(count)
        ]

        try:
            validate_marker_translation_response(
                markers,
                response,
            )
            assert False, (
                f"Expected ValueError for count={count}"
            )
        except ValueError as exc:
            assert "2 to 4 equivalents" in str(exc)

def test_validate_marker_translation_response_rejects_blank_text():
    source = (
        "[1] | SYSTEM | CONTEXT\n"
        "System content here.\n"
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

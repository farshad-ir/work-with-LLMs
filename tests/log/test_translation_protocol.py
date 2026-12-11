
from translation_protocol import (
    split_sequences,
    build_marker_catalog,
    build_marker_translation_request,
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

"""The deterministic redaction pass, on the invented robot 27ABC only."""

import json
import math
import random
import re
from pathlib import Path

import pytest
import yaml

from plank.server.cache.mass import compared_mass
from plank.server.cache.render import EXTRACTION, Release, render
from plank.server.cache.robot import Robot
from plank.server.redaction import text
from plank.server.redaction.messages import StreamRestorer, redact_request, restore_message
from plank.server.redaction.secrets import Secrets, number_text, secrets_of
from plank.server.redaction.text import (
    PLACEHOLDER,
    Learned,
    RedactionError,
    Restorer,
    Table,
    json_string,
    numbers_in,
    value_of_number,
)
from plank.server.settings import ServerSettings
from plank.shared.extraction import CadReading, Extraction, Transform
from plank.shared.gears import work_out_drives

KEY = b"k" * 32


@pytest.fixture
def secrets(reading, convention, gear_words):
    return secrets_of("demo", reading, convention, work_out_drives(reading, convention, gear_words))


@pytest.fixture
def table(secrets):
    return Table(secrets, KEY)


def test_the_robots_names_and_numbers_are_secrets(secrets):
    for name in (
        "27ABC-300-001 Arm Plate",
        "27ABC-300-001 Arm Plate.ipt",
        "27ABC-300-001",
        "27ABC",
        "27ABC-300",
    ):
        assert name in secrets.names
    for number in ("101.6", "254", "1.2", "4", "10"):  # a mount, a mass, and the inches the designer typed
        assert number in secrets.numbers
    assert "0" not in secrets.numbers
    assert "MOUNT_CAMERA_X" in secrets.context and "CAMERA" in secrets.context


def test_gear_teeth_and_ratios_are_secrets(secrets):
    assert {"6", "10", "60"} <= secrets.numbers


def test_one_ordinary_word_is_left_to_the_model():
    secrets = Secrets()
    for word in ("none", "arm", "Jordan", "arm_motor", "Kraken X60"):
        secrets.add_name(word)
    assert secrets.names == {"Jordan", "arm_motor", "Kraken X60"}


def test_no_name_or_larger_number_of_the_robot_is_left_in_its_redacted_cache(fixtures, table, secrets):
    for file in sorted((fixtures / "expected").rglob("*.md")):
        if file.name == EXTRACTION:
            continue
        redacted = table.redact(file.read_text(encoding="utf-8"))
        folded = redacted.casefold()
        for name in secrets.names:
            assert name.casefold() not in folded, (file.name, name)
        for written in numbers_in(redacted):
            number = number_text(value_of_number(written))
            assert number not in secrets.numbers or len(written) <= 2, (file.name, written)


def test_library_parts_stay_readable(secrets):
    assert not any("Example Motor" in name for name in secrets.names)


def test_number_text_has_one_form():
    assert number_text(101.6) == number_text(101.600) == "101.6"
    assert number_text(-3.0) == "3"
    assert number_text(0.0004) == "0"


def test_names_and_numbers_become_placeholders(table):
    text = "27ABC-300-001 Arm Plate weighs 1.200 kg and the camera sits 101.600 mm forward."
    redacted = table.redact(text)
    for secret in ("27ABC", "Arm Plate", "1.200", "101.600"):
        assert secret not in redacted
    assert " kg" in redacted and " mm forward." in redacted
    assert len(PLACEHOLDER.findall(redacted)) == 3


def test_the_same_value_gets_the_same_placeholder_in_every_request(secrets):
    one, two = Table(secrets, KEY), Table(secrets, KEY)
    text = "MOUNT_CAMERA_X is 101.6 mm in 27abc-300-001 arm plate.ipt"
    assert one.redact(text) == two.redact(text)
    # The same letters, so that an AI sees that both are one number
    assert one.redact("101.600 mm") == one.redact("101.6 mm").replace(" mm", "_Z2 mm")


def test_another_key_gives_other_placeholders(secrets):
    assert Table(secrets, KEY).redact("101.6 mm") != Table(secrets, b"x" * 32).redact("101.6 mm")


def test_a_short_key_is_refused(secrets):
    with pytest.raises(RedactionError):
        Table(secrets, b"short")


def test_small_numbers_only_with_a_unit_a_ratio_or_a_name_beside_them():
    table = Table(Secrets(numbers={"4", "6", "60", "5"}, context={"MOTOR_ARM_PORT", "ARM"}), KEY)
    assert "4" not in table.redact("4 in")
    assert "60" not in table.redact("a 60T gear")
    assert "6:" not in table.redact("a ratio of 6:1")
    assert "5" not in table.redact("MOTOR_ARM_PORT = 5")
    assert "5" not in table.redact("| ARM | 5 |")
    assert table.redact("step 4 of 6, then 60 more") == "step 4 of 6, then 60 more"
    assert table.redact("int x = 4;") == "int x = 4;"


def test_larger_numbers_are_hidden_anywhere():
    table = Table(Secrets(numbers={"254", "1.2"}), KEY)
    assert "254" not in table.redact("double z = 254;")
    assert "1.2" not in table.redact("mass = 1.2")


def test_numbers_inside_words_and_versions_stay():
    table = Table(Secrets(numbers={"254", "27", "13"}, context={"X"}), KEY)
    text = "v0013 of 27ABC, Python 3.13, x254y, X 1254"
    assert table.redact(text) == text


def test_names_are_found_whatever_their_case_and_restored_as_written(table):
    redacted = table.redact("the arm plate file is 27abc-300-001 ARM PLATE.ipt")
    assert "27abc" not in redacted.lower()
    assert table.restore(redacted) == "the arm plate file is 27abc-300-001 ARM PLATE.ipt"


def test_a_longer_name_wins_over_a_shorter_one_inside_it(table):
    redacted = table.redact("27ABC-300-001 Arm Plate.ipt")
    assert len(PLACEHOLDER.findall(redacted)) == 1


def test_restore_gives_back_the_text(table):
    text = "MOUNT_CAMERA_X = 101.6 mm in 27ABC-300-001 Arm Plate.ipt; mass 1.2 kg; 4 in"
    assert table.restore(table.redact(text)) == text


def test_code_written_with_placeholders_runs_after_restoring(table):
    """What a model writes with the placeholders it saw becomes a program with the real values."""
    redacted = table.redact("The camera is at 101.6 mm and the plate weighs 1.2 kg.")
    x, mass = PLACEHOLDER.finditer(redacted)
    code = f"CAMERA_X_MM = {x[0]}\nPLATE_KG = {mass[0]}\nresult = CAMERA_X_MM * PLATE_KG\n"
    space = {}
    exec(table.restore(code), space)  # noqa: S102 (our own invented code)
    assert space["result"] == pytest.approx(101.6 * 1.2)


def test_restored_text_redacts_to_the_same_placeholders(table):
    """A conversation is sent again with the restored reply in it: it must give the same request as before."""
    reply = table.redact("Use 101.6 mm from 27ABC-300-001 Arm Plate.ipt")
    assert table.redact(table.restore(reply)) == reply


def test_unknown_placeholders_stay_as_they_are(table):
    assert table.restore("PLANK_N_AAAAAAAAAA") == "PLANK_N_AAAAAAAAAA"


def test_restoring_inside_json_escapes_the_value():
    table = Table(Secrets(names={'Odd "name" \\ here'}), KEY)
    placeholder = table.redact('Odd "name" \\ here')
    assert json.loads('{"a": "' + table.restore(placeholder, json_string) + '"}') == {
        "a": 'Odd "name" \\ here'
    }


@pytest.mark.parametrize("seed", range(40))
def test_streamed_pieces_give_the_same_text_wherever_they_are_cut(table, seed):
    text = table.redact("At 101.6 mm, 27ABC-300-001 Arm Plate.ipt weighs 1.2 kg. PLANK_ and PLAN stay. P")
    cuts = sorted(random.Random(seed).sample(range(1, len(text)), 8))
    pieces = [text[a:b] for a, b in zip([0, *cuts], [*cuts, len(text)], strict=True)]
    restorer = Restorer(table)
    out = "".join(restorer.feed(piece) for piece in pieces) + restorer.finish()
    assert out == table.restore(text)


def test_a_stream_holds_back_only_what_could_be_a_placeholder(table):
    restorer = Restorer(table)
    assert restorer.feed("Hello PLA") == "Hello "
    assert restorer.feed("Y") == "PLAY"


def test_a_request_is_redacted_and_keeps_its_shape(table):
    body = {
        "model": "claude-opus-5-5",
        "system": [
            {"type": "text", "text": "x-anthropic-billing-header"},
            {"type": "text", "text": "27ABC rules"},
        ],
        "messages": [
            {"role": "user", "content": "What is MOUNT_CAMERA_X in 27ABC-300-001 Arm Plate.ipt?"},
            {
                "role": "assistant",
                "content": [
                    {"type": "thinking", "thinking": "27ABC", "signature": "sig"},
                    {
                        "type": "tool_use",
                        "id": "t1",
                        "name": "get_part",
                        "input": {"file": "27ABC-300-001 Arm Plate"},
                    },
                ],
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "t1",
                        "content": [
                            {"type": "text", "text": "101.600 mm", "cache_control": {"type": "ephemeral"}}
                        ],
                    }
                ],
            },
        ],
        "tools": [{"name": "get_part", "description": "Reads a part", "input_schema": {"type": "object"}}],
        "context_management": {"edits": []},
    }
    redacted = redact_request(body, table)
    flat = json.dumps(redacted)
    assert "101.600" not in flat and "Arm Plate" not in flat
    assert redacted["messages"][1]["content"][0] == body["messages"][1]["content"][0]  # thinking as it was
    assert redacted["system"][0] == body["system"][0]
    assert redacted["messages"][2]["content"][0]["content"][0]["cache_control"] == {"type": "ephemeral"}
    assert redacted["context_management"] == body["context_management"] and redacted["model"] == body["model"]
    assert redacted["tools"] == body["tools"]
    assert "27ABC" in json.dumps(body)  # the original is not changed


@pytest.mark.parametrize("block", [{"type": "video", "source": {}}, {"source": {}}, "text"])
def test_content_the_pass_cannot_read_is_refused(table, block):
    body = {"messages": [{"role": "user", "content": [block]}]}
    with pytest.raises(RedactionError):
        redact_request(body, table)


def test_pictures_and_pdfs_are_left_out_and_the_conversation_goes_on(table):
    picture = {"type": "image", "source": {"data": "SECRET"}, "cache_control": {"type": "ephemeral"}}
    pdf = {"type": "document", "source": {"data": "SECRET"}, "title": "SECRET", "context": "SECRET"}
    result = {"type": "tool_result", "tool_use_id": "t", "content": [picture]}
    body = redact_request({"messages": [{"role": "user", "content": [result, pdf]}]}, table)
    assert "SECRET" not in json.dumps(body)
    (inner,), second = body["messages"][0]["content"][0]["content"], body["messages"][0]["content"][1]
    assert inner["type"] == "text" and "left out a picture" in inner["text"]
    assert inner["cache_control"] == {"type": "ephemeral"}
    assert second == {"type": "text", "text": second["text"]} and "left out a PDF" in second["text"]


def test_a_whole_reply_is_restored_except_thinking(table):
    placeholder = table.redact("101.6")
    message = {
        "content": [
            {"type": "thinking", "thinking": placeholder, "signature": "s"},
            {"type": "text", "text": f"x = {placeholder}"},
            {"type": "tool_use", "id": "t", "name": "w", "input": {"code": f"x = {placeholder}"}},
        ]
    }
    restored = restore_message(message, table)
    assert restored["content"][0]["thinking"] == placeholder
    assert restored["content"][1]["text"] == "x = 101.6"
    assert restored["content"][2]["input"] == {"code": "x = 101.6"}


def _stream(table, pieces_text, pieces_json):
    events = [
        {"type": "message_start", "message": {"content": []}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}},
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "thinking_delta", "thinking": "PLANK_N_"},
        },
        {"type": "content_block_stop", "index": 0},
        {"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}},
        *[
            {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": p}}
            for p in pieces_text
        ],
        {"type": "content_block_stop", "index": 1},
        {
            "type": "content_block_start",
            "index": 2,
            "content_block": {"type": "tool_use", "id": "t", "input": {}},
        },
        *[
            {
                "type": "content_block_delta",
                "index": 2,
                "delta": {"type": "input_json_delta", "partial_json": p},
            }
            for p in pieces_json
        ],
        {"type": "content_block_stop", "index": 2},
        {"type": "message_delta", "delta": {"stop_reason": "tool_use"}},
        {"type": "message_stop"},
    ]
    restorer = StreamRestorer(table)
    return [out for event in events for out in restorer.events(event)]


def _joined(events, index, field):
    return "".join(
        e["delta"][field] for e in events if e["type"] == "content_block_delta" and e["index"] == index
    )


def test_a_placeholder_with_a_p_in_it_is_restored_wherever_it_is_cut():
    """K65, found in the leak test: PLANK_N_JKSP was cut after its own P, and only that P was held."""
    secrets = Secrets()
    for number in range(100, 400):
        secrets.add_number(number)
    table = Table(secrets, KEY)
    with_p = [p for p in table.value_of if "P" in p[8:]]
    assert len(with_p) > 20
    for placeholder in with_p:
        text = f"X = {placeholder} mm, then PLANK and P"
        for one in range(1, len(text)):
            for two in range(one + 1, min(one + 15, len(text))):
                restorer = Restorer(table, str)
                pieces = (text[:one], text[one:two], text[two:])
                out = "".join(restorer.feed(piece) for piece in pieces) + restorer.finish()
                assert out == table.restore(text), (placeholder, one, two)


def test_a_streamed_reply_is_restored_when_placeholders_are_cut_between_events(table):
    name = table.redact("27ABC-300-001 Arm Plate.ipt")
    number = table.redact("101.6")
    text = f"Open {name}, the offset is {number}"
    tool = json.dumps({"code": f"X = {number}  # {name}"})
    events = _stream(
        table, [text[:7], text[7:14], text[14:40], text[40:]], [tool[:12], tool[12:20], tool[20:]]
    )
    assert _joined(events, 1, "text") == "Open 27ABC-300-001 Arm Plate.ipt, the offset is 101.6"
    assert json.loads(_joined(events, 2, "partial_json")) == {
        "code": "X = 101.6  # 27ABC-300-001 Arm Plate.ipt"
    }
    assert _joined(events, 0, "thinking") == "PLANK_N_"  # thinking is never changed
    assert [e["type"] for e in events][-2:] == ["message_delta", "message_stop"]
    stop = next(i for i, e in enumerate(events) if e["type"] == "content_block_stop" and e["index"] == 1)
    assert events[stop - 1]["type"] == "content_block_delta"  # every piece came out before its block ended


def test_a_delta_that_does_not_fit_its_block_is_refused(table):
    restorer = StreamRestorer(table)
    restorer.events(
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}
    )
    with pytest.raises(RedactionError):
        restorer.events({"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta"}})


def test_a_long_text_sent_again_gives_the_same_result(table):
    text = "27ABC-300-001 Arm Plate.ipt weighs 1.2 kg. " * 20
    assert table.redact(text) == table.redact(text) == table._redact(text)


def test_tool_changes_pass_unchanged(table):
    """Claude Code adds tools in the middle of a conversation (Anthropic's mid-conversation tool changes)."""
    added = {"type": "tool_addition", "tool": {"type": "tool_reference", "name": "Read"}}
    removed = {"type": "tool_removal", "tool": {"type": "tool_reference", "name": "Write"}}
    body = {"messages": [{"role": "user", "content": "hi"}, {"role": "system", "content": [added, removed]}]}
    assert redact_request(body, table)["messages"][1]["content"] == [added, removed]


def test_tools_found_by_a_tool_search_pass_unchanged(table):
    """Claude Code's own tool search answers with tool references (seen in the leak test, 2026-12-19)."""
    found = [{"type": "tool_reference", "tool_name": "mcp__plank__get_part"}]
    result = {"type": "tool_result", "tool_use_id": "toolu_1", "content": found}
    body = {"messages": [{"role": "user", "content": [result]}]}
    assert redact_request(body, table)["messages"][0]["content"][0]["content"] == found


# --- Found in the bug hunt of 2026-12-21 --------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "double r = 5.9028;",
        "float r = 5.9028f;",  # Java and C++ write an f, a d or an L behind a number
        "60.0f, 60.0, 60.00 and 254L",
        "\u00d873.215 and x73.215",
        "73.215mm\u00b2, 73.215mm2, 73.215 kg\u00b7mm\u00b2 and 73.215V",
        "1,234.5 mm, 1234.5 mm and f(254,254)",
        "7.3215e1 and .5 in",
        "arm = Gro\u00df Arm, GROSS ARM or gross arm",
        "27ABC-300 Halter [L], 27ABC-300_x and ROBOT_27ABC",
        "a name that goes on in the next line: Print\nBracket",
        "Pr\u0131nt Bracket",  # Python takes a dotless i for an i when it ignores case
        "kArmRatio = 60 and ARM_RATIO = 60;",
    ],
)
def test_every_spelling_is_hidden_and_comes_back_exactly(text):
    """A file that Claude Code reads and changes must not change where Claude did not touch it: 60.0 that
    comes back as 60 makes 1 / 60 zero in Java."""
    secrets = Secrets(context={"MOTOR_ARM_RATIO", "ARM"})
    for name in ("Gro\u00df Arm", "27ABC-300 Halter [L]", "Print Bracket", "27ABC", "27ABC-300"):
        secrets.add_name(name)
    for value in (5.9028, 60, 254, 73.215, 1234.5, 0.5):
        secrets.add_number(value)
    table = Table(secrets, KEY)
    redacted = table.redact(text)
    for left in (
        "9028",
        "60",
        "254",
        "215",
        "234",
        "3215",
        ".5",
        "ARM,",
        "ross",
        "Halter",
        "27ABC",
        "racket",
    ):
        assert left not in PLACEHOLDER.sub("", redacted), redacted
    assert table.restore(redacted) == text


def test_zeros_at_the_end_do_not_make_another_number():
    table = Table(Secrets(numbers={"60"}), KEY)
    plain = table.redact("60 deg").removesuffix(" deg")
    assert table.redact("60.0") == f"{plain}_Z1" and table.redact("60.000") == f"{plain}_Z3"
    assert table.restore(f"{plain}_Z1 {plain}") == "60.0 60"


def test_an_ending_that_is_cut_from_its_placeholder_waits_for_it():
    table = Table(Secrets(numbers={"254"}), KEY)
    text = f"x = {table.redact('254.0')}; y = {table.redact('254')}"
    for one in range(1, len(text)):
        for two in range(one, len(text)):
            restorer = Restorer(table)
            pieces = (text[:one], text[one:two], text[two:])
            assert "".join(map(restorer.feed, pieces)) + restorer.finish() == "x = 254.0; y = 254"


def test_a_ratio_shown_with_four_decimals_is_hidden():
    """Rounded once it is 2.345, and rounded from what CAD.md shows it is 2.346."""
    for step in range(2000):
        value = 2 + step * 0.00271
        secrets = Secrets()
        secrets.add_number(value)
        assert f"{value:.4f}" not in Table(secrets, KEY).redact(f"| {value:.4f}:1 |")


def test_many_versions_of_a_robot_do_not_run_out_of_placeholders():
    """With 6 letters, 60,000 numbers gave two of them the same one, and the gateway stayed closed."""
    secrets = Secrets(numbers={f"{number / 8:.3f}".rstrip("0") for number in range(1, 60_000, 2)})
    assert len(Table(secrets, KEY).value_of) == len(secrets.numbers) == 30_000


def test_text_inside_tool_input_is_hidden_wherever_it_stands(table):
    """Claude Code keeps the answers to its questions under the text of each question."""
    asked = {"answers": {"Is 27ABC-300-001 Arm Plate.ipt 101.6 mm away?": "yes"}, "27ABC": 1}
    message = {
        "role": "assistant",
        "content": [{"type": "tool_use", "id": "t", "name": "Ask", "input": asked}],
    }
    redacted = redact_request({"messages": [message]}, table)
    assert "27ABC" not in json.dumps(redacted) and "101.6" not in json.dumps(redacted)
    assert restore_message(redacted["messages"][0], table)["content"][0]["input"] == asked


@pytest.mark.parametrize(
    "body",
    [
        {"system": {"text": "27ABC"}, "messages": []},
        {"messages": "27ABC"},
        {"messages": [None]},
        {"messages": [{"role": "user", "content": [{"type": "text"}]}]},
    ],
)
def test_a_request_of_an_unknown_form_is_refused(table, body):
    with pytest.raises(RedactionError):
        redact_request(body, table)


def test_what_was_learned_is_restored_by_a_later_table(secrets):
    """A new version makes a new table in the middle of a conversation."""
    learned = Learned()
    first = Table(secrets, KEY, learned)
    seen = first.redact("27abc-300-001 arm plate and 1.0160e2"), first.hide_numbers("980.25 rpm")
    later = Table(secrets, KEY, learned)
    assert later.restore(" ".join(seen)) == "27abc-300-001 arm plate and 1.0160e2 980.25 rpm"
    assert "980.25" not in later.redact("it is 980.25")


def test_every_text_that_a_designer_wrote_is_hidden_in_the_cache(reading, convention):
    """Odd names in every place where designers write one, looked for in every rendered file."""
    robot = json.loads(reading.model_dump_json())
    top = robot["top_assembly"]
    folder = top.split("/")[0]
    plate = next(d for d in robot["documents"] if "Arm Plate" in d["path"])
    was, now = plate["path"], f"{folder}/27ABC-300-001 Secret Holder [L] & Co.ipt"
    plate |= {"path": now, "properties": {"Description": 'Two "odd" *words*', "Vendor": "Long " * 140}}
    plate["parameters"] = [
        {"name": "NOTE", "expression": "", "unit": "text", "kind": "text", "value": "ask [Zoe] | now"}
    ]
    for occurrence in robot["occurrences"]:
        if occurrence["document"] == was:
            occurrence["document"] = now
    robot["occurrences"].append(
        {
            "path": ["Hidden Ballast:1"],
            "document": {"not_extracted": "a virtual component"},
            "transform": {"not_extracted": "a virtual component"},
        }
    )
    robot["missing_files"].append({"name": "27ABC-300-009 Lost Lever.ipt", "placements": 1})
    main = next(d for d in robot["documents"] if d["path"] == top)
    side = next(o["path"] for o in robot["occurrences"] if len(o["path"]) == 1)
    main["joints"] = [
        {"name": "Climber Pivot:1", "type": "Rotational", "occurrence_a": side, "occurrence_b": None}
    ]
    changed = CadReading.model_validate(robot)
    extraction = Extraction(
        **changed.model_dump(), project="demo", version="v0001", manifest_sha256="0" * 64,
        extractor_version="1", inventor_build="2027",
    )  # fmt: skip
    table = Table(secrets_of("demo", changed, convention), KEY)
    files = render(extraction, Release(pushed_by="Pat", libraries=[]), convention)
    del files[EXTRACTION]
    shown, hidden = "\n".join(files.values()), "\n".join(map(table.redact, files.values()))
    for word in ("Secret", "Holder", "Two", "odd", "Long", "Zoe", "Ballast", "Lost Lever", "Climber Pivot"):
        assert word in shown and word not in hidden, word


def test_a_mass_that_only_the_cache_works_out_is_hidden(reading, convention):
    robot = json.loads(reading.model_dump_json())
    top = next(d for d in robot["documents"] if d["path"] == robot["top_assembly"])
    top["parameters"] = [
        {"name": "MEASURED_MASS", "expression": "50 kg", "unit": "kg", "kind": "mass", "value": 50.0},
        {
            "name": "MEASURED_MASS_EXCLUDES",
            "expression": "none",
            "unit": "text",
            "kind": "text",
            "value": "none",
        },
    ]
    top["mass"] |= {"mass_kg": 48.7654, "overridden": False}
    changed = CadReading.model_validate(robot)
    assert math.isclose(compared_mass(Robot(changed, convention)), 48.7654)
    assert "48.765" in secrets_of("demo", changed, convention).numbers


# --- Ordinary numbers that stay readable (decision 85) ------------------------------------------------

ORDINARY = Secrets(numbers={"0.02", "0.5", "2.5", "20", "25.4", "500", "1000", "101.6"}, context={"ARM"})


@pytest.mark.parametrize(
    "text",
    [
        "a loop time of 0.02 s, or 20 ms",
        "write 500 words",
        "set(0.5); wait(0.50);",
        "50 % of 1,000 is 500",
        "inches * 25.4",
        "about 500.",
    ],
)
def test_ordinary_numbers_stay_readable_although_the_cad_has_them(text):
    readable = Table(ORDINARY, KEY, readable=ServerSettings().readable_numbers)
    assert readable.redact(text) == text
    if "%" not in text:
        assert Table(ORDINARY, KEY).redact(text) != text


@pytest.mark.parametrize(
    "text",
    [
        "500 mm",
        "500.0 mm",
        "0.5 kg",
        "0.5in",
        "2.5:1",
        "ARM_LENGTH = 500",
        "kArmGain = 0.5",
        "(500.000, 0.000, 0.000) mm",  # as the cache writes it
        "0.500",
        "| Stock | 2.500 |",
        "wait 101.6 s",  # not in the list
    ],
)
def test_they_are_hidden_where_they_speak_of_the_cad(text):
    table = Table(ORDINARY, KEY, readable=ServerSettings().readable_numbers)
    redacted = table.redact(text)
    assert PLACEHOLDER.search(redacted) and table.restore(redacted) == text
    assert not re.search(r"500|0\.5|2\.5|101", PLACEHOLDER.sub("", redacted))


def test_the_settings_file_and_the_built_in_list_are_the_same():
    """The server on Linux has no config folder, so it uses the list in settings.py."""
    file = yaml.safe_load(Path("config/server.yaml").read_text(encoding="utf-8"))
    assert file["readable_numbers"] == ServerSettings().readable_numbers


# --- Where bought parts are ---------------------------------------------------------------------------


def test_places_of_library_parts_are_hidden_but_not_their_names(fixtures, table):
    text = table.redact((fixtures / "expected" / "library-places.md").read_text(encoding="utf-8"))
    assert "| Example Motor.ipt |" in text and "Example Encoder:1" in text
    for place in ("45.720", "300.000", "50.000", "30.000", "60.000"):
        assert place not in text


def test_a_rotation_is_hidden_only_as_exactly_as_the_cad_has_it(reading, convention):
    camera = next(o for o in reading.occurrences if o.path[-1].startswith("Example Encoder"))
    c, s = math.cos(math.radians(28)), math.sin(math.radians(28))
    turned = Transform(rotation=((c, -s, 0), (s, c, 0), (0, 0, 1)), translation_mm=(1.234, 0, 0))
    placed = [o.model_copy(update={"transform": turned}) if o is camera else o for o in reading.occurrences]
    table = Table(secrets_of("demo", reading.model_copy(update={"occurrences": placed}), convention), KEY)
    text = f"({c:.6f}, {-s:.6f}, 0.000000) at 1.234"
    redacted = table.redact(text)
    assert not re.search(r"0\.88|0\.46|1\.23", redacted) and "0.000000" in redacted
    assert table.restore(redacted) == text
    assert table.redact("gains 0.883 and 0.469") == "gains 0.883 and 0.469"


# --- Finding names with a tree --------------------------------------------------------------------------


def one_by_one(names):
    """The plain way: every name in turn, the longest first."""
    longest_first = [re.escape(n).replace("\\ ", r"\s") for n in sorted(names, key=lambda n: (-len(n), n))]
    code = [n for n in longest_first if re.search(r"\d", n)]
    other = [n for n in longest_first if not re.search(r"\d", n)]
    either = [
        f"{before}(?:{'|'.join(some)}){after}"
        for some, before, after in (
            (code, text.CODE_BEFORE, text.CODE_AFTER),
            (other, text.EDGE_BEFORE, text.EDGE_AFTER),
        )
        if some
    ]
    return re.compile(f"{PLACEHOLDER.pattern}|(?P<name>{'|'.join(either)})", re.I)


def test_the_tree_finds_exactly_what_trying_every_name_finds():
    chance = random.Random(7)
    pieces = "arm Arm ARM plate 27ABC 300 001 _ - ( ) . * [ ] ½".split()
    pieces += "é É ß ss K \u212a k ſ s İ i ı Ø ø Σ ς σ µ μ ÿ Ÿ".split()  # letters with odd capitals
    for _ in range(400):
        names = {"".join(chance.choices([*pieces, " "], k=chance.randint(1, 6))).strip() for _ in range(15)}
        names = {form for name in names if name for form in text._unicode_forms(name)}
        for _ in range(5):
            words = chance.choices([*pieces, *sorted(names), " ", "\n", "\xa0", "\t", " "], k=40)
            line = "".join(chance.choice([word, word.swapcase()]) for word in words)
            expected = [(m.span(), m["name"]) for m in one_by_one(names).finditer(line)]
            assert [(m.span(), m["name"]) for m in text._any_of(names).finditer(line)] == expected


def test_only_a_space_is_a_usual_space():
    assert [c for c in map(chr, range(128)) if text._is_unusual(c)] == [
        c for c in map(chr, range(128)) if c.isspace() and c != " "
    ]


def test_the_quick_first_look_for_numbers_misses_none():
    first_look = r"(?=[P\d.])"
    assert text.NUMBER.pattern.startswith(first_look)
    without = re.compile(text.NUMBER.pattern.removeprefix(first_look))
    chance = random.Random(11)
    pieces = "PLANK_N_ABCDEFGH23 PLANK_S_ _Z2 1,234.5 1,23 .5 0.707107 60T 60 mm 3:1 1e-3 5.9028f".split()
    pieces += [
        "\u0663",
        "\u0663.\u0664",
        "\u00b2",
        "\u00bd",
        "x",
        "P",
        "\u00d8",
        "-",
        ".",
        ",",
        " ",
        "7",
        "00",
    ]
    for _ in range(5000):
        line = "".join(chance.choices(pieces, k=12))
        found = [
            [(m.span(), m.groups()) for m in pattern.finditer(line)] for pattern in (text.NUMBER, without)
        ]
        assert found[0] == found[1], line


def test_a_true_does_not_take_the_place_of_a_one():
    for values in ([True, 1.0], [1.0, True], [None, "2", False, 1]):
        found, one = Secrets(), Secrets()
        found.add_numbers(values)
        one.add_number(1.0)
        assert found == one and one.numbers


def test_redacting_does_not_change_the_request_itself(table):
    block = {"type": "text", "text": "27ABC-300-001 Arm Plate", "cache_control": {"type": "ephemeral"}}
    use = {"type": "tool_use", "id": "t", "name": "Edit", "input": {"old": ["27ABC-300-001 Arm Plate"]}}
    body = {"system": [dict(block)], "messages": [{"role": "user", "content": [block, use]}]}
    before = json.dumps(body)
    assert "Arm Plate" not in json.dumps(redact_request(body, table))
    assert json.dumps(body) == before

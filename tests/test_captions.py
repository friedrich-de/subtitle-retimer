"""Broadcast captions as ASS: every row, and every reading above a word, has a place."""

import pytest

from retimer import Options, Plan, apply_plan, build_views, dumps, loads, validate_plan
from retimer.captions import PlacedCaptions
from retimer.plan import JoinLines, PlainStyles, RemoveLines, StripText

HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 960
PlayResY: 540

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Yu Gothic,46,&H00FFFFFF,&H000000FF,&H00000000,&H7F000000,1,0,0,0,100,100,4,0,1,2,2,1,0,0,0,1
Style: Rubi,Yu Gothic,23,&H00FFFFFF,&H000000FF,&H00000000,&H7F000000,1,1,0,0,100,100,4,0,1,2,2,1,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""  # noqa: E501


def script(*captions, style="Default"):
    """A script with one caption every five seconds, each a list of texts or (style, text)."""
    events = []
    for number, rows in enumerate(captions):
        for row in rows:
            named, text = row if isinstance(row, tuple) else (style, row)
            events.append(
                f"Dialogue: 0,0:00:{number * 5:02d}.00,0:00:{number * 5 + 4:02d}.00,"
                f"{named},,0,0,0,,{text}"
            )
    return loads(HEADER + "\n".join(events) + "\n")


def written(subtitle, **options):
    plan = Plan(content_ops=build_views(subtitle, Options(**options)).content_ops)
    return apply_plan(subtitle, plan)


def texts(subtitle, **options):
    return [line.text for line in written(subtitle, **options).subtitle.lines]


CAPTION = [
    r"{\pos(212,383)\fscx50\fscy50}みやこ",
    r"{\pos(192,497)}明日には着きます{\fscx50}。",
    r"{\pos(192,437)}都まで歩いて行けば",
]


@pytest.mark.parametrize("options", [{"strip_formatting": True}, {"output_format": "srt"}])
def test_a_caption_becomes_one_line_in_reading_order_without_its_readings(options):
    subtitle = script(CAPTION, [r"{\pos(272,497)}ありがとう"])
    delivered = written(subtitle, **options)
    cues = dumps(delivered.subtitle, "srt").split("\n\n")
    assert cues[0].endswith("都まで歩いて行けば\n明日には着きます。")
    assert cues[1].endswith("ありがとう")
    assert delivered.subtitle.ids == [2, 3]
    assert delivered.subtitle.joined == {1: 2}
    assert delivered.summary.joined == 1
    assert delivered.summary.removed == {"reading": 1}


def test_the_plan_says_what_was_done():
    ops = build_views(script(CAPTION), Options(strip_formatting=True)).content_ops
    assert ops == [
        RemoveLines(reason="reading", ids=[0]),
        StripText(what="formatting", ids=[1, 2]),
        JoinLines(groups=[[2, 1]]),
        PlainStyles(),
    ]
    plan = Plan(content_ops=ops)
    assert Plan.model_validate_json(plan.to_json()) == plan


def test_captions_that_keep_their_places_are_left_alone():
    subtitle = script(CAPTION)
    assert build_views(subtitle, Options()).content_ops == []
    assert build_views(subtitle, Options(output_format="ass")).content_ops == []


def test_a_reading_in_a_style_of_its_own_is_seen():
    subtitle = script([("Rubi", r"{\pos(212,383)}みやこ\N"), r"{\pos(192,437)}都まで\N"])
    assert texts(subtitle, strip_formatting=True) == [r"都まで\N"]


def test_small_or_short_kana_that_is_no_reading_stays():
    # Nothing larger is below the first, and the second is as large as its neighbour.
    subtitle = script(
        [r"{\pos(212,383)\fscx50\fscy50}ひそひそ"],
        [r"{\pos(212,383)}はい", r"{\pos(192,437)}都まで"],
    )
    assert PlacedCaptions(subtitle).readings() == []
    assert texts(subtitle, strip_formatting=True) == ["ひそひそ", r"はい\N都まで"]


def test_pieces_of_one_row_are_put_side_by_side():
    # Letters are 40 wide here, less than the font size says. The pieces tell.
    pieces = [
        r"{\pos(232,497)\fscx50}（",
        r"{\pos(252,497)}店長",
        r"{\pos(332,497)\fscx50}）",
        r"{\pos(372,497)}どうぞ",
        r"{\pos(492,497)\fscx50}　",
        r"{\pos(512,497)}見てって",
        r"{\pos(672,497)\fscx50}。",
    ]
    subtitle = script(*[pieces] * 4)
    assert texts(subtitle, strip_formatting=True) == ["（店長）　どうぞ　見てって。"] * 4
    # With the name gone, the rest of the row is what stays.
    assert (
        texts(subtitle, strip_formatting=True, remove_hearing_impaired=True)
        == ["どうぞ　見てって。"] * 4
    )


def test_the_look_of_a_row_ends_with_it():
    rows = [r"{\pos(192,437)\i1}遠くから", r"{\pos(192,497)}聞こえる"]
    delivered = written(script(rows), output_format="srt").subtitle
    assert "<i>遠くから</i>\n聞こえる" in dumps(delivered, "srt")


def test_a_script_that_leaves_dialogue_to_its_styles_is_not_joined():
    dialogue = [["Where to?"], ["The station."], ["Then hurry."]]
    signs = [r"{\pos(100,100)}STATION", r"{\pos(100,200)}EXIT"]
    subtitle = script(*dialogue, signs)
    delivered = written(subtitle, strip_formatting=True)
    assert [line.text for line in delivered.subtitle.lines][-2:] == ["STATION", "EXIT"]
    assert delivered.summary.joined == 0


def test_an_ass_file_without_formatting_has_plain_styles():
    subtitle = script(CAPTION)
    plain = written(subtitle, strip_formatting=True).subtitle.ssa
    assert set(plain.styles) == {"Default", "Rubi"}
    for style in plain.styles.values():
        assert style.alignment == 2
        assert not (style.bold or style.italic)
        assert 0 < style.marginv < 540 / 10
        assert 540 / 20 < style.fontsize < 540 / 12
    # The file that came in is untouched.
    assert subtitle.ssa.styles["Default"].fontname == "Yu Gothic"


def test_an_italic_style_does_not_come_back_as_tags_in_srt():
    subtitle = script(["はるか昔"], style="Rubi")
    assert "<i>" in dumps(written(subtitle).subtitle, "srt")
    assert "<i>" not in dumps(written(subtitle, strip_formatting=True).subtitle, "srt")


def test_lines_that_are_not_one_caption_cannot_be_joined():
    subtitle = script(CAPTION, [r"{\pos(272,497)}ありがとう"])
    codes = [
        [issue.code for issue in validate_plan(subtitle, Plan(content_ops=[JoinLines(groups=[g])]))]
        for g in ([2, 1], [2, 3], [2, 99])
    ]
    assert codes == [[], ["not_one_caption"], ["unknown_ids"]]


def test_a_shift_moves_a_joined_caption_as_a_whole():
    subtitle = script(CAPTION)
    plan = Plan.model_validate(
        {
            "content_ops": build_views(subtitle, Options(strip_formatting=True)).content_ops,
            "timing_ops": [{"op": "shift", "ms": 1500}],
        }
    )
    line = apply_plan(subtitle, plan).subtitle.lines[0]
    assert (line.start_ms, line.end_ms) == (1500, 5500)


def test_narration_in_rows_of_their_own():
    subtitle = script(
        [r"{\pos(200,437)}［この時代は　男も女も", r"{\pos(200,497)}ほとんどだった］"],
        [r"{\pos(200,437)}［江戸時代に一般化した➡"],
        [r"{\pos(200,437)}正座は貞宗が　まとめ上げた", r"{\pos(200,497)}礼儀作法に基づいている］"],
        [
            r"{\pos(200,437)}（",
            r"{\pos(240,437)}時行",
            r"{\pos(300,437)}）",
            r"{\pos(200,497)}はい",
        ],
    )
    options = {"remove_hearing_impaired": True, "remove_symbols": True}
    assert texts(subtitle, strip_formatting=True, **options) == [
        "この時代は　男も女も\\Nほとんどだった",
        "江戸時代に一般化した",
        "正座は貞宗が　まとめ上げた\\N礼儀作法に基づいている",
        "はい",
    ]

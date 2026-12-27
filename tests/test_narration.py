"""Square brackets around a narrator's words, in stations that do not put sounds in them."""

import pytest

from retimer import Options, Plan, apply_plan, build_views, loads
from retimer.classify import classify_lines

BOTH = {"remove_hearing_impaired": True, "remove_symbols": True}


def srt(*texts):
    cues = [
        f"{number + 1}\n00:{number:02d}:01,000 --> 00:{number:02d}:04,000\n{text}\n"
        for number, text in enumerate(texts)
    ]
    return loads("\n".join(cues))


def kept(subtitle, **options):
    plan = Plan(content_ops=build_views(subtitle, Options(**options)).content_ops)
    return [line.text for line in apply_plan(subtitle, plan).subtitle.lines]


NARRATED = [
    "［田楽］",
    "（時行）楽しそう。",
    "［それに対し　後醍醐天皇は➡",
    "各地に残った親北条勢力\n一斉攻撃の綸旨を発した］",
    "［古くから　各地で戦う女性の姿が\n記録されている］",
    "［すなわち…］\n帰ってきやがった！",
]


def test_narration_stays_and_loses_its_brackets_with_the_symbols():
    assert kept(srt(*NARRATED), **BOTH) == [
        "田楽",
        "楽しそう。",
        "それに対し　後醍醐天皇は",
        "各地に残った親北条勢力\\N一斉攻撃の綸旨を発した",
        "古くから　各地で戦う女性の姿が\\N記録されている",
        "すなわち…\\N帰ってきやがった！",
    ]


def test_narration_is_left_as_written_without_the_symbols_option():
    texts = kept(srt(*NARRATED), remove_hearing_impaired=True)
    assert texts[0] == "［田楽］"
    assert texts[1] == "楽しそう。"
    assert texts[4] == "［古くから　各地で戦う女性の姿が\\N記録されている］"


def test_narration_is_dialogue():
    labels = [label.label for label in classify_lines(srt(*NARRATED))]
    assert labels == ["dialogue"] * len(NARRATED)


def test_what_a_voice_comes_from_goes_also_beside_narration():
    texts = kept(srt(*NARRATED, "［ﾏｲｸ］さあ始まりました", "[TV]次のニュースです"), **BOTH)
    assert texts[-2:] == ["さあ始まりました", "次のニュースです"]


@pytest.mark.parametrize(
    "texts",
    [
        # No stretch runs over captions, so the brackets hold sounds.
        ["［ドアが開く音］", "［サイレンの\n鳴る音］", "ただいま。"],
        # Both halves are there, but too far apart to belong together.
        ["［ドアが開く音", *["そうだね。"] * 8, "鐘の音］", "ただいま。"],
        # One slip among many sounds.
        ["［ドアが開く音", "ただいま］", *["［ドアが開く音］"] * 40],
        # Other languages put sounds in them.
        ["[door slams", "and opens] Who is it?", "[music]", "Me."],
    ],
)
def test_sounds_still_go(texts):
    left = "".join(kept(srt(*texts), **BOTH))
    assert "［ドアが開く音］" not in left
    assert "サイレン" not in left
    assert "music" not in left


def test_only_a_pair_over_captions_makes_the_file_a_narrated_one():
    assert kept(srt("［ドアが開く音］", "［音楽］", "ただいま。"), **BOTH) == ["ただいま。"]

from pathlib import Path

from video_learning import transcribe as t

ROLLING_VTT = """WEBVTT
Kind: captions
Language: en

00:00:00.160 --> 00:00:02.869 align:start position:0%

hello<00:00:00.480><c> friends</c><c> and</c>

00:00:02.869 --> 00:00:02.879 align:start position:0%
hello friends and
 

00:00:02.879 --> 00:00:05.150 align:start position:0%
hello friends and
greetings<00:00:03.120><c> for</c><c> the</c><c> day</c>

00:00:05.150 --> 00:00:05.160 align:start position:0%
greetings for the day
 

00:00:05.160 --> 00:00:07.000 align:start position:0%
greetings for the day
welcome back
"""


def test_rolling_auto_captions_are_deduplicated(tmp_path: Path):
    f = tmp_path / "x.en-orig.vtt"
    f.write_text(ROLLING_VTT, encoding="utf-8")
    text = " ".join(c for _, c in t.parse_subtitles(f))
    assert text == "hello friends and greetings for the day welcome back"


def test_lesson_stem_strips_language():
    assert t.lesson_stem(Path("01 - Intro v1.2.en-orig.vtt")) == "01 - Intro v1.2"
    assert t.lesson_stem(Path("Lesson 1.en_US.srt")) == "Lesson 1"
    assert t.lesson_stem(Path("Lesson 1.srt")) == "Lesson 1"


def test_find_lessons_includes_loose_subtitles_once(tmp_path: Path):
    (tmp_path / "02 - B.mp4").write_bytes(b"")
    (tmp_path / "02 - B.en.srt").write_text("", encoding="utf-8")   # belongs to the video
    (tmp_path / "01 - A.en.vtt").write_text("", encoding="utf-8")   # no video: a lesson on its own
    (tmp_path / "01 - A.de.vtt").write_text("", encoding="utf-8")   # other language of the same lesson
    (tmp_path / "10 - C.m4a").write_bytes(b"")
    names = [p.name for p in t.find_lessons(tmp_path, tmp_path / "transcripts")]
    assert names == ["01 - A.en.vtt", "02 - B.mp4", "10 - C.m4a"]


def test_pick_captions_prefers_uploaded_then_original_language_auto():
    assert t.pick_captions({"subtitles": {"en-GB": [1]}, "automatic_captions": {"en": [1]}}, "en") == ("en-GB", False)
    assert t.pick_captions({"subtitles": {"live_chat": [1]}, "automatic_captions": {"en": [1], "en-orig": [1]}}, "en") == ("en-orig", True)
    assert t.pick_captions({"automatic_captions": {"fr": [1]}}, "en") == (None, False)


def test_is_url():
    assert t.is_url("https://youtu.be/abc")
    assert not t.is_url(r"C:\Videos\Course")

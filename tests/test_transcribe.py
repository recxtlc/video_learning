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


def test_txt_transcript_with_timestamps(tmp_path: Path):
    f = tmp_path / "03 - Pasted.txt"
    f.write_text("0:00\nWelcome to the lesson.\n0:45\nTesting finds defects.\n1:30 A failure is visible.\n", encoding="utf-8")
    paras = t.parse_text_transcript(f)
    assert paras[0][0] == 0 and "A failure is visible." in paras[-1][1]
    body, source = t.lesson_body(f)
    assert body.startswith("**[00:00]** Welcome") and source.startswith("text")


def test_txt_transcript_without_timestamps(tmp_path: Path):
    f = tmp_path / "x.txt"
    f.write_text(" ".join(f"Sentence {i}." for i in range(13)), encoding="utf-8")
    body, _ = t.lesson_body(f)
    assert body.count("\n\n") == 2 and "**[" not in body


def test_txt_files_are_lessons(tmp_path: Path):
    (tmp_path / "Module 1").mkdir()
    (tmp_path / "Module 1" / "01 - Intro.txt").write_text("hi.", encoding="utf-8")
    (tmp_path / "Module 1" / "02 - Next.mp4").write_bytes(b"")
    names = [p.name for p in t.find_lessons(tmp_path, tmp_path / "transcripts")]
    assert names == ["01 - Intro.txt", "02 - Next.mp4"]


def test_main_on_txt_folder(tmp_path: Path):
    (tmp_path / "01 - A.txt").write_text("0:05 Hello there.", encoding="utf-8")
    t.main([str(tmp_path)])
    out = (tmp_path / "transcripts" / "01 - A.md").read_text(encoding="utf-8")
    assert "**[00:05]** Hello there." in out


def test_fetch_s3(tmp_path: Path, monkeypatch):
    import boto3
    from moto import mock_aws

    monkeypatch.setenv("AWS_DEFAULT_REGION", "eu-west-1")
    with mock_aws():
        s3 = boto3.client("s3")
        s3.create_bucket(Bucket="course-bucket", CreateBucketConfiguration={"LocationConstraint": "eu-west-1"})
        s3.put_object(Bucket="course-bucket", Key="courses/istqb/Module 1/01 - A.en.vtt", Body=b"WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nhello\n")
        s3.put_object(Bucket="course-bucket", Key="courses/istqb/notes.pdf", Body=b"x")  # ignored
        course = t.fetch_s3("s3://course-bucket/courses/istqb", tmp_path)
        assert course.name == "istqb"
        assert [p.name for p in course.rglob("*") if p.is_file()] == ["01 - A.en.vtt"]
        t.main([str(course)])
    assert "hello" in (course / "transcripts" / "Module 1" / "01 - A.md").read_text(encoding="utf-8")

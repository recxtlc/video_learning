#!/usr/bin/env python3
"""
video-transcript - turn a folder of videos into clean, readable transcripts.

For every video in the folder (searched recursively):
  1. If a subtitle file sits next to it (.srt or .vtt, e.g. "Lesson 1.en_US.srt"),
     it is converted into clean paragraphs. This is instant and needs no extra installs.
  2. Otherwise the audio is transcribed locally with faster-whisper (optional install:
     pip install faster-whisper).

You can also pass a YouTube video or playlist URL instead of a folder. The
captions are downloaded with yt-dlp (the uploader's own subtitles if there are any,
otherwise YouTube's automatic captions). Videos with no captions at all have their
audio downloaded and transcribed with Whisper. Nothing else is downloaded.

Output (default: <folder>/transcripts/):
  - one Markdown file per video, mirroring the folder structure
  - _ALL_TRANSCRIPTS.md with the whole course in order (handy to upload to Claude)

Usage:
  video-transcript "C:\\path\\to\\course"
  video-transcript "C:\\path\\to\\course" --out "C:\\notes" --whisper-model small
  video-transcript "C:\\path\\to\\course" --force-whisper   # ignore subtitle files
  video-transcript "https://www.youtube.com/playlist?list=..."   # -> .\\<playlist title>\\transcripts
  video-transcript "https://youtu.be/..." --dir "C:\\Videos" --lang en
"""
from __future__ import annotations

import argparse
import html
import re
import shutil
import sys
from pathlib import Path

VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v", ".m4a", ".mp3", ".opus", ".wav"}
SUB_EXTS = {".srt", ".vtt"}
PARAGRAPH_SECONDS = 60  # start a new timestamped paragraph roughly every minute

TIME_RE = re.compile(
    r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{3})\s*-->\s*(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{3})"
)
TAG_RE = re.compile(r"<[^>]+>|\{\\[^}]*\}")
# "Lesson 1.en", "Lesson 1.en-US", "Lesson 1.en-orig" -> "Lesson 1"
LANG_SUFFIX_RE = re.compile(r"\.[a-z]{2,3}(?:[-_][A-Za-z0-9]+)*$")


def natural_key(p: Path):
    """Sort '2 - Module' before '10 - Module'."""
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", str(p))]


def to_seconds(h, m, s, ms) -> float:
    return int(h or 0) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000


def fmt_ts(sec: float) -> str:
    sec = int(sec)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def parse_subtitles(path: Path) -> list[tuple[float, str]]:
    """Parse SRT or WebVTT into (start_seconds, text) cues."""
    raw = path.read_text(encoding="utf-8-sig", errors="replace")
    cues: list[tuple[float, str]] = []
    last_line = None
    for block in re.split(r"\r?\n\s*\r?\n", raw):
        lines = [l.strip() for l in block.strip().splitlines()]
        idx = next((i for i, l in enumerate(lines) if TIME_RE.search(l)), None)
        if idx is None:
            continue  # header, NOTE, STYLE blocks etc.
        start = to_seconds(*TIME_RE.search(lines[idx]).groups()[:4])
        # YouTube's automatic captions "roll": each cue repeats the previous line and
        # adds a new one. Keeping only lines that differ from the last kept line
        # removes the repeats (and plain consecutive duplicates in any subtitle file).
        new = []
        for line in lines[idx + 1:]:
            line = html.unescape(TAG_RE.sub("", line)).strip()
            if line and line != last_line:
                new.append(line)
                last_line = line
        if new:
            cues.append((start, " ".join(new)))
    return cues


def transcribe_with_whisper(video: Path, model_name: str) -> list[tuple[float, str]]:
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        sys.exit(
            f"\n'{video.name}' has no subtitle file, so it needs speech-to-text.\n"
            "Install it with:  pip install faster-whisper\n"
        )
    global _MODEL
    if "_MODEL" not in globals():
        print(f"  loading whisper model '{model_name}' (first run downloads it)...")
        _MODEL = WhisperModel(model_name, device="auto", compute_type="int8")
    segments, _ = _MODEL.transcribe(str(video), vad_filter=True)
    return [(seg.start, seg.text.strip()) for seg in segments if seg.text.strip()]


def cues_to_paragraphs(cues: list[tuple[float, str]]) -> list[tuple[float, str]]:
    """Merge short cues into paragraphs that break at a sentence end ~every minute."""
    paras: list[tuple[float, str]] = []
    cur_start, cur_text = None, []
    for start, text in cues:
        if cur_start is None:
            cur_start = start
        cur_text.append(text)
        ends_sentence = text.rstrip().endswith((".", "?", "!"))
        if ends_sentence and start - cur_start >= PARAGRAPH_SECONDS:
            paras.append((cur_start, " ".join(cur_text)))
            cur_start, cur_text = None, []
    if cur_text:
        paras.append((cur_start, " ".join(cur_text)))
    return [(s, re.sub(r"\s+", " ", t)) for s, t in paras]


def find_subtitle(video: Path) -> Path | None:
    """Match 'Lesson 1.mp4' with 'Lesson 1.srt', 'Lesson 1.en_US.srt', 'Lesson 1.en.vtt'..."""
    candidates = [
        p for p in video.parent.iterdir()
        if p.suffix.lower() in SUB_EXTS and (p.stem == video.stem or p.name.startswith(video.stem + "."))
    ]
    # Prefer English if several languages exist
    candidates.sort(key=lambda p: (".en" not in p.name.lower(), p.name))
    return candidates[0] if candidates else None


def lesson_stem(sub: Path) -> str:
    return LANG_SUFFIX_RE.sub("", sub.stem)


def find_lessons(root: Path, out: Path) -> list[Path]:
    """Every video/audio file, plus subtitle files that have no video next to them
    (e.g. captions downloaded from YouTube), in course order."""
    files = [p for p in root.rglob("*") if p.is_file() and out not in p.parents]
    media = [p for p in files if p.suffix.lower() in VIDEO_EXTS]
    have = {(p.parent, p.stem) for p in media}
    loose_subs: dict[tuple[Path, str], Path] = {}
    for p in sorted(files, key=lambda p: (".en" not in p.name.lower(), p.name)):
        if p.suffix.lower() in SUB_EXTS:
            key = (p.parent, lesson_stem(p))
            if key not in have and key not in loose_subs:
                loose_subs[key] = p
    return sorted(media + list(loose_subs.values()), key=lambda p: natural_key(p.relative_to(root)))


# ---------------------------------------------------------------- YouTube

def is_url(s: str) -> bool:
    return bool(re.match(r"https?://", s, re.I))


def safe_name(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " - ", name)
    return re.sub(r"\s+", " ", name).strip(" .")[:150] or "video"


def pick_captions(info: dict, lang: str) -> tuple[str | None, bool]:
    """Return (language code, is_automatic) of the best caption track, or (None, False)."""
    def match(tracks: dict, prefer: list[str]) -> str | None:
        keys = [k for k in tracks if k != "live_chat"]
        for want in prefer:
            if want in keys:
                return want
        return next((k for k in keys if k.split("-")[0] == lang), None)

    manual = match(info.get("subtitles") or {}, [lang])
    if manual:
        return manual, False
    # "<lang>-orig" is YouTube's speech recognition in the spoken language; plain
    # "<lang>" can be a machine translation when the video is in another language.
    auto = match(info.get("automatic_captions") or {}, [f"{lang}-orig", lang])
    return (auto, True) if auto else (None, False)


def ydl_base_opts() -> dict:
    opts = {"quiet": True, "no_warnings": True, "noprogress": True}
    runtimes = {"deno": {}}
    if shutil.which("node"):  # newer yt-dlp needs a JS runtime for YouTube
        runtimes["node"] = {}
    opts["js_runtimes"] = runtimes
    return opts


def fetch_url(url: str, parent: Path, lang: str, force_whisper: bool = False, items: str | None = None) -> Path:
    """Download captions (or, if a video has none, its audio) into a course folder.
    Returns that folder. Videos already downloaded are skipped, so re-running resumes."""
    try:
        import yt_dlp
    except ImportError:
        sys.exit("YouTube input needs yt-dlp. Install it with:  pip install yt-dlp")

    print("Looking up the video/playlist...")
    look = {**ydl_base_opts(), "skip_download": True, "ignoreerrors": True}
    if items:
        look["playlist_items"] = items
    with yt_dlp.YoutubeDL(look) as ydl:
        info = ydl.extract_info(url, download=False)
    if not info:
        sys.exit(f"Could not read {url}")
    playlist = info.get("_type") == "playlist"
    entries = [e for e in (info.get("entries") or []) if e] if playlist else [info]
    course = parent / safe_name(info.get("title") or info.get("id") or "youtube")
    course.mkdir(parents=True, exist_ok=True)
    print(f"{len(entries)} video(s) -> {course}")

    width = max(2, len(str(len(entries))))
    for n, e in enumerate(entries, 1):
        idx = e.get("playlist_index") or n
        name = safe_name(f"{idx:0{width}d} - {e.get('title') or e.get('id')}" if playlist else (e.get("title") or e["id"]))
        if any(p.is_file() and (p.stem == name or p.name.startswith(name + ".")) for p in course.iterdir()):
            print(f"  [{n}/{len(entries)}] {name}  (already downloaded)")
            continue
        code, auto = (None, False) if force_whisper else pick_captions(e, lang)
        opts = {**ydl_base_opts(), "outtmpl": str(course / f"{name}.%(ext)s")}
        if code:
            opts.update(skip_download=True, writesubtitles=not auto, writeautomaticsub=auto,
                        subtitleslangs=[code], subtitlesformat="vtt/srt/best")
            what = f"{'automatic' if auto else 'uploaded'} captions ({code})"
        else:
            opts.update(format="bestaudio[ext=m4a]/bestaudio/best")
            what = "no captions, downloading audio for Whisper"
        print(f"  [{n}/{len(entries)}] {name}  <- {what}")
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([e.get("webpage_url") or e.get("original_url") or e["id"]])
    return course


# ---------------------------------------------------------------- main

def main(argv: list[str] | None = None) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    ap = argparse.ArgumentParser(prog="video-transcript", description="Turn a folder of videos, or a YouTube video/playlist, into transcripts.")
    ap.add_argument("folder", help="folder containing the videos (searched recursively), or a YouTube video/playlist URL")
    ap.add_argument("--out", type=Path, help="output folder (default: <folder>/transcripts)")
    ap.add_argument("--dir", type=Path, default=Path.cwd(), help="for a URL: where to create the course folder (default: current folder)")
    ap.add_argument("--lang", default="en", help="for a URL: caption language (default: en)")
    ap.add_argument("--items", help="for a playlist: which videos, e.g. 1-5 or 1,3,7 (default: all)")
    ap.add_argument("--force-whisper", action="store_true", help="ignore subtitle files, always transcribe audio")
    ap.add_argument("--whisper-model", default="small", help="tiny / base / small / medium / large-v3 (default: small)")
    args = ap.parse_args(argv)

    if is_url(args.folder):
        root = fetch_url(args.folder, args.dir.resolve(), args.lang, args.force_whisper, args.items).resolve()
    else:
        root = Path(args.folder).resolve()
    if not root.exists():
        sys.exit(f"Not found: {root}")
    out: Path = (args.out or root / "transcripts").resolve()
    videos = find_lessons(root, out)
    if not videos:
        sys.exit(f"No videos or subtitle files found in {root}")

    combined = [f"# {root.name} - full transcript\n"]
    current_section = None
    for i, video in enumerate(videos, 1):
        rel = video.relative_to(root)
        is_sub = video.suffix.lower() in SUB_EXTS
        if is_sub:
            rel = rel.with_name(lesson_stem(video) + video.suffix)
        sub = video if is_sub else (None if args.force_whisper else find_subtitle(video))
        source = f"subtitles ({sub.name})" if sub else f"whisper ({args.whisper_model})"
        print(f"[{i}/{len(videos)}] {rel.with_suffix('')}  <- {source}")

        cues = parse_subtitles(sub) if sub else transcribe_with_whisper(video, args.whisper_model)
        paras = cues_to_paragraphs(cues)
        body = "\n\n".join(f"**[{fmt_ts(s)}]** {t}" for s, t in paras)

        dest = out / rel.with_suffix(".md")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(f"# {rel.stem}\n\n_Source: {video.relative_to(root)}_\n\n{body}\n", encoding="utf-8")

        section = str(rel.parent) if str(rel.parent) != "." else None
        if section and section != current_section:
            combined.append(f"\n## {section}\n")
            current_section = section
        combined.append(f"\n### {rel.stem}\n\n{body}\n")

    (out / "_ALL_TRANSCRIPTS.md").write_text("\n".join(combined), encoding="utf-8")
    print(f"\nDone: {len(videos)} transcripts in {out}")
    print(f"Combined file: {out / '_ALL_TRANSCRIPTS.md'}")
    print(f'Next:          video-study "{out}"')


if __name__ == "__main__":
    main()

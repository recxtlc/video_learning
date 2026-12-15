# video-learning

Turn a folder of course videos into transcripts, then turn the transcripts into notes, flashcards and quizzes with Claude, then practise in the terminal.

```
videos ──video-transcript──▶ transcripts/ ──video-study──▶ study/ ──video-quiz──▶ practice
```

## Install (Windows)

Double-click `install.bat`, or run it from a terminal in this folder:

```
install.bat            :: normal install
install.bat whisper    :: also install faster-whisper (for videos with no subtitle file)
```

It runs `pip install -e .`, which uses `setup.py` to create `video-transcript.exe`, `video-study.exe`, `video-quiz.exe`, `video-feynman.exe` and `video-chapters.exe`. It also makes sure Python's Scripts folder is on your user PATH, so the commands work in CMD, PowerShell and Windows Terminal. Open a **new** terminal afterwards.

The install is editable (`-e`), so changes you make to the code here take effect immediately with no reinstall. If you move this folder, run `install.bat` again.

Then set your Anthropic API key once (create one at https://console.anthropic.com/):

```
setx ANTHROPIC_API_KEY "sk-ant-..."
```

## Use

```
video-transcript "C:\Videos\Some Course"
video-study      "C:\Videos\Some Course\transcripts"
video-quiz       "C:\Videos\Some Course\study"
```

Or start from YouTube instead of a folder:

```
video-transcript "https://www.youtube.com/playlist?list=..."
```

### video-transcript
For each video, it uses the subtitle file next to it (`.srt` / `.vtt`) if there is one. Otherwise it transcribes the audio locally with Whisper. The output is one Markdown file per lesson, plus `_ALL_TRANSCRIPTS.md`. A folder of subtitle files with no videos works too, and so do `.txt` transcripts (for example copied from the Udemy or Pluralsight transcript panel; timestamps like `1:05` on their own line or at the start of a line are kept).

**S3:** `video-transcript s3://my-bucket/courses/istqb` downloads the videos, subtitles and `.txt` files under that prefix into `.\istqb\` (or `--dir`), keeping sub-folders, then works as above. It needs `pip install boto3` and your AWS credentials.

**YouTube:** pass a video or playlist URL instead of a folder. It makes a folder named after the playlist (in the current folder, or `--dir`), downloads only the captions (the uploader's own if there are any, otherwise YouTube's automatic ones; the rolling repeats in automatic captions are removed), and then works as above. A video with no captions at all has just its audio downloaded for Whisper. Re-running the same URL skips videos already downloaded, so you can add new playlist videos later.

| Option | |
|---|---|
| `--out DIR` | output folder (default `<videos>\transcripts`) |
| `--force-whisper` | ignore subtitle files |
| `--whisper-model small` | `tiny` / `base` / `small` / `medium` / `large-v3` |
| `--dir DIR` | URL only: where to create the course folder (default: current folder) |
| `--items 1-5` | URL only: which playlist videos, e.g. `1-5` or `1,3,7` |
| `--lang en` | URL only: caption language (default `en`) |

### video-study
This sends one request to Claude per module and writes a folder per module containing:
`notes.md` · `flashcards.csv` (Anki-importable) · `quiz.md` · `study_pack.json`.
It also writes `STUDY_GUIDE.md` and `all_flashcards.csv` covering the whole course.
Units that are already done are skipped, so re-running only does what's missing.

| Option | |
|---|---|
| `--per lesson` | one pack per lesson instead of per module |
| `--only "Module 3"` | just matching units |
| `--cards 20 --questions 10` | amount per unit |
| `--model NAME` | default `claude-sonnet-5-5` (or set `VIDEO_STUDY_MODEL`) |
| `--exam istqb` | also write exam-style questions (see below) |
| `--force` | regenerate existing packs (with `--exam`: regenerate the exam questions) |
| `--dry-run` | show units and rough token counts, no API calls |

### Exam-style questions (e.g. ISTQB)
```
video-study "C:\Videos\ISTQB\transcripts" --exam istqb --questions 15
video-quiz  "C:\Videos\ISTQB\study" --exam istqb
```
`--exam istqb` makes one extra request per unit and writes `exam_istqb.md` next to the notes (the questions are also stored in `study_pack.json`, so they survive `--force` on the pack). Questions follow the CTFL v4.0 format: each is tagged K1 (remember), K2 (understand) or K3 (apply a technique to a scenario), uses ISTQB glossary terms, and has four options with one correct answer and classic-confusion distractors.

`video-quiz --exam istqb` runs a mock exam of 40 questions (or `-n`), shows each question's K-level, and at the end gives your score per K-level, PASS or not against the 65% pass mark, and your time against the real 60-minute budget. Answers feed the same spaced-repetition schedule, so `--exam istqb --review` works too.

Any other exam name works as well (`--exam "AWS SAA-C03"`): it gets a generic exam-style prompt with Remember / Understand / Apply levels and no pass mark.

### video-quiz
| | |
|---|---|
| `video-quiz study` | 10 random multiple-choice questions |
| `video-quiz study -n 0 --only "Module 2"` | all questions from Module 2 |
| `video-quiz study --cards` | flashcards: reveal, then mark known / not known |
| `video-quiz study --retry` | only items you got wrong before (kept in `missed.json`) |
| `video-quiz study --cards --review` | spaced repetition: only what's due today, plus up to 10 new cards (`--new N`) |
| `video-quiz study --review` | the same for quiz questions |
| `video-quiz study --stats` | how many items are new, due today, due tomorrow and known well |

**Spaced repetition.** Every answer, in any mode, updates a schedule in `progress.json` using SM-2 (the algorithm Anki grew from). After each flashcard you grade yourself: `1` forgot, `2` hard, `3` good, `4` easy. Quiz questions count as `3` good when right and `1` forgot when wrong. Anything you forget comes back the next day; things you know move out to 6 days, then a few weeks, then months. Run `video-quiz study --cards --review` once a day and it only asks what is due.

### video-feynman
Learn by explaining. It picks one of the course's key concepts (ones due for review first), you explain it in plain words, and Claude checks your explanation against that lesson's transcript. You get a score out of 10, what you got right, what's wrong (with the timestamp to rewatch), what's missing, jargon you used without explaining, a plainer explanation, and a follow-up question. Then you can try again.

| | |
|---|---|
| `video-feynman study` | one concept (due ones first, then new ones) |
| `video-feynman study --concept "regression"` | a specific concept |
| `video-feynman study --only "Module 2" -n 3` | three concepts from Module 2 |
| `video-feynman study --list` | every concept with your last score and next review date |

Scores feed the spaced-repetition schedule (a low score brings the concept back tomorrow), and every attempt is kept in `feynman_log.json`. Transcripts are read from `study\..\transcripts`; use `--transcripts DIR` if yours are elsewhere.

### video-chapters
Chapter markers for every lesson, and a skip list of sections that only repeat earlier lessons, for when you rewatch a course.

```
video-chapters "C:\Videos\Some Course\transcripts"
```

It goes through the lessons in order, one request each, and shows Claude an outline of the lessons before, so it can flag a section as "repeats 1.2, Why testing is necessary" and say whether skipping it loses anything. It writes to `chapters\` next to `transcripts\`:

- `<lesson>.md`: a chapter list ready to paste into a YouTube description, and a table of what each chapter covers and what you can skip
- `CHAPTERS.md`: all lessons' chapters in one file
- `SKIP_LIST.md`: every skippable section with its time range, what it repeats, and the total minutes saved

Lessons already done are skipped on re-runs (`--force` to redo, `--only "Module 2"`, `--dry-run`, `--model`).

### video-strategy

Turn a trading educator's videos into a strict, numbered rules spec: market context, timeframes,
entry, confirmation, stop loss, targets, invalidation, risk and trade management, one section per
setup (e.g. CRT, break and retest). Every rule links to the lesson and timestamp it came from.

```
video-strategy "C:\Courses\CRT\transcripts"
video-strategy "C:\Courses\CRT\transcripts" --only "Module 2" --force
```

What you get in `strategy\`:

- `STRATEGY_RULES.md`: numbered rules (`CRT-E1`, `CRT-S2`...) with testable conditions where the
  video gives enough detail (`close[1] < range_low AND close[0] > range_low`).
  Rules marked ⚠ use vague words ("strong candle", "near the level") that need a number before
  they can be coded. A "Contradictions between lessons" list shows where lessons disagree, and
  "Open questions" lists what you'd still have to decide to build an EA or a backtest.
- `strategy.json`: the same as data, for code.
- `rules_by_lesson.json`: what each lesson said. A re-run only reads new lessons.

It writes down what the videos teach. It doesn't judge whether the strategy is profitable, so
backtest it before trading it.

## Web app

Everything above also works in the browser: create a course, drop in its folder, then read the
notes, review due flashcards, take quizzes and ISTQB mock exams, try Feynman mode and browse
chapters and the skip list.

### On your PC

```
video-web
```

Open http://127.0.0.1:8765. Courses are kept in `.\video-learning-data` (`--data` to change).
Videos without subtitles are transcribed with Whisper (`pip install -e .[whisper]`); Claude needs
`ant auth login` or `ANTHROPIC_API_KEY`, as for `video-study`.

### On AWS (Terraform)

```
upload (browser) -> S3 -> API (Lambda function URL) -> SQS FIFO -> worker Lambda
                                                                   |- Amazon Transcribe (videos without subtitles; EventBridge reports back)
                                                                   |- Claude in Amazon Bedrock (packs, exam questions, chapters, Feynman)
web UI: S3 + CloudFront          course list: DynamoDB            files: S3 courses/<id>/...
```

Nothing runs, and almost nothing costs, while you're not using it. You pay for Claude tokens
on Bedrock, Amazon Transcribe minutes (only for videos without subtitles) and a little S3,
Lambda, CloudFront and DynamoDB.

Before the first deploy:

1. Install the AWS CLI and sign in (`aws configure sso` or `aws configure`), and Terraform.
2. In the Bedrock console for your region, open the model catalog and make sure the account can
   use the Claude model (`anthropic.claude-sonnet-5-5` by default; Anthropic models ask for a
   short use-case form the first time).

Deploy:

```
pip install -e .[aws]
python infra/build.py
cd infra
terraform init
terraform apply                     # -var region=us-east-1 -var model=anthropic.claude-opus-5-5 ...
terraform output site_url
terraform output -raw access_token
```

Open the site URL and paste the access token when asked. After code changes run
`python infra/build.py` and `terraform apply` again.

Notes:

- Uploads go straight from the browser to S3 (one file up to 5 GB).
- On AWS, videos without subtitles must be .mp4, .webm, .m4a, .mp3, .wav, .flac or .ogg (what
  Amazon Transcribe reads). Upload `.srt`/`.vtt` next to a video with the same name to skip
  speech-to-text.
- A long step stops before Lambda's 15-minute limit and queues itself to continue. A step that
  fails 3 times lands in the dead-letter queue (`terraform output dead_letter_queue`); pressing
  Process again resumes from where it stopped.
- `terraform destroy` removes everything except the data bucket while it still has courses in it.

## Importing flashcards into Anki
File → Import → `all_flashcards.csv`. The fields are Front, Back and Tags (the module name), separated by commas.

## Troubleshooting
- **`'video-study' is not recognized`**: open a new terminal. If that doesn't fix it, run `python -m video_learning.pathfix`.
- **No subtitle file and Whisper isn't installed**: run `install.bat whisper`.

"""The AWS entry points against moto's fake S3, DynamoDB, SQS and Transcribe."""
import json

import boto3
import pytest
from moto import mock_aws

from video_learning.app import aws

BUCKET, TABLE = "vl-data-test", "vl-courses"
PACK = {"title": "T", "summary": "s", "notes_markdown": "n", "key_concepts": [], "flashcards": [{"front": "f", "back": "b"}], "quiz": []}
CHAPTERS = {"lesson_summary": "s", "chapters": [{"start": "00:00", "title": "All", "summary": "s", "repeats": "", "skip": False, "skip_reason": ""}]}


class Ctx:
    def get_remaining_time_in_millis(self):
        return 900_000


@pytest.fixture
def env(monkeypatch, fake_claude):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "eu-west-1")
    with mock_aws():
        boto3.client("s3").create_bucket(Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": "eu-west-1"})
        boto3.client("dynamodb").create_table(
            TableName=TABLE, BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "id", "AttributeType": "S"}])
        url = boto3.client("sqs").create_queue(QueueName="vl-jobs.fifo", Attributes={"FifoQueue": "true"})["QueueUrl"]
        for k, v in {"DATA_BUCKET": BUCKET, "COURSES_TABLE": TABLE, "QUEUE_URL": url, "ACCESS_TOKEN": "tok"}.items():
            monkeypatch.setenv(k, v)
        aws._cache.clear()
        yield url, fake_claude({"save_study_pack": PACK, "save_chapters": CHAPTERS})
        aws._cache.clear()


def call(method, path, body=None, query="", token="tok"):
    event = {"requestContext": {"http": {"method": method}}, "rawPath": path, "rawQueryString": query,
             "headers": {"x-access-token": token}, "body": json.dumps(body) if body is not None else None}
    r = aws.api_handler(event, None)
    return r["statusCode"], json.loads(r["body"]) if r["headers"]["content-type"] == "application/json" else r["body"]


def drain(queue_url):
    sqs = boto3.client("sqs")
    while True:
        msgs = sqs.receive_message(QueueUrl=queue_url, MaxNumberOfMessages=1).get("Messages", [])
        if not msgs:
            return
        aws.worker_handler({"Records": [{"body": m["Body"]} for m in msgs]}, Ctx())
        sqs.delete_message(QueueUrl=queue_url, ReceiptHandle=msgs[0]["ReceiptHandle"])


def test_aws_flow_with_transcribe(env):
    queue_url, fake = env
    assert call("GET", "/api/courses", token="wrong")[0] == 401
    _, course = call("POST", "/api/courses", {"name": "Course"})
    cid = course["id"]

    _, ups = call("POST", f"/api/courses/{cid}/uploads", {"files": [{"path": "01 - Intro.mp4", "type": "video/mp4"},
                                                                     {"path": "02 - Subs.srt", "type": "text/plain"}]})
    assert ups["uploads"][0]["url"].startswith("https://") and "X-Amz-Signature" in ups["uploads"][0]["url"]
    s3 = boto3.client("s3")
    s3.put_object(Bucket=BUCKET, Key=f"courses/{cid}/uploads/01 - Intro.mp4", Body=b"fake video")
    s3.put_object(Bucket=BUCKET, Key=f"courses/{cid}/uploads/02 - Subs.srt", Body=b"1\n00:00:01,000 --> 00:00:02,000\nSubtitle text.\n")

    call("POST", f"/api/courses/{cid}/process", {})
    drain(queue_url)
    _, course = call("GET", f"/api/courses/{cid}")
    assert course["status"] == "transcribing" and len(course["pending"]) == 1
    job = next(iter(course["pending"]))
    assert boto3.client("transcribe").get_transcription_job(TranscriptionJobName=job)["TranscriptionJob"]["Media"]["MediaFileUri"].endswith("01 - Intro.mp4")

    # Amazon Transcribe finishes: its JSON lands in the bucket and EventBridge calls the worker.
    s3.put_object(Bucket=BUCKET, Key=f"courses/{cid}/aws-transcribe/{job}.json", Body=json.dumps({"results": {"items": [
        {"type": "pronunciation", "start_time": "1.0", "alternatives": [{"content": "Spoken"}]},
        {"type": "punctuation", "alternatives": [{"content": "."}]}]}}).encode())
    aws.worker_handler({"source": "aws.transcribe", "detail": {"TranscriptionJobName": job, "TranscriptionJobStatus": "COMPLETED"}}, Ctx())
    drain(queue_url)

    _, course = call("GET", f"/api/courses/{cid}")
    assert course["status"] == "ready", course
    md = s3.get_object(Bucket=BUCKET, Key=f"courses/{cid}/transcripts/01 - Intro.md")["Body"].read().decode()
    assert "**[00:01]** Spoken." in md
    assert len(call("GET", f"/api/courses/{cid}/chapters")[1]["lessons"]) == 2
    assert "## T" in call("GET", f"/api/courses/{cid}/guide")[1]


def test_unsupported_video_format_is_a_warning(env):
    queue_url, fake = env
    _, course = call("POST", "/api/courses", {"name": "c"})
    cid = course["id"]
    boto3.client("s3").put_object(Bucket=BUCKET, Key=f"courses/{cid}/uploads/a.mov", Body=b"x")
    boto3.client("s3").put_object(Bucket=BUCKET, Key=f"courses/{cid}/uploads/b.txt", Body=b"Hello there.")
    call("POST", f"/api/courses/{cid}/process", {})
    drain(queue_url)
    _, course = call("GET", f"/api/courses/{cid}")
    assert course["status"] == "ready" and "convert it to .mp4" in course["warnings"][0]

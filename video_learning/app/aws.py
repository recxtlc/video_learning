"""AWS Lambda entry points (deployed by infra/).

api_handler     Lambda function URL: the HTTP API the web UI calls
worker_handler  SQS FIFO queue (one message per pipeline step, grouped per course)
                and EventBridge "Transcribe Job State Change" events

Configuration comes from environment variables that Terraform sets:
DATA_BUCKET, COURSES_TABLE, QUEUE_URL, ACCESS_TOKEN, TRANSCRIBE_LANGUAGE,
VIDEO_LEARNING_LLM=bedrock, BEDROCK_REGION, VIDEO_STUDY_MODEL
"""
from __future__ import annotations

import base64
import json
import os
import uuid

from ..llm import DEFAULT_MODEL
from .api import API
from .db import DynamoDB
from .pipeline import AWSTranscriber, Pipeline
from .store import S3Store

_cache: dict = {}


def _sqs():
    if "sqs" not in _cache:
        import boto3

        _cache["sqs"] = boto3.client("sqs")
    return _cache["sqs"]


def enqueue(course_id: str, step: str) -> None:
    _sqs().send_message(
        QueueUrl=os.environ["QUEUE_URL"],
        MessageBody=json.dumps({"course": course_id, "step": step}),
        MessageGroupId=course_id,  # one step at a time per course
        MessageDeduplicationId=uuid.uuid4().hex,
    )


def _store():
    if "store" not in _cache:
        _cache["store"] = S3Store(os.environ["DATA_BUCKET"])
    return _cache["store"]


def _db():
    if "db" not in _cache:
        _cache["db"] = DynamoDB(os.environ["COURSES_TABLE"])
    return _cache["db"]


def _model() -> str:
    return os.environ.get("VIDEO_STUDY_MODEL", DEFAULT_MODEL)


def api():
    if "api" not in _cache:
        _cache["api"] = API(_store(), _db(), enqueue, os.environ.get("ACCESS_TOKEN", ""), _model())
    return _cache["api"]


def pipeline():
    if "pipeline" not in _cache:
        transcriber = AWSTranscriber(os.environ["DATA_BUCKET"], os.environ.get("TRANSCRIBE_LANGUAGE", "en-US"))
        _cache["pipeline"] = Pipeline(_store(), _db(), enqueue, transcriber, _model())
    return _cache["pipeline"]


def api_handler(event, context):
    http = event["requestContext"]["http"]
    body = event.get("body") or ""
    raw = base64.b64decode(body) if event.get("isBase64Encoded") else body.encode("utf-8")
    status, ctype, data = api().handle(http["method"], event.get("rawPath", "/"), event.get("rawQueryString", ""),
                                       raw, event.get("headers") or {})
    return {"statusCode": status, "headers": {"content-type": ctype}, "body": data.decode("utf-8")}


def worker_handler(event, context):
    def time_left() -> float:
        return context.get_remaining_time_in_millis() / 1000 if context else 1e9

    if event.get("source") == "aws.transcribe":
        d = event["detail"]
        pipeline().transcribe_done(d["TranscriptionJobName"], d.get("TranscriptionJobStatus") == "COMPLETED",
                                   d.get("FailureReason", ""))
        return
    for record in event.get("Records", []):
        msg = json.loads(record["body"])
        pipeline().run(msg["course"], msg["step"], time_left)

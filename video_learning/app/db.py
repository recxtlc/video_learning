"""The course list: a JSON file locally, a DynamoDB table on AWS.

A course record:
  id, name, exam ("" or e.g. "istqb"), per ("module" | "lesson"), created,
  status: new | queued | transcribing | studying | exams | chapters | ready | error
  message: what is happening now / the error
  pending: {transcribe job name: lesson path} while Amazon Transcribe jobs run
"""
from __future__ import annotations

import json
import secrets
import threading
from datetime import datetime, timezone
from pathlib import Path


def new_course(name: str, exam: str = "", per: str = "module") -> dict:
    return {
        "id": secrets.token_hex(6),
        "name": name.strip() or "Untitled course",
        "exam": exam,
        "per": per if per in ("module", "lesson") else "module",
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "status": "new",
        "message": "Upload videos, subtitles or transcripts, then press Process.",
        "pending": {},
    }


class LocalDB:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.lock = threading.Lock()

    def _load(self) -> dict:
        return json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}

    def _save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def create(self, course: dict) -> dict:
        with self.lock:
            data = self._load()
            data[course["id"]] = course
            self._save(data)
        return course

    def get(self, course_id: str) -> dict | None:
        with self.lock:
            return self._load().get(course_id)

    def list(self) -> list[dict]:
        with self.lock:
            return sorted(self._load().values(), key=lambda c: c["created"], reverse=True)

    def update(self, course_id: str, **fields) -> dict:
        with self.lock:
            data = self._load()
            data[course_id].update(fields)
            self._save(data)
            return data[course_id]

    def remove_pending(self, course_id: str, job: str) -> int:
        """Drop one finished transcription job; return how many are still running."""
        with self.lock:
            data = self._load()
            data[course_id].setdefault("pending", {}).pop(job, None)
            self._save(data)
            return len(data[course_id]["pending"])

    def delete(self, course_id: str) -> None:
        with self.lock:
            data = self._load()
            data.pop(course_id, None)
            self._save(data)


class DynamoDB:
    def __init__(self, table: str, resource=None):
        import boto3

        self.table = (resource or boto3.resource("dynamodb")).Table(table)

    def create(self, course):
        self.table.put_item(Item=course)
        return course

    def get(self, course_id):
        return self.table.get_item(Key={"id": course_id}).get("Item")

    def list(self):
        items, kwargs = [], {}
        while True:
            page = self.table.scan(**kwargs)
            items += page.get("Items", [])
            if "LastEvaluatedKey" not in page:
                break
            kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
        return sorted(items, key=lambda c: c["created"], reverse=True)

    def update(self, course_id, **fields):
        names = {f"#f{i}": k for i, k in enumerate(fields)}
        values = {f":v{i}": v for i, v in enumerate(fields.values())}
        expr = "SET " + ", ".join(f"#f{i} = :v{i}" for i in range(len(fields)))
        return self.table.update_item(
            Key={"id": course_id}, UpdateExpression=expr,
            ExpressionAttributeNames=names, ExpressionAttributeValues=values, ReturnValues="ALL_NEW",
        )["Attributes"]

    def remove_pending(self, course_id, job):
        # Atomic, so two jobs finishing at once can't both miss the "last one done" moment.
        item = self.table.update_item(
            Key={"id": course_id}, UpdateExpression="REMOVE pending.#j",
            ExpressionAttributeNames={"#j": job}, ReturnValues="ALL_NEW",
        )["Attributes"]
        return len(item.get("pending", {}))

    def delete(self, course_id):
        self.table.delete_item(Key={"id": course_id})

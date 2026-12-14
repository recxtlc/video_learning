"""File storage: a local folder or an S3 bucket, behind the same small interface.

Keys are "/"-separated, e.g. courses/<id>/uploads/Module 1/01 - Intro.mp4
"""
from __future__ import annotations

import json
import os
import threading
import shutil
from pathlib import Path


class Store:
    def get(self, key: str) -> bytes | None: ...
    def put(self, key: str, data: bytes, content_type: str | None = None) -> None: ...
    def list(self, prefix: str) -> list[tuple[str, int]]: ...
    def delete_prefix(self, prefix: str) -> None: ...
    def upload_url(self, key: str, content_type: str) -> str: ...

    def get_json(self, key: str, default=None):
        raw = self.get(key)
        return json.loads(raw) if raw is not None else default

    def put_json(self, key: str, data) -> None:
        self.put(key, json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8"), "application/json")

    def get_text(self, key: str) -> str | None:
        raw = self.get(key)
        return raw.decode("utf-8") if raw is not None else None

    def download_prefix(self, prefix: str, dest: Path, suffixes: set[str] | None = None) -> list[Path]:
        """Copy every object under prefix into dest (keeping sub-folders); return the files."""
        prefix = prefix.rstrip("/") + "/"
        files = []
        for key, _size in self.list(prefix):
            rel = key[len(prefix):]
            if not rel or (suffixes and Path(rel).suffix.lower() not in suffixes):
                continue
            path = dest / Path(*rel.split("/"))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(self.get(key) or b"")
            files.append(path)
        return files

    def upload_dir(self, src: Path, prefix: str) -> None:
        prefix = prefix.rstrip("/") + "/"
        for path in sorted(src.rglob("*")):
            if path.is_file():
                ctype = "text/markdown; charset=utf-8" if path.suffix == ".md" else None
                self.put(prefix + path.relative_to(src).as_posix(), path.read_bytes(), ctype)


class LocalStore(Store):
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        path = (self.root / Path(*key.split("/"))).resolve()
        if self.root.resolve() not in path.parents:
            raise ValueError(f"bad key: {key}")
        return path

    def get(self, key):
        path = self._path(key)
        return path.read_bytes() if path.is_file() else None

    def put(self, key, data, content_type=None):
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)

    def list(self, prefix):
        base = self._path(prefix.rstrip("/")) if prefix.strip("/") else self.root
        if not base.exists():
            return []
        files = [base] if base.is_file() else sorted(p for p in base.rglob("*") if p.is_file() and not p.name.endswith(".tmp"))
        return [(p.relative_to(self.root).as_posix(), p.stat().st_size) for p in files]

    def delete_prefix(self, prefix):
        path = self._path(prefix.rstrip("/"))
        if path.is_dir():
            shutil.rmtree(path)
        elif path.exists():
            path.unlink()

    def upload_url(self, key, content_type):
        from urllib.parse import quote

        return f"/api/local-upload?key={quote(key)}"


class S3Store(Store):
    def __init__(self, bucket: str, client=None):
        import boto3
        from botocore.config import Config

        self.bucket = bucket
        region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
        # SigV4 and the regional endpoint, so browser uploads to presigned URLs work in every
        # region without a redirect (a redirect would break the CORS preflight).
        self.s3 = client or boto3.client(
            "s3", region_name=region, config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
            endpoint_url=f"https://s3.{region}.amazonaws.com" if region else None,
        )

    def get(self, key):
        try:
            return self.s3.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except self.s3.exceptions.NoSuchKey:
            return None

    def put(self, key, data, content_type=None):
        extra = {"ContentType": content_type} if content_type else {}
        self.s3.put_object(Bucket=self.bucket, Key=key, Body=data, **extra)

    def list(self, prefix):
        out = []
        for page in self.s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=prefix):
            out += [(o["Key"], o["Size"]) for o in page.get("Contents", [])]
        return out

    def delete_prefix(self, prefix):
        keys = [k for k, _ in self.list(prefix)]
        for i in range(0, len(keys), 1000):
            self.s3.delete_objects(Bucket=self.bucket, Delete={"Objects": [{"Key": k} for k in keys[i:i + 1000]]})

    def upload_url(self, key, content_type):
        return self.s3.generate_presigned_url(
            "put_object", Params={"Bucket": self.bucket, "Key": key, "ContentType": content_type}, ExpiresIn=3600
        )

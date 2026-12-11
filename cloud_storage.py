"""Private Supabase Storage adapter for FrameLab batch ZIPs.

Cloud mode is opt-in. The secret key is read only from server environment
variables and must never be exposed to templates or browser JavaScript.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urljoin
from uuid import UUID

BUCKET = "framelab-private"
DEFAULT_RETENTION_SECONDS = 30 * 60
SIGNED_URL_SECONDS = 5 * 60


def cloud_storage_enabled() -> bool:
    return os.environ.get("FRAMELAB_STORAGE_BACKEND", "local").strip().lower() == "supabase"


def _required_settings() -> tuple[str, str]:
    url = os.environ.get("SUPABASE_URL", "").strip()
    secret = os.environ.get("SUPABASE_SECRET_KEY", "").strip()
    if not url or not secret:
        raise RuntimeError(
            "FrameLab cloud storage is enabled but SUPABASE_URL or "
            "SUPABASE_SECRET_KEY is missing. Configure both as server-side secrets."
        )
    return url.rstrip("/") + "/", secret


@lru_cache(maxsize=1)
def _client():
    from supabase import create_client

    url, secret = _required_settings()
    return create_client(url, secret)


def _data(response: Any):
    return getattr(response, "data", response)


def _db_job_id(job_id: str) -> str:
    return str(UUID(hex=job_id))


def upload_job(job_id: str, zip_path: Path, result: Any, created: float) -> str:
    """Upload a completed ZIP and register its metadata; return its object key."""
    client = _client()
    object_key = f"jobs/{job_id}/passport_photos.zip"
    with zip_path.open("rb") as stream:
        client.storage.from_(BUCKET).upload(
            object_key,
            stream,
            file_options={"content-type": "application/zip", "upsert": "false"},
        )

    created_at = datetime.fromtimestamp(created, timezone.utc)
    expires_at = created_at + timedelta(seconds=DEFAULT_RETENTION_SECONDS)
    row = {
        "job_id": _db_job_id(job_id),
        "created_at": created_at.isoformat(),
        "expires_at": expires_at.isoformat(),
        "total": result.total,
        "successful": result.successful,
        "skipped": result.skipped,
        "failed": result.failed,
        "elapsed_seconds": result.elapsed_seconds,
        "storage_path": object_key,
    }
    try:
        client.table("framelab_jobs").insert(row).execute()
    except Exception:
        # Do not leave an untracked private object if the metadata write fails.
        client.storage.from_(BUCKET).remove([object_key])
        raise
    return object_key


def get_job(job_id: str) -> dict | None:
    client = _client()
    rows = _data(
        client.table("framelab_jobs")
        .select("*")
        .eq("job_id", _db_job_id(job_id))
        .gt("expires_at", datetime.now(timezone.utc).isoformat())
        .limit(1)
        .execute()
    )
    return rows[0] if rows else None


def create_download_url(storage_path: str) -> str:
    response = _client().storage.from_(BUCKET).create_signed_url(
        storage_path, SIGNED_URL_SECONDS, options={"download": True}
    )
    payload = _data(response)
    signed = payload.get("signedURL") or payload.get("signedUrl") or payload.get("signed_url")
    if not signed:
        raise RuntimeError("Supabase did not return a signed download URL.")
    base, _secret = _required_settings()
    if signed.startswith("https://"):
        return signed
    if signed.startswith("/object/"):
        return urljoin(base, "storage/v1" + signed)
    return urljoin(base, signed.lstrip("/"))


def delete_expired_jobs() -> None:
    client = _client()
    now = datetime.now(timezone.utc).isoformat()
    rows = _data(
        client.table("framelab_jobs")
        .select("job_id,storage_path")
        .lte("expires_at", now)
        .limit(500)
        .execute()
    )
    for row in rows or []:
        client.storage.from_(BUCKET).remove([row["storage_path"]])
        client.table("framelab_jobs").delete().eq("job_id", row["job_id"]).execute()

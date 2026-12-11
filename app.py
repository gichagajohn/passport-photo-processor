"""
app.py
------
Flask web front-end for the KNEC Passport Photo Processor.

Reuses the exact same processing pipeline (processor.py, background.py,
face.py, compression.py, utils.py) as the desktop app -- only the
interface changes, from a CustomTkinter window to a browser upload form.

Flow:
    1. GET  /            -> upload form (photos + options)
    2. POST /process     -> saves uploads to a temp folder, runs
                             BatchProcessor exactly as the desktop app
                             does, zips the results, and stores the job
                             so the results page can offer a download.
    3. GET  /download/<job_id>  -> serves the zip, then cleans up.

Each request gets its own temp working directory (via tempfile), so
multiple people can use the app at once without interfering with each
other. Jobs older than JOB_MAX_AGE_SECONDS are swept on every request.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import shutil
import tempfile
import time
import uuid
import zipfile
from contextlib import contextmanager
from pathlib import Path
from typing import Dict

from flask import Flask, Response, abort, redirect, render_template, request, send_file, url_for
from werkzeug.utils import secure_filename

from image_validation import validate_image_file
from cloud_storage import (
    cloud_storage_enabled,
    create_download_url,
    delete_expired_jobs,
    get_job as get_cloud_job,
    upload_job as upload_cloud_job,
)

from processor import (
    COMPRESSION_TARGETS,
    PASSPORT_SIZES,
    BatchProcessor,
    ProcessingResult,
    ProcessingSettings,
)
from utils import SUPPORTED_EXTENSIONS

app = Flask(__name__)
logger = logging.getLogger(__name__)

# Cap total upload size per request. Raised from 50 MB -> 300 MB: a whole
# class folder (selected via the folder picker) uploads everything before
# non-photo files get filtered out server-side, so the old 50 MB cap was
# too easy to hit with a normal-sized folder that just had a few extra
# non-image files sitting in it. 300 MB comfortably covers a few hundred
# phone photos; raise further if your school's class folders run bigger.
app.config["MAX_CONTENT_LENGTH"] = 300 * 1024 * 1024
MAX_FILES_PER_BATCH = 200

PROFILE_CONFIG_PATH = Path(__file__).with_name("photo_profiles.json")
PHOTO_PROFILES = {item["id"]: item for item in json.loads(PROFILE_CONFIG_PATH.read_text(encoding="utf-8"))["profiles"]}

# Configure this directory on a persistent disk in production. The default
# lives under Flask's instance directory and survives ordinary process restarts.
JOBS_ROOT = Path(os.environ.get(
    "FRAMELAB_JOB_DIR", Path(__file__).with_name("instance") / "framelab_jobs"
)).expanduser().resolve()
JOBS_ROOT.mkdir(parents=True, exist_ok=True)
JOB_DB_PATH = JOBS_ROOT / "jobs.sqlite3"
JOB_MAX_AGE_SECONDS = 60 * 30  # private job files expire after 30 minutes


@contextmanager
def _job_db():
    connection = sqlite3.connect(JOB_DB_PATH, timeout=10)
    connection.row_factory = sqlite3.Row
    try:
        yield connection
        connection.commit()
    finally:
        connection.close()


def _init_job_db() -> None:
    with _job_db() as connection:
        connection.execute(
            """CREATE TABLE IF NOT EXISTS jobs (
                job_id TEXT PRIMARY KEY,
                created REAL NOT NULL,
                total INTEGER NOT NULL,
                successful INTEGER NOT NULL,
                skipped INTEGER NOT NULL,
                failed INTEGER NOT NULL,
                elapsed_seconds REAL NOT NULL
            )"""
        )
        connection.execute("CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs(created)")


def _store_job(job_id: str, result: ProcessingResult, created: float) -> None:
    with _job_db() as connection:
        connection.execute(
            """INSERT OR REPLACE INTO jobs
               (job_id, created, total, successful, skipped, failed, elapsed_seconds)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (job_id, created, result.total, result.successful, result.skipped,
             result.failed, result.elapsed_seconds),
        )


def _get_job(job_id: str):
    if not re.fullmatch(r"[a-f0-9]{32}", job_id or ""):
        return None
    if cloud_storage_enabled():
        row = get_cloud_job(job_id)
        if row is None:
            return None
        return {
            "storage_path": row["storage_path"],
            "created": row["created_at"],
            "result": ProcessingResult(
                total=row["total"], successful=row["successful"],
                skipped=row["skipped"], failed=row["failed"],
                elapsed_seconds=row["elapsed_seconds"],
            ),
        }
    with _job_db() as connection:
        row = connection.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
    if row is None:
        return None
    workdir = JOBS_ROOT / job_id
    zip_path = workdir / "passport_photos.zip"
    if not zip_path.is_file() or not zip_path.resolve().is_relative_to(JOBS_ROOT):
        return None
    return {
        "zip_path": zip_path,
        "workdir": workdir,
        "created": row["created"],
        "result": ProcessingResult(
            total=row["total"], successful=row["successful"], skipped=row["skipped"],
            failed=row["failed"], elapsed_seconds=row["elapsed_seconds"],
        ),
    }


_init_job_db()



def resolve_photo_options(profile_id: str, size_choice: str, custom_width: str,
                          custom_height: str, background: str):
    """Resolve user input to a safe output size and background."""
    if profile_id:
        profile = PHOTO_PROFILES.get(profile_id)
        if profile is None:
            raise ValueError("Please select a valid document profile.")
        return tuple(profile["dimensions_px"]), profile["background"]

    if background not in ("white", "light_blue"):
        background = "white"
    if size_choice == "custom":
        width = int(custom_width)
        height = int(custom_height)
        if not (1 <= width <= 5000 and 1 <= height <= 5000):
            raise ValueError("Custom width and height must be between 1 and 5000 pixels.")
        return (width, height), background
    return PASSPORT_SIZES.get(size_choice, PASSPORT_SIZES["413x531"]), background


def _sweep_old_jobs() -> None:
    """Remove expired jobs from the configured storage backend."""
    if cloud_storage_enabled():
        delete_expired_jobs()
    now = time.time()
    cutoff = now - JOB_MAX_AGE_SECONDS
    with _job_db() as connection:
        expired = connection.execute(
            "SELECT job_id FROM jobs WHERE created < ?", (cutoff,)
        ).fetchall()
        connection.execute("DELETE FROM jobs WHERE created < ?", (cutoff,))
    for row in expired:
        workdir = JOBS_ROOT / row["job_id"]
        if workdir.exists() and workdir.is_dir() and not workdir.is_symlink():
            shutil.rmtree(workdir, ignore_errors=True)

    # Also sweep orphaned folders left behind by a crash before the DB write.
    for workdir in JOBS_ROOT.iterdir():
        try:
            if workdir.is_dir() and not workdir.is_symlink():
                age = now - workdir.stat().st_mtime
                if age > JOB_MAX_AGE_SECONDS:
                    shutil.rmtree(workdir, ignore_errors=True)
        except OSError:
            # A concurrent cleanup or filesystem issue should not break
            # an otherwise healthy request.
            continue


@app.route("/healthz", methods=["GET"])
def healthz():
    """Lightweight platform health check; does not depend on storage credentials."""
    return Response("ok", status=200, mimetype="text/plain")


@app.errorhandler(413)
def handle_upload_too_large(e):
    """Catch Flask/Werkzeug's 'Request Entity Too Large' before it reaches
    the browser as a raw error page, and show the same upload form with a
    clear, actionable message instead."""
    limit_mb = app.config["MAX_CONTENT_LENGTH"] // (1024 * 1024)
    return render_template(
        "index.html",
        sizes=list(PASSPORT_SIZES.keys()),
        compressions=list(COMPRESSION_TARGETS.keys()),
        photo_profiles=list(PHOTO_PROFILES.values()),
        error=(
            f"That upload was too large (limit is {limit_mb} MB per batch). "
            "This usually happens with 'Select Folder' if the folder has "
            "extra non-photo files or subfolders in it -- try trimming it "
            "down, or split it into two smaller batches."
        ),
    ), 413


@app.route("/", methods=["GET"])
def index():
    _sweep_old_jobs()
    return render_template(
        "index.html",
        sizes=list(PASSPORT_SIZES.keys()),
        compressions=list(COMPRESSION_TARGETS.keys()),
        photo_profiles=list(PHOTO_PROFILES.values()),
    )


@app.route("/process", methods=["POST"])
def process():
    _sweep_old_jobs()

    uploaded_files = request.files.getlist("photos")
    uploaded_files = [f for f in uploaded_files if f and f.filename]
    if not uploaded_files:
        return render_template(
            "index.html",
            sizes=list(PASSPORT_SIZES.keys()),
            compressions=list(COMPRESSION_TARGETS.keys()),
            photo_profiles=list(PHOTO_PROFILES.values()),
            error="Please choose at least one .jpg/.jpeg/.png photo to upload.",
        ), 400

    if len(uploaded_files) > MAX_FILES_PER_BATCH:
        return render_template(
            "index.html", sizes=list(PASSPORT_SIZES.keys()),
            compressions=list(COMPRESSION_TARGETS.keys()),
            photo_profiles=list(PHOTO_PROFILES.values()),
            error=f"Please process no more than {MAX_FILES_PER_BATCH} photos in one batch.",
        ), 400

    try:
        (width, height), background = resolve_photo_options(
            request.form.get("photo_profile", ""),
            request.form.get("size", "413x531"),
            request.form.get("custom_width", "413"),
            request.form.get("custom_height", "531"),
            request.form.get("background", "white"),
        )
    except (TypeError, ValueError):
        return render_template(
            "index.html",
            sizes=list(PASSPORT_SIZES.keys()),
            compressions=list(COMPRESSION_TARGETS.keys()),
            photo_profiles=list(PHOTO_PROFILES.values()),
            error="Please choose a valid photo profile or enter custom dimensions between 1 and 5000 pixels.",
        ), 400

    compression_choice = request.form.get("compression", "200 KB")
    compression_bytes = COMPRESSION_TARGETS.get(compression_choice, COMPRESSION_TARGETS["200 KB"])

    job_id = uuid.uuid4().hex
    workdir = JOBS_ROOT / job_id
    input_dir = workdir / "input"
    output_root = workdir / "output"
    input_dir.mkdir(parents=True, exist_ok=True)
    output_root.mkdir(parents=True, exist_ok=True)

    saved_count = 0
    used_names = set()
    for uploaded in uploaded_files:
        filename = secure_filename(Path(uploaded.filename).name)
        if not filename:
            continue
        suffix = Path(filename).suffix.lower()
        if suffix not in SUPPORTED_EXTENSIONS:
            continue
        # Browsers can upload different folders containing identically named
        # files. Keep every image rather than silently overwriting earlier ones.
        stem = Path(filename).stem
        candidate = filename
        duplicate_index = 2
        while candidate.casefold() in used_names:
            candidate = f"{stem}_{duplicate_index}{suffix}"
            duplicate_index += 1
        used_names.add(candidate.casefold())
        destination = input_dir / candidate
        uploaded.save(destination)
        is_valid, _reason = validate_image_file(destination)
        if not is_valid:
            destination.unlink(missing_ok=True)
            continue
        saved_count += 1

    if saved_count == 0:
        shutil.rmtree(workdir, ignore_errors=True)
        return render_template(
            "index.html",
            sizes=list(PASSPORT_SIZES.keys()),
            compressions=list(COMPRESSION_TARGETS.keys()),
            photo_profiles=list(PHOTO_PROFILES.values()),
            error="No valid JPG or PNG photos were found. Check that the files are real, readable images and try again.",
        ), 400

    settings = ProcessingSettings(
        input_dir=input_dir,
        output_dir=output_root,
        background=background,
        target_size=(width, height),
        compression_bytes=compression_bytes,
    )

    try:
        result: ProcessingResult = BatchProcessor(settings).run()
    except Exception:  # noqa: BLE001 - keep details in server logs, not customer output
        logger.exception(
            "FrameLab batch processing failed (job_id=%s, valid_files=%s)",
            job_id, saved_count,
        )
        shutil.rmtree(workdir, ignore_errors=True)
        return render_template(
            "index.html",
            sizes=list(PASSPORT_SIZES.keys()),
            compressions=list(COMPRESSION_TARGETS.keys()),
            photo_profiles=list(PHOTO_PROFILES.values()),
            error="We could not process this batch. Please check that your photos are valid JPG or PNG images and try again.",
        ), 500

    output_subfolder = output_root / f"{input_dir.name} PASSPORT"
    zip_path = workdir / "passport_photos.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for item in output_subfolder.iterdir():
            # Never include internal processing logs in customer downloads.
            if item.is_file() and item.suffix.lower() in SUPPORTED_EXTENSIONS:
                zf.write(item, arcname=item.name)

    created = time.time()
    if cloud_storage_enabled():
        try:
            upload_cloud_job(job_id, zip_path, result, created)
        except Exception:  # noqa: BLE001 - do not expose provider details to customers
            shutil.rmtree(workdir, ignore_errors=True)
            return render_template(
                "index.html", sizes=list(PASSPORT_SIZES.keys()),
                compressions=list(COMPRESSION_TARGETS.keys()),
                photo_profiles=list(PHOTO_PROFILES.values()),
                error="We could not securely save your results. Please try again in a moment.",
            ), 503
        # The ZIP now lives in the private bucket. Remove the entire local
        # workspace so uploaded source portraits do not linger on disk.
        shutil.rmtree(workdir, ignore_errors=True)
    else:
        _store_job(job_id, result, created)

    return redirect(url_for("job_results", job_id=job_id))


@app.route("/results/<job_id>", methods=["GET"])
def job_results(job_id: str):
    _sweep_old_jobs()
    info = _get_job(job_id)
    if info is None:
        abort(404, description="This result has expired. Please process your photos again.")
    return render_template("result.html", result=info["result"], job_id=job_id)


@app.route("/download/<job_id>", methods=["GET"])
def download(job_id: str):
    _sweep_old_jobs()
    info = _get_job(job_id)
    if info is None:
        abort(404, description="This download has expired. Please process your photos again.")
    if cloud_storage_enabled():
        return redirect(create_download_url(info["storage_path"]), code=302)
    return send_file(
        info["zip_path"],
        as_attachment=True,
        download_name="passport_photos.zip",
        mimetype="application/zip",
    )


if __name__ == "__main__":
    # debug=True is fine for local testing; a production deployment should
    # run this via gunicorn (see Procfile), not the Flask dev server.
    app.run(host="0.0.0.0", port=5000, debug=False)
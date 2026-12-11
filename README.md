# FrameLab — Passport & ID Photo Studio

FrameLab is a browser-based photo preparation studio for individuals, schools, cybercafés and photography businesses. It turns portrait photos into consistently framed, background-cleaned, compressed passport and ID images.

## Current capabilities

- Batch upload of JPG, JPEG and PNG photos, including folder selection in supported browsers.
- Background replacement (white or light blue).
- Face detection and automatic portrait framing with MediaPipe.
- Preset and custom output dimensions.
- A configurable country/document profile catalogue, starting with the Kenya eCitizen registration photograph profile.
- JPEG compression to a selected maximum file-size target.
- Batch summary and ZIP download.
- Responsive customer-facing studio interface.

## Run locally

Requirements: Python 3.11 or 3.12 recommended. Image-processing dependencies may require a recent 64-bit Python environment.

```bash
git clone https://github.com/gichagajohn/passport-photo-processor.git
cd passport-photo-processor
python -m venv .venv

# Windows PowerShell
.venv\\Scripts\\Activate.ps1

# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
python app.py
```

Open http://127.0.0.1:5000.

The first run may download the MediaPipe face model and rembg segmentation model. Allow time and disk space for these downloads.

## Deploying for free testing

This is a Python web service, not a static GitHub Pages site. A Render Blueprint is included in `render.yaml` and selects the **Free** web-service plan in the Singapore region. It uses the `/healthz` health check and prompts for the Supabase server secret without storing it in Git.

**This is a temporary testing deployment, not production hosting.** Render Free provides 512 MB RAM, spins the service down after 15 minutes without inbound traffic (the next visit can take about a minute to wake), and has an ephemeral filesystem. Local uploads, temporary files and SQLite changes can disappear when the service restarts, redeploys or spins down. Free services can also be restarted by the platform. See [Render free instance limitations](https://render.com/docs/free) and [Render pricing](https://render.com/pricing).

The image-processing stack (MediaPipe, rembg and ONNX Runtime) may exceed the Free instance's memory limit, especially for large batches. For initial testing, use a few small JPG/PNG images at a time. If processing runs out of memory, that is a hosting limitation; do not treat it as a defect in the photo-processing workflow. No paid service or add-on is required by this Blueprint.

To deploy, connect the GitHub repository to Render, choose **New + → Blueprint**, review that the service is on the **Free** plan, then provide `SUPABASE_SECRET_KEY` in Render's secret prompt. The secret is marked `sync: false` in the Blueprint and is never committed to the repository. Keep the FrameLab Supabase bucket private. The live service should not be considered ready until its first deploy succeeds and a real private upload/download test passes.

- Build command: `pip install -r requirements.txt`
- Start command: `gunicorn app:app --workers 1 --threads 2 --timeout 300`
- Health check: `/healthz`

The included `Procfile` contains the Gunicorn start command. Before production, move to a host with sufficient memory and durable storage, then verify upload limits, request timeouts, retention and cleanup behavior.

## Important production-readiness work

The current application is an early commercial foundation, not yet a complete paid SaaS. Before accepting payments or large customer batches, complete these items:

1. Move job metadata into the SQLite job registry (implemented in this milestone); configure `FRAMELAB_JOB_DIR` to a persistent disk path so both metadata and ZIPs survive ordinary process restarts. A single shared persistent filesystem is still required; this is not multi-instance object storage.
2. Add a background worker and queue so long batches do not occupy a web request.
3. Add authentication, customer accounts, business workspaces and job history.
4. Add configurable plans, quotas and payment-provider integration.
5. Add rate limiting, CSRF protection and operational monitoring. The app now validates image content and rejects unreadable or mismatched files, but these controls do not replace the remaining production safeguards.
6. Use private object storage with short-lived download links and automated deletion. An opt-in Supabase backend is now available; see the cloud-storage setup below.
7. Add image previews and print-sheet layouts. Country/document profiles are stored in `photo_profiles.json` and must be verified against issuing-authority requirements before being labelled official. The first profile is specifically for the Kenya eCitizen registration photograph, not a general Kenyan passport-application preset.
8. Publish a privacy notice, terms of service and a clear retention policy.

### Private Supabase Storage (optional cloud deployment)

FrameLab can store completed ZIPs in the dedicated private `framelab-private` bucket and keep job metadata in the isolated `public.framelab_jobs` table. The table has RLS enabled and no browser-role grants; the server uses a Supabase secret key only. Papers Hub tables and buckets are not used by FrameLab.

Set these **server-side environment variables** on the Python host (never use a `NEXT_PUBLIC_` prefix and never put the secret in source control):

- `FRAMELAB_STORAGE_BACKEND=supabase`
- `SUPABASE_URL=https://<project-ref>.supabase.co`
- `SUPABASE_SECRET_KEY=<server-side-secret-key>`

Use the project's current secret key from Supabase API settings. Do not use the publishable/anon key for this server-only operation. With the variables absent, the app keeps using its local SQLite/filesystem backend. When cloud mode is enabled, failed cloud writes fail closed rather than silently storing customer photos locally. ZIP downloads use five-minute signed URLs; cloud job records and objects expire after 30 minutes and are swept on incoming requests. A scheduled cleanup task should be added before high-volume production use so expiry does not depend on traffic.

The private bucket currently accepts JPEG, PNG and ZIP objects. FrameLab stores only the result ZIP in cloud storage in this milestone. After a successful cloud upload, the complete local job workspace, including source portraits, is removed.

### Temporary-file and deployment note

The job registry stores metadata in SQLite and ZIP files under `FRAMELAB_JOB_DIR`. When this path points to a persistent disk, jobs can be restored after an ordinary application-process restart on a single host. The default `instance/framelab_jobs` path is suitable for local development only unless the deployment platform explicitly persists it. This design does not support multiple application instances unless they share the same filesystem; it is an interim single-host solution, not a substitute for private object storage and a shared job service.

## Repository layout

```
app.py                 Flask routes and temporary batch lifecycle
photo_profiles.json   Country/document-specific output profiles and source notes
processor.py           Batch processing pipeline
background.py          Background removal and colour compositing
face.py                MediaPipe face detection
jpeg_compression.py    JPEG size targeting
utils.py               Image loading, discovery and logging helpers
templates/             Customer upload and result pages
static/style.css       Responsive FrameLab visual system
tests/                 Automated web smoke tests
.github/workflows/     Continuous integration
```

## Privacy and photo handling

Passport and identity photos can contain sensitive personal information. Only upload images you are authorised to process. The prototype processes files temporarily; production deployment must implement and clearly communicate a tested retention/deletion policy before handling real customer traffic.

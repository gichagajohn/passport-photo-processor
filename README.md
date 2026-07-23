# KNEC Passport Photo Processor -- Web Version

A browser-based version of the desktop KNEC Passport Photo Processor.
Same pipeline (background removal, MediaPipe face detection, passport
cropping, compression) -- just a Flask upload form instead of a
CustomTkinter window, so it can run locally in a browser tab **and** be
deployed as a live demo for a portfolio.

---

## Part 1: Run it locally for testing

```bash
cd webapp
python -m venv venv

# Windows
venv\Scripts\activate
# macOS/Linux
source venv/bin/activate

pip install -r requirements.txt
python app.py
```

Then open **http://localhost:5000** in your browser.

- Upload a few `.jpg`/`.jpeg`/`.png` photos, pick your options, click
  **Process Photos**.
- You'll land on a results page with a summary and a **Download
  passport_photos.zip** button.
- The first run will download two one-time model files in the
  background (MediaPipe's face model, ~230 KB, and rembg's background
  removal model, ~170 MB) -- this can take a minute depending on your
  connection; every run after that is fast.

This local version is capped at 50 MB per upload batch (see
`MAX_CONTENT_LENGTH` in `app.py` -- raise it if you need bigger batches
for your own testing).

---

## Part 2: Putting it on GitHub for your portfolio

**Important thing to know first:** GitHub itself (via GitHub Pages) can
only serve static files -- HTML/CSS/JS with no backend. It **cannot**
run this Flask app directly, because this app needs a real Python
process (and ~1-2 GB of RAM for MediaPipe/rembg/onnxruntime).

The standard, completely normal pattern for a portfolio project like
this is:
- **Code lives on GitHub** (so people can read/clone it, and it shows
  up on your profile).
- **A free hosting service actually runs it**, and you link the live
  URL from your GitHub README and portfolio.

This repo is already set up for that. Recommended host: **Render**
(simplest free-tier setup for a Flask app with native dependencies).

### Steps to deploy on Render

1. Push this `webapp/` folder to a GitHub repository.
2. Go to [render.com](https://render.com), sign up (free), click
   **New +** -> **Web Service**.
3. Connect your GitHub repo.
4. Configure:
   - **Root Directory:** `webapp` (if this folder isn't the repo root)
   - **Runtime:** Python 3
   - **Build Command:** `pip install -r requirements.txt`
   - **Start Command:** `gunicorn app:app --workers 1 --threads 4 --timeout 300`
     (this is already saved in the `Procfile`, so Render may auto-detect it)
   - **Instance Type:** at minimum the free tier; if MediaPipe/rembg
     run out of memory on the free tier, upgrade to the smallest paid
     tier (usually a couple of dollars/month) -- these libraries are
     genuinely memory-hungry.
5. Click **Create Web Service**. First deploy takes a few minutes
   (installing mediapipe/onnxruntime/rembg is a large download).
6. Once live, Render gives you a URL like
   `https://knec-passport-processor.onrender.com` -- put that in your
   GitHub README and portfolio.

### Alternative hosts

- **Railway** (railway.app) -- similar free-tier flow, also
  Procfile-compatible.
- **PythonAnywhere** -- works, but their free tier has stricter CPU/
  memory limits that may struggle with mediapipe + rembg together.
- **Fly.io** -- more configuration (a `fly.toml` + Dockerfile) but more
  control over memory allocation if the above free tiers are too tight.

### A note on the free tier and cold starts

Free tiers on Render/Railway "spin down" the app after a period of no
traffic, and the first request after that takes 30-60 seconds to wake
back up. This is normal and expected for a portfolio demo -- just
something to mention if a visitor says "it seemed slow at first."

### If you want an actually-static GitHub Pages page too

Nothing stops you from **also** creating a simple static landing page
(GitHub Pages) with screenshots, a description, and a big "Try the live
demo" button linking to your Render URL -- that's a common and
effective portfolio pattern, and it's just plain HTML, no Flask needed
for that landing page itself.

---

## Project Structure

```
webapp/
    app.py              Flask routes: upload form, processing, download
    processor.py         Same batch pipeline as the desktop app
    background.py        Same rembg background removal + colour compositing
    face.py               Same MediaPipe face detection wrapper
    compression.py        Same binary-search JPEG compression
    utils.py              Same shared helpers
    templates/
        index.html        Upload form
        result.html        Summary + download page
    static/
        style.css
    requirements.txt
    Procfile              For gunicorn-based deployment (Render/Railway)
    README.md
```

---

## Differences from the desktop app

- **No persistent settings** -- each visitor starts fresh (a stateless
  web app doesn't remember one person's last folder choice the way a
  desktop app can).
- **Upload/download instead of folders** -- you select files from your
  device instead of pointing at a local folder, and get a zip back
  instead of files written to a chosen output folder.
- **One batch per request** -- processing happens synchronously while
  you wait, with the results page appearing once it's done. For a
  demo/testing batch of a handful to a few dozen photos this is
  fine; a very large batch (hundreds of photos) would benefit from a
  background job queue instead, which is a reasonable next step if you
  outgrow this.

# youtube-uploader

One-file CLI (`yt_upload.py`) that uploads videos to YouTube through the Data API v3. Built so Claude Code (local or cloud sessions) can publish videos unattended.

No API audit is needed: since 2 Nov 2026, uploads from unverified API projects can be public. Default quota is 100 uploads/day per Google Cloud project.

## One-time Google setup

1. [Google Cloud Console](https://console.cloud.google.com/) → create a project → **APIs & Services → Library** → enable **YouTube Data API v3**.
2. **OAuth consent screen** → External → add scopes `youtube.upload`, `youtube.readonly`, `youtube.force-ssl` (for `update`) and `yt-analytics.readonly` → add yourself as a test user → **Publish app → In production**.
   Leaving it in *Testing* makes refresh tokens expire every 7 days. You'll see an "unverified app" warning once when signing in; click *Advanced → continue*.
3. **Credentials → Create credentials → OAuth client ID → Desktop app** → download JSON → save as `client_secret.json` in this folder (git-ignored).

## Sign in (local machine, once)

```bash
uv run yt_upload.py auth
```

Opens a browser, sign in with the Google account that owns the channel (pick the brand account/channel if asked). Saves `token.json` (git-ignored).

## Upload

```bash
uv run yt_upload.py upload video.mp4 --title "Title" --description-file desc.txt \
  --tags "a,b,c" --privacy public --thumbnail thumb.jpg
```

Useful flags: `--privacy public|unlisted|private` (default **private**), `--publish-at 2026-12-10T15:00` (schedule; local time unless it ends in `Z`), `--synthetic` (AI/altered-content disclosure), `--category 20`, `--language en`, `--no-notify`, `--made-for-kids`, `--paid-placement`.

Prints one JSON line on success: `{"id", "url", "studio", "privacy", "publishAt", "thumbnail"}`. Progress and errors go to stderr. Exit code 2 = auth problem, 1 = API error.

## Change a video after upload

```bash
uv run yt_upload.py update VIDEO_ID --title "New title"          # retitle
uv run yt_upload.py update VIDEO_ID --publish-at 2026-12-12T16:00Z  # reschedule
uv run yt_upload.py update VIDEO_ID --unschedule                 # pull a scheduled video, keep it private
```

Also `--description`, `--description-file`, `--tags`, `--privacy`. Needs the `youtube.force-ssl` scope: tokens made before 12 Dec 2026 lack it, so re-run `auth` and `export-env` once (exit code 2 tells you when).

## Cloud sessions (Claude Code on the web)

Cloud sessions can't do the browser sign-in, so they read credentials from env vars instead.

1. Locally, after `auth`: `uv run yt_upload.py export-env` prints `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN`. **These are secrets** — they grant upload access to the channel.
2. In claude.ai/code, edit the cloud **environment** used for this repo → paste those three lines into its environment variables.
3. In the same environment, set **network access** so it can reach Google: either *Full*, or custom allowlist with `oauth2.googleapis.com`, `www.googleapis.com`, `youtube.googleapis.com` (plus PyPI, which the default trusted list already includes).
4. The video file has to exist inside the cloud session: generate or download it there (video files are git-ignored here to keep the repo small; `git add -f` if you really want one committed).

### Using it from any repo (helper prompt)

The script holds no secrets, so sessions in other repos can run it straight from GitHub. Paste this into a session or a repo's CLAUDE.md:

```text
To publish a video to my YouTube channel, use my uploader:
  uv run https://raw.githubusercontent.com/ilrein/youtube-uploader/main/yt_upload.py upload <video> --title "<title>" [--description-file f.txt] [--tags "a,b"] [--thumbnail t.jpg] [--privacy private|unlisted|public] [--publish-at 2026-12-10T15:00Z] [--synthetic]
  To change the cover of an existing video or Short: ... yt_upload.py set-thumbnail <video_id> <image>
(If uv is missing: pip install uv, or curl -LsSf https://astral.sh/uv/install.sh | sh)
Rules: everything must be automated; never give me manual steps. Shorts covers work via --thumbnail (the script waits for processing). Upload as private unless I explicitly say public or give a schedule. Add --synthetic for realistic AI-generated people or scenes. Credentials come from the YT_CLIENT_ID / YT_CLIENT_SECRET / YT_REFRESH_TOKEN env vars; never print them. Exit code 2 means auth is missing or expired: stop and tell me. Don't retry quotaExceeded errors. Report the "url" and "studio" links from the JSON output.
```

The environment also needs `raw.githubusercontent.com` reachable (in addition to the Google domains above).

To revoke access at any time: <https://myaccount.google.com/permissions> → remove the app, then re-run `auth` + `export-env`.

## Limits & gotchas

- 100 uploads/day and 100/minute per project; more requires the [audit/quota form](https://support.google.com/youtube/contact/yt_api_form).
- Custom thumbnails need a phone-verified channel; otherwise the thumbnail step fails but the upload still succeeds.
- Shorts covers: YouTube ignores a thumbnail set before processing finishes, so with `--thumbnail` the script polls processing status (needs the `youtube.readonly` scope granted by `auth`) and sets it afterwards. This can add a few minutes. A public upload shows the auto-picked frame until then.
- "Locked as private" in YouTube Studio is a channel-level restriction, not an API one — appeal in Studio.

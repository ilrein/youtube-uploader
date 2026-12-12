#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = [
#   "google-api-python-client>=2.150",
#   "google-auth-oauthlib>=1.2",
# ]
# ///
"""Upload videos to YouTube via the Data API v3.

  uv run yt_upload.py auth                      # one-time browser sign-in
  uv run yt_upload.py upload video.mp4 --title "My video" [options]
  uv run yt_upload.py update VIDEO_ID [--title ...] [--publish-at ...|--unschedule] [--privacy ...]

Prints a JSON result line on success, so it is easy to drive from scripts or Claude.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

UPLOAD_SCOPE = "https://www.googleapis.com/auth/youtube.upload"
READ_SCOPE = "https://www.googleapis.com/auth/youtube.readonly"  # to poll processing status (Shorts thumbnails)
EDIT_SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"  # `update`: retitle/reschedule/unschedule videos
ANALYTICS_SCOPE = "https://www.googleapis.com/auth/yt-analytics.readonly"  # read retention / viewed-vs-swiped
SCOPES = [UPLOAD_SCOPE, READ_SCOPE, EDIT_SCOPE, ANALYTICS_SCOPE]
HERE = Path(__file__).resolve().parent
CLIENT_SECRET = Path(os.environ.get("YT_CLIENT_SECRET_FILE", HERE / "client_secret.json"))
TOKEN = Path(os.environ.get("YT_TOKEN", HERE / "token.json"))

RETRY_STATUS = {500, 502, 503, 504}
MAX_RETRIES = 8


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def env_credentials() -> Credentials | None:
    """Headless credentials for cloud/CI: YT_CLIENT_ID + YT_CLIENT_SECRET + YT_REFRESH_TOKEN."""
    cid, secret, refresh = (os.environ.get(k) for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN"))
    if not (cid and secret and refresh):
        return None
    creds = Credentials(None, refresh_token=refresh, client_id=cid, client_secret=secret,
                        token_uri="https://oauth2.googleapis.com/token")  # keep whatever scopes were granted
    try:
        creds.refresh(Request())
    except RefreshError as e:
        log(f"YT_REFRESH_TOKEN rejected ({e}). Re-run `auth` locally, then `export-env`, and update the secrets.")
        sys.exit(2)
    return creds


def get_credentials(interactive: bool) -> Credentials:
    """interactive=True always runs the browser sign-in (the `auth` command)."""
    if interactive:
        return browser_sign_in()
    if creds := env_credentials():
        return creds
    creds = None
    if TOKEN.exists():
        creds = Credentials.from_authorized_user_file(str(TOKEN))
    if creds and creds.valid:
        return creds
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            TOKEN.write_text(creds.to_json())
            return creds
        except RefreshError as e:
            log(f"Refresh token rejected ({e}). Re-run `auth`. "
                "If this happens every ~7 days, your OAuth consent screen is still in Testing mode.")
            sys.exit(2)
    log("Not signed in. Locally: uv run yt_upload.py auth. "
        "In cloud: set YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN (see README).")
    sys.exit(2)


def browser_sign_in() -> Credentials:
    if not CLIENT_SECRET.exists():
        log(f"Missing {CLIENT_SECRET}. Download the OAuth client (Desktop app) JSON from Google Cloud Console.")
        sys.exit(2)
    flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRET), SCOPES)
    creds = flow.run_local_server(port=0, prompt="consent", access_type="offline")
    TOKEN.write_text(creds.to_json())
    os.chmod(TOKEN, 0o600)
    return creds


def youtube(interactive: bool = False):
    return build("youtube", "v3", credentials=get_credentials(interactive), cache_discovery=False)


def cmd_auth(_args) -> None:
    get_credentials(interactive=True)
    log(f"Signed in. Token saved to {TOKEN}")


def cmd_export_env(_args) -> None:
    """Print the env vars a headless/cloud environment needs. Treat the output as a secret."""
    if not TOKEN.exists():
        sys.exit("No token.json yet. Run `auth` first.")
    data = json.loads(TOKEN.read_text())
    for key, field in (("YT_CLIENT_ID", "client_id"), ("YT_CLIENT_SECRET", "client_secret"),
                       ("YT_REFRESH_TOKEN", "refresh_token")):
        print(f"{key}={data[field]}")


def parse_publish_at(value: str) -> str:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.astimezone()  # treat naive times as local time
    if dt <= datetime.now(timezone.utc):
        raise argparse.ArgumentTypeError("--publish-at must be in the future")
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def resumable_upload(request) -> dict:
    response, retry = None, 0
    while response is None:
        try:
            status, response = request.next_chunk()
            if status:
                log(f"Uploading... {int(status.progress() * 100)}%")
        except HttpError as e:
            if e.resp.status not in RETRY_STATUS:
                raise
            err = e
        except (ConnectionError, TimeoutError, OSError) as e:
            err = e
        else:
            continue
        retry += 1
        if retry > MAX_RETRIES:
            raise SystemExit(f"Giving up after {MAX_RETRIES} retries: {err}")
        sleep = random.uniform(0, 2**retry)
        log(f"Retryable error ({err}); sleeping {sleep:.1f}s")
        time.sleep(sleep)
    return response


def cmd_upload(args) -> None:
    video = Path(args.file)
    if not video.is_file():
        sys.exit(f"No such file: {video}")

    description = args.description or ""
    if args.description_file:
        description = Path(args.description_file).read_text()

    status = {
        "privacyStatus": args.privacy,
        "selfDeclaredMadeForKids": args.made_for_kids,
        "containsSyntheticMedia": args.synthetic,
    }
    if args.publish_at:
        status["privacyStatus"] = "private"  # required by the API for scheduled publishing
        status["publishAt"] = args.publish_at

    body = {
        "snippet": {
            "title": args.title[:100],
            "description": description[:5000],
            "tags": [t.strip() for t in (args.tags or "").split(",") if t.strip()],
            "categoryId": args.category,
        },
        "status": status,
        # Must be explicit since Nov 2026, otherwise the video is not declared free of paid placement.
        "paidProductPlacementDetails": {"hasPaidProductPlacement": args.paid_placement},
    }
    if args.language:
        body["snippet"]["defaultLanguage"] = args.language
        body["snippet"]["defaultAudioLanguage"] = args.language

    yt = youtube()
    request = yt.videos().insert(
        part=",".join(body.keys()),
        body=body,
        notifySubscribers=not args.no_notify,
        media_body=MediaFileUpload(str(video), chunksize=8 * 1024 * 1024, resumable=True),
    )
    log(f"Uploading {video.name} ({video.stat().st_size / 1e6:.1f} MB)")
    result = resumable_upload(request)
    video_id = result["id"]

    out = {
        "id": video_id,
        "url": f"https://youtu.be/{video_id}",
        "studio": f"https://studio.youtube.com/video/{video_id}/edit",
        "privacy": result.get("status", {}).get("privacyStatus"),
        "publishAt": result.get("status", {}).get("publishAt"),
        "thumbnail": None,
    }

    if args.thumbnail:
        out["processing"] = wait_for_processing(yt, video_id, args.processing_timeout)
        out["thumbnail"] = set_thumbnail(yt, video_id, args.thumbnail)

    print(json.dumps(out))


def wait_for_processing(yt, video_id: str, timeout: int) -> str:
    """Poll until YouTube finishes processing. Shorts ignore thumbnails set before this."""
    deadline = time.monotonic() + timeout
    log("Waiting for YouTube to finish processing before setting the thumbnail...")
    while True:
        try:
            items = yt.videos().list(part="processingDetails,status", id=video_id).execute().get("items", [])
        except HttpError as e:
            if e.resp.status == 403:
                # Old token with upload-only access: can't poll, so give processing a fixed head start.
                log("No read access to poll processing (re-run `auth` to fix); waiting 120s instead.")
                time.sleep(min(120, timeout))
                return "unknown (no read access)"
            raise
        if items:
            proc = items[0].get("processingDetails", {}).get("processingStatus")
            upload = items[0].get("status", {}).get("uploadStatus")
            if proc == "succeeded" or upload == "processed":
                return "succeeded"
            if proc in ("failed", "terminated") or upload in ("failed", "rejected", "deleted"):
                return f"failed ({proc or upload})"
        if time.monotonic() > deadline:
            return "timeout"
        time.sleep(10)


def set_thumbnail(yt, video_id: str, image: str) -> str:
    for attempt in range(1, 5):
        try:
            yt.thumbnails().set(videoId=video_id, media_body=MediaFileUpload(image)).execute()
            return "set"
        except HttpError as e:
            if e.resp.status in RETRY_STATUS and attempt < 4:
                time.sleep(5 * attempt)
                continue
            # 403 forbidden here usually means the channel isn't verified for custom thumbnails.
            log(f"Thumbnail failed: {e}")
            return f"failed: {e.reason}"
    return "failed"


def cmd_update(args) -> None:
    """Change title/description/tags or the schedule of an existing video (needs the youtube.force-ssl scope)."""
    yt = youtube()
    items = yt.videos().list(part="snippet,status", id=args.video_id).execute().get("items", [])
    if not items:
        sys.exit(f"No video {args.video_id} on this channel")
    v = items[0]
    snippet, status = v["snippet"], v["status"]
    parts = []
    if args.title or args.description is not None or args.description_file or args.tags is not None:
        new = {k: snippet[k] for k in ("title", "categoryId") if k in snippet}
        for k in ("description", "tags", "defaultLanguage", "defaultAudioLanguage"):
            if k in snippet:
                new[k] = snippet[k]
        if args.title:
            new["title"] = args.title[:100]
        if args.description is not None:
            new["description"] = args.description[:5000]
        if args.description_file:
            new["description"] = Path(args.description_file).read_text()[:5000]
        if args.tags is not None:
            new["tags"] = [t.strip() for t in args.tags.split(",") if t.strip()]
        snippet = new
        parts.append("snippet")
    if args.publish_at or args.unschedule or args.privacy:
        new = {k: status[k] for k in ("privacyStatus", "publishAt", "selfDeclaredMadeForKids",
                                      "containsSyntheticMedia", "embeddable", "license",
                                      "publicStatsViewable") if k in status}
        if args.unschedule:
            new.pop("publishAt", None)
            new["privacyStatus"] = "private"
        if args.publish_at:
            new["privacyStatus"] = "private"  # required by the API for scheduled publishing
            new["publishAt"] = args.publish_at
        if args.privacy:
            new["privacyStatus"] = args.privacy
            if args.privacy != "private":
                new.pop("publishAt", None)
        status = new
        parts.append("status")
    if not parts:
        sys.exit("Nothing to update: pass --title, --description[-file], --tags, --publish-at, --unschedule or --privacy")
    body = {"id": args.video_id}
    body.update({p: {"snippet": snippet, "status": status}[p] for p in parts})
    r = yt.videos().update(part=",".join(parts), body=body).execute()
    print(json.dumps({"id": args.video_id, "url": f"https://youtu.be/{args.video_id}",
                      "studio": f"https://studio.youtube.com/video/{args.video_id}/edit",
                      "title": r.get("snippet", v["snippet"]).get("title"),
                      "privacy": r.get("status", v["status"]).get("privacyStatus"),
                      "publishAt": r.get("status", v["status"]).get("publishAt")}))


def cmd_set_thumbnail(args) -> None:
    yt = youtube()
    out = {"id": args.video_id, "processing": wait_for_processing(yt, args.video_id, args.processing_timeout)}
    out["thumbnail"] = set_thumbnail(yt, args.video_id, args.image)
    print(json.dumps(out))
    if out["thumbnail"] != "set":
        sys.exit(1)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("auth", help="sign in once in the browser and save token.json").set_defaults(func=cmd_auth)
    sub.add_parser("export-env", help="print YT_* env vars for cloud sessions (secret!)").set_defaults(
        func=cmd_export_env)

    u = sub.add_parser("upload", help="upload a video")
    u.add_argument("file")
    u.add_argument("--title", required=True)
    d = u.add_mutually_exclusive_group()
    d.add_argument("--description")
    d.add_argument("--description-file")
    u.add_argument("--tags", help="comma-separated")
    u.add_argument("--category", default="22", help="category id (default 22 People & Blogs; 20 Gaming, 27 Education, 28 Sci&Tech)")
    u.add_argument("--privacy", choices=["public", "unlisted", "private"], default="private",
                   help="default private, so nothing goes public by accident")
    u.add_argument("--publish-at", type=parse_publish_at,
                   help="schedule, e.g. 2026-12-10T15:00 (local) or ...Z; implies private until then")
    u.add_argument("--thumbnail", help="jpg/png; works for Shorts too (set after processing finishes)")
    u.add_argument("--processing-timeout", type=int, default=900,
                   help="seconds to wait for processing before setting the thumbnail (default 900)")
    u.add_argument("--language", help="e.g. en")
    u.add_argument("--made-for-kids", action="store_true")
    u.add_argument("--synthetic", action="store_true", help="disclose realistic altered/AI-generated content")
    u.add_argument("--paid-placement", action="store_true", help="video contains paid product placement")
    u.add_argument("--no-notify", action="store_true", help="don't notify subscribers")
    u.set_defaults(func=cmd_upload)

    up = sub.add_parser("update", help="retitle, reschedule or unschedule an existing video or Short")
    up.add_argument("video_id")
    up.add_argument("--title")
    dd = up.add_mutually_exclusive_group()
    dd.add_argument("--description")
    dd.add_argument("--description-file")
    up.add_argument("--tags", help="comma-separated; replaces the current tags")
    sched = up.add_mutually_exclusive_group()
    sched.add_argument("--publish-at", type=parse_publish_at, help="new scheduled time (keeps it private until then)")
    sched.add_argument("--unschedule", action="store_true", help="drop the schedule and keep the video private")
    up.add_argument("--privacy", choices=["public", "unlisted", "private"],
                    help="set visibility now (public/unlisted clears any schedule)")
    up.set_defaults(func=cmd_update)

    t = sub.add_parser("set-thumbnail", help="set/replace the thumbnail of an existing video or Short")
    t.add_argument("video_id")
    t.add_argument("image")
    t.add_argument("--processing-timeout", type=int, default=900)
    t.set_defaults(func=cmd_set_thumbnail)

    args = p.parse_args()
    try:
        args.func(args)
    except HttpError as e:
        log(f"YouTube API error {e.resp.status}: {e.reason}")
        if e.resp.status == 403 and "insufficient" in str(e).lower():
            log("This token lacks a scope this command needs (update needs youtube.force-ssl). "
                "Re-run `auth` locally, then `export-env`, and update the cloud secrets.")
            sys.exit(2)
        if "quotaExceeded" in str(e) or "uploadLimitExceeded" in str(e):
            log("Daily upload quota/limit hit; try again tomorrow or request more quota.")
        sys.exit(1)


if __name__ == "__main__":
    main()

# youtube-uploader

Upload videos with `uv run yt_upload.py upload <file> --title ... [flags]` (see README.md for flags). Run `--help` if unsure.

- Default privacy is `private`. Only use `--privacy public` or `--publish-at` when the user asked for the video to go public / be scheduled.
- Pass `--synthetic` when the video contains realistic AI-generated or altered people, places or events.
- Everything is automated: never hand the user a manual step (picking a cover, setting a thumbnail, flipping visibility in Studio). Thumbnails, including Shorts covers, go through `--thumbnail` on upload or `set-thumbnail <video_id> <image>` afterwards; the script waits for processing itself. If something truly can't be automated, report it as a limitation of this tool so it can be fixed here.
- Change an existing video (title, schedule, pull a scheduled one) with `update <video_id> [--title ...] [--publish-at ...|--unschedule]`.
- Parse the JSON line on stdout for the video URL; report `url` and `studio` back to the user.
- Exit code 2 means auth is missing/expired: locally the user must run `uv run yt_upload.py auth`; in cloud the `YT_CLIENT_ID`/`YT_CLIENT_SECRET`/`YT_REFRESH_TOKEN` env vars are missing or stale. Don't try to work around it.
- Never print, commit or echo `token.json`, `client_secret.json` or the `YT_*` env vars.
- Quota: 100 uploads/day. Don't retry a `quotaExceeded`/`uploadLimitExceeded` error.

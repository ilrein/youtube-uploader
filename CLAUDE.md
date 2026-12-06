# youtube-uploader

Upload videos with `uv run yt_upload.py upload <file> --title ... [flags]` (see README.md for flags). Run `--help` if unsure.

- Default privacy is `private`. Only use `--privacy public` or `--publish-at` when the user asked for the video to go public / be scheduled.
- Pass `--synthetic` when the video contains realistic AI-generated or altered people, places or events.
- Parse the JSON line on stdout for the video URL; report `url` and `studio` back to the user.
- Exit code 2 means auth is missing/expired: locally the user must run `uv run yt_upload.py auth`; in cloud the `YT_CLIENT_ID`/`YT_CLIENT_SECRET`/`YT_REFRESH_TOKEN` env vars are missing or stale. Don't try to work around it.
- Never print, commit or echo `token.json`, `client_secret.json` or the `YT_*` env vars.
- Quota: 100 uploads/day. Don't retry a `quotaExceeded`/`uploadLimitExceeded` error.

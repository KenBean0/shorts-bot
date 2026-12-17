#!/usr/bin/env python3
"""Render + upload Shorts. Run by .github/workflows/publish.yml.

Normal mode: every script in scripts/queue/ is rendered, uploaded (scheduled at its
"publish_at", or right away if that time has passed), moved to scripts/posted/ and
logged in posted.jsonl.

Test mode:  python pipeline.py --script scripts/example.json --privacy private
renders and uploads just that script, without moving or logging anything.

The YouTube login is checked first, so missing or wrong secrets fail in seconds,
before any rendering.
"""
import argparse, datetime as dt, glob, json, os, shutil, sys

ROOT = os.path.dirname(os.path.abspath(__file__))

def check_login():
    missing = [k for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN") if not os.environ.get(k)]
    if missing:
        sys.exit(f"Missing GitHub secrets: {', '.join(missing)}. See README 'One-time setup'.")
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    c = Credentials(None, refresh_token=os.environ["YT_REFRESH_TOKEN"], client_id=os.environ["YT_CLIENT_ID"],
                    client_secret=os.environ["YT_CLIENT_SECRET"], token_uri="https://oauth2.googleapis.com/token",
                    scopes=["https://www.googleapis.com/auth/youtube.upload"])
    try:
        c.refresh(Request())
    except Exception as e:
        sys.exit(f"YouTube login failed ({e}). Re-run get_token.py and update the secrets.")
    print("YouTube login OK", flush=True)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--script", help="test mode: render and upload only this script")
    ap.add_argument("--privacy", default=None, help="public|unlisted|private (test mode default: private)")
    a = ap.parse_args()
    check_login()
    from render import render
    from upload import upload

    if a.script:
        os.environ["YT_PRIVACY"] = a.privacy or "private"
        render(a.script)
        upload(a.script, None)
        return

    failed = False
    for path in sorted(glob.glob(os.path.join(ROOT, "scripts/queue/*.json"))):
        sc = json.load(open(path))
        try:
            render(path)
            pa = sc.get("publish_at")
            if pa and dt.datetime.fromisoformat(pa.replace("Z", "+00:00")) <= dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=20):
                pa = None
            yt = upload(path, pa)
            with open(os.path.join(ROOT, "posted.jsonl"), "a") as f:
                f.write(json.dumps({"id": sc["id"], "title": sc["title"], "youtube_id": yt, "publish_at": pa,
                                    "uploaded": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}) + "\n")
            shutil.move(path, os.path.join(ROOT, "scripts/posted", os.path.basename(path)))
        except Exception as e:
            failed = True
            print(f"FAILED {path}: {e!r}", file=sys.stderr)
    sys.exit(1 if failed else 0)

if __name__ == "__main__":
    main()

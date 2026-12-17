#!/usr/bin/env python3
"""Upload a rendered Short to YouTube, optionally scheduled.

Usage: python3 upload.py scripts/<id>.json [--publish-at 2026-12-18T15:00:00Z]

Needs env vars (stored as GitHub secrets, never in the repo):
  YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN   (made once with get_token.py)
"""
import argparse, json, os, sys
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

ROOT = os.path.dirname(os.path.abspath(__file__))

def youtube():
    creds = Credentials(None, refresh_token=os.environ["YT_REFRESH_TOKEN"],
                        client_id=os.environ["YT_CLIENT_ID"], client_secret=os.environ["YT_CLIENT_SECRET"],
                        token_uri="https://oauth2.googleapis.com/token",
                        scopes=["https://www.googleapis.com/auth/youtube.upload"])
    return build("youtube", "v3", credentials=creds, cache_discovery=False)

def upload(script_path, publish_at=None):
    sc = json.load(open(script_path))
    video = os.path.join(ROOT, "out", sc["id"], "short.mp4")
    title = sc["title"][:100]
    desc = sc.get("description", "")
    if "#shorts" not in (title + desc).lower():
        desc += "\n\n#shorts"
    status = {"selfDeclaredMadeForKids": False, "containsSyntheticMedia": True}
    if publish_at:
        status.update(privacyStatus="private", publishAt=publish_at)  # goes public at publishAt
    else:
        status["privacyStatus"] = os.environ.get("YT_PRIVACY", "public")
    body = {"snippet": {"title": title, "description": desc[:5000], "tags": sc.get("tags", [])[:30],
                        "categoryId": sc.get("category", "27")},  # 27 = Education
            "status": status}
    req = youtube().videos().insert(part="snippet,status", body=body,
                                    media_body=MediaFileUpload(video, chunksize=8 * 1024 * 1024, resumable=True))
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    print(json.dumps({"id": sc["id"], "youtube_id": resp["id"], "url": f"https://youtube.com/shorts/{resp['id']}",
                      "publish_at": publish_at}))
    return resp["id"]

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("script"); ap.add_argument("--publish-at")
    a = ap.parse_args(); upload(a.script, a.publish_at)

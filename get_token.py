#!/usr/bin/env python3
"""Run ONCE on your own computer to authorize the uploader.

1. pip install google-auth-oauthlib
2. Put the OAuth client file you downloaded from Google Cloud next to this script as client_secret.json
3. python3 get_token.py   -> a browser opens, sign in with the channel's Google account
It prints the three values to save as GitHub secrets.
"""
from google_auth_oauthlib.flow import InstalledAppFlow
flow = InstalledAppFlow.from_client_secrets_file(
    "client_secret.json", ["https://www.googleapis.com/auth/youtube.upload"])
c = flow.run_local_server(port=0, access_type="offline", prompt="consent")
print("\nSave these as GitHub repository secrets:\n")
print("YT_CLIENT_ID     =", c.client_id)
print("YT_CLIENT_SECRET =", c.client_secret)
print("YT_REFRESH_TOKEN =", c.refresh_token)

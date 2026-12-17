# shorts-bot

A faceless YouTube Shorts channel that runs itself: 3 Shorts a day, free voice, no stock footage.

## How it works
1. **Daily writer (Claude scheduled task).** Takes the next ideas from `ideas.md`, writes 3 scripts
   into `scripts/queue/` with publish times spread across the day, and pushes them.
2. **Publisher (GitHub Actions, `.github/workflows/publish.yml`).** On that push it renders each script
   (`render.py`: Kokoro voice, animated text scenes, word-by-word captions, generated music), uploads
   it with `upload.py` as a scheduled Short, moves it to `scripts/posted/`, and logs it in `posted.jsonl`.

## One-time setup
1. Google Cloud: create a project, enable **YouTube Data API v3**, set up the OAuth consent screen
   (External, add yourself as a test user, then publish it so the sign-in doesn't expire after 7 days),
   create an **OAuth client ID** of type *Desktop app*, and download it as `client_secret.json`.
2. On your computer: `pip install google-auth-oauthlib && python3 get_token.py`, and sign in with the channel's account.
3. In this GitHub repo: Settings → Secrets and variables → Actions, add `YT_CLIENT_ID`,
   `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN`.
4. Apply for the YouTube API audit (https://support.google.com/youtube/contact/yt_api_form).
   Until it passes, API uploads are locked to private.

## Script rules (for the daily writer)
- Format: see `scripts/example.json`. Visual types: `headline` (text + sub), `number` (counts up to `to`),
  `list` (title + up to 4 items). Add `"publish_at": "YYYY-MM-DDTHH:MM:00Z"`.
- 25–45 seconds of narration: about 6–8 scenes of 1–2 short sentences each.
- Scene 1 is the hook: a surprising claim in under 2 seconds, no intro or greeting.
- Every video must teach or show something specific and true. Check facts, don't invent numbers.
- Headlines are 1–4 words. Last scene ends with a short call to action.
- Never reuse a topic that is already in `scripts/posted/`.
- Title under 70 characters plus `#shorts`, description of 2–3 sentences plus 3–5 hashtags.

## Make one by hand
    python3 render.py scripts/example.json   # -> out/<id>/short.mp4

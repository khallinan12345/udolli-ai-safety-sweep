# UDOLLI AI-Safety Sweep

A scheduled GitHub Actions job that researches what changed in AI safety over
the past week, writes a report, emails it to you, and commits it to this repo
so you build up a dated log over time. Built for the UDOLLI seminar "The AI
Scare: How Real? Can We Stop It?" (February 2027), but the only seminar-specific
content lives in `prompt.md` -- edit that file to repurpose this for anything
else.

## How it works

1. `sweep.py` reads `prompt.md` (the research brief) and `state.json` (what's
   already been reported), and sends both, plus today's real date, to the
   Anthropic API with the web search tool turned on.
2. The model researches and writes a report. Every URL it cites gets checked
   (HEAD, falling back to GET) before the report is written; a link that
   doesn't resolve gets flagged inline rather than silently included.
3. The report is written to `reports/<date>.md`, emailed via Resend, and
   `state.json` is updated with that week's new items so next week's run
   doesn't repeat them unless something changed.
4. The report and updated `state.json` are committed and pushed back to this
   repo.

If anything fails -- the Anthropic call, the Resend send, a bad model
response, or the git push -- the job exits non-zero and the Actions run shows
red, which triggers GitHub's own failure notification. Nothing is swallowed.

## One-time setup

### 1. Add three repository secrets

Go to this repo's **Settings → Secrets and variables → Actions → New repository
secret**, and add:

| Secret name | Value |
|---|---|
| `ANTHROPIC_API_KEY` | Your Anthropic API key |
| `RESEND_API_KEY` | Your Resend API key |
| `REPORT_TO_EMAIL` | The email address the report should go to |

You can also set these from a terminal with the GitHub CLI, if you'd rather
not use the web UI (run these yourself -- don't paste real key values into a
chat with an AI assistant):

```bash
gh secret set ANTHROPIC_API_KEY --repo khallinan12345/udolli-ai-safety-sweep
gh secret set RESEND_API_KEY --repo khallinan12345/udolli-ai-safety-sweep
gh secret set REPORT_TO_EMAIL --repo khallinan12345/udolli-ai-safety-sweep
```

Each command will prompt you to paste the value (or pipe it in), and it never
gets echoed to the terminal or logged.

`REPORT_TO_EMAIL` is not hardcoded anywhere in the code on purpose -- it's
yours to set, and you can repoint this at a different address any time by
updating that one secret.

### 2. Email sending

This uses [Resend](https://resend.com) with its shared `onboarding@resend.dev`
sender, which works immediately with no domain setup. Sign up for a free
Resend account, create an API key, and use that as `RESEND_API_KEY`. If you
later want the email to come from your own domain, verify a domain in Resend
and change the `from` address in `sweep.py`'s `send_email` function.

Gmail/OAuth was deliberately not used here -- that's not practical to run
unattended in CI.

### 3. GitHub Actions permissions

Nothing to do here -- the workflow already requests `contents: write` and uses
the automatically-provided `GITHUB_TOKEN`, not a personal access token, to push
the report and `state.json` back to the repo.

## Running it by hand

From the **Actions** tab: open "Weekly AI-safety sweep" → **Run workflow**.

Or from the command line:

```bash
gh workflow run sweep.yml --repo khallinan12345/udolli-ai-safety-sweep
```

Then watch it:

```bash
gh run watch --repo khallinan12345/udolli-ai-safety-sweep
```

## Editing the research brief

Edit `prompt.md`. It's plain text, loaded fresh by the script every run --
you never need to touch `sweep.py` to change what it looks for, how it labels
findings, or what the report looks like. The only things `sweep.py` appends
around your brief are mechanical: today's date, the list of already-reported
items, a formatting rule (write links as markdown links), and a request for a
machine-readable list of this week's items for tracking -- that tracking block
is stripped out before the report is saved or emailed, so you'll never see it.

## Changing the schedule

Edit the `cron` line in `.github/workflows/sweep.yml`. GitHub Actions cron is
UTC only and has no timezone or daylight-saving support -- see the comment
above that line for how the current time was chosen and how it drifts by an
hour across daylight saving.

## Keeping the schedule alive

GitHub automatically disables scheduled workflows on a repository after 60
days with no activity. Because this job commits a report (and pushes) every
time it runs, a working weekly schedule keeps itself alive. If you ever stop
running it for more than ~2 months, you'll need to manually re-enable the
workflow from the Actions tab.

## Local testing

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export ANTHROPIC_API_KEY=...
export RESEND_API_KEY=...
export REPORT_TO_EMAIL=...
python sweep.py
```

This will make real API calls and send a real email -- there's no dry-run
mode, by design, since the whole point is to verify the actual pipeline.

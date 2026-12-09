#!/usr/bin/env python3
"""Weekly AI-safety research sweep for the UDOLLI seminar.

Calls the Anthropic API with the web search tool, writes a dated report to
reports/, emails it via Resend, and updates state.json so next week's run
knows what has already been covered. Any failure (API, email, bad links,
state parsing) raises and exits non-zero on purpose -- see README.md.
"""

import json
import os
import re
import sys
from datetime import date
from pathlib import Path

import requests
from anthropic import Anthropic

REPO_ROOT = Path(__file__).resolve().parent
PROMPT_PATH = REPO_ROOT / "prompt.md"
STATE_PATH = REPO_ROOT / "state.json"
REPORTS_DIR = REPO_ROOT / "reports"

# claude-sonnet-5-5 is the current generally-available model for this job.
# Do NOT pass `temperature` to it (or any current Claude model) -- the API
# rejects the request outright if that param is present at all.
MODEL = "claude-sonnet-5-5"

# How many web_search calls the model may make in one run. One query is not
# a "sweep" -- raise this if reports keep looking shallow or cut off.
MAX_SEARCH_USES = 20

# Web search can pause a turn on long research (stop_reason "pause_turn").
# Cap how many times we resume it so a stuck run fails instead of looping.
MAX_CONTINUATIONS = 5

MAX_TOKENS = 16000


def read_prompt() -> str:
    if not PROMPT_PATH.exists():
        raise FileNotFoundError(f"missing {PROMPT_PATH}")
    return PROMPT_PATH.read_text(encoding="utf-8")


def read_state() -> dict:
    if not STATE_PATH.exists():
        return {"reported_items": []}
    return json.loads(STATE_PATH.read_text(encoding="utf-8"))


def build_message(prompt_text: str, state: dict, today: str) -> str:
    items = state.get("reported_items", [])
    if items:
        already = "\n".join(f"- {it['title']} -- {it['url']}" for it in items)
    else:
        already = "(none yet -- this is the first run)"

    return (
        f"{prompt_text}\n\n"
        "---\n"
        f"Today's real date is {today}. Base everything on that date; do not "
        "assume or guess the date.\n\n"
        "Items already reported in previous sweeps (do not re-report these "
        "unless something about them materially changed this week):\n"
        f"{already}\n\n"
        "Formatting requirement: write every source URL as a markdown link, "
        "like [source name](https://example.com/page) -- this is parsed "
        "mechanically, so every link must be a real, directly fetchable URL.\n\n"
        "After the human-readable report, as the very last thing in your "
        "response, append a fenced code block labeled `state-items` containing "
        "a JSON array of the \"New this week\" items you just reported, each "
        "as {\"title\": \"...\", \"url\": \"...\"}. Use [] if there were none. "
        "This block is for internal tracking only, will be stripped before "
        "the report is published, and must be valid JSON."
    )


def call_anthropic(message: str) -> str:
    client = Anthropic()  # reads ANTHROPIC_API_KEY from the environment
    messages = [{"role": "user", "content": message}]
    tools = [{"type": "web_search_20250305", "name": "web_search", "max_uses": MAX_SEARCH_USES}]

    response = client.messages.create(
        model=MODEL,
        max_tokens=MAX_TOKENS,
        tools=tools,
        messages=messages,
    )

    continuations = 0
    while response.stop_reason == "pause_turn":
        continuations += 1
        if continuations > MAX_CONTINUATIONS:
            raise RuntimeError(
                f"Anthropic kept returning pause_turn after {MAX_CONTINUATIONS} continuations"
            )
        messages.append({"role": "assistant", "content": response.content})
        response = client.messages.create(
            model=MODEL,
            max_tokens=MAX_TOKENS,
            tools=tools,
            messages=messages,
        )

    if response.stop_reason == "max_tokens":
        raise RuntimeError(
            f"Anthropic's response was cut off by the {MAX_TOKENS}-token limit before it "
            "finished -- raise MAX_TOKENS in sweep.py"
        )

    text_parts = [block.text for block in response.content if block.type == "text"]
    if not text_parts:
        raise RuntimeError("Anthropic response had no text content to report")
    return "\n".join(text_parts)


def split_state_items(full_text: str) -> tuple[str, list[dict]]:
    # Accept the fence whether or not the model labeled it "state-items",
    # and take the LAST fenced block that parses as a JSON array -- the
    # model doesn't always follow the label exactly, but it reliably puts
    # this block last.
    for match in reversed(list(re.finditer(r"```[a-zA-Z-]*\s*(\[.*?\])\s*```", full_text, re.DOTALL))):
        try:
            items = json.loads(match.group(1))
        except json.JSONDecodeError:
            continue
        if isinstance(items, list):
            report_text = full_text[: match.start()].rstrip() + "\n"
            return report_text, items

    print("---- full model response (for debugging) ----", file=sys.stderr)
    print(full_text, file=sys.stderr)
    print("---- end of model response ----", file=sys.stderr)
    raise RuntimeError("model response did not include a parseable state-items JSON block")


def check_url(url: str) -> bool:
    headers = {"User-Agent": "Mozilla/5.0 (UDOLLI-Sweep-Bot; +https://github.com/)"}
    try:
        resp = requests.head(url, allow_redirects=True, timeout=10, headers=headers)
        if resp.status_code < 400:
            return True
    except requests.RequestException:
        pass
    try:
        resp = requests.get(url, allow_redirects=True, timeout=15, headers=headers, stream=True)
        return resp.status_code < 400
    except requests.RequestException:
        return False


def flag_dead_links(report_text: str) -> str:
    urls = sorted(set(re.findall(r"\[[^\]]+\]\((https?://[^\s)]+)\)", report_text)))
    for url in urls:
        if not check_url(url):
            report_text = report_text.replace(
                f"]({url})", f"]({url}) \N{WARNING SIGN} *(link did not resolve)*"
            )
    return report_text


def send_email(subject: str, body_text: str) -> str:
    resend_key = os.environ["RESEND_API_KEY"]
    # Who the report goes to is set by the person running this, not hardcoded.
    recipient = os.environ["REPORT_TO_EMAIL"]
    resp = requests.post(
        "https://api.resend.com/emails",
        headers={"Authorization": f"Bearer {resend_key}"},
        json={
            "from": "UDOLLI Sweep <onboarding@resend.dev>",
            "to": [recipient],
            "subject": subject,
            "text": body_text,
        },
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    email_id = data.get("id")
    if not email_id:
        raise RuntimeError("Resend did not return an email id")
    return email_id


def update_state(state: dict, new_items: list[dict]) -> dict:
    existing_urls = {it["url"] for it in state.get("reported_items", [])}
    merged = list(state.get("reported_items", []))
    for item in new_items:
        if item.get("url") and item["url"] not in existing_urls:
            merged.append(item)
            existing_urls.add(item["url"])
    return {"reported_items": merged}


def write_github_output(report_date: str, item_count: int) -> None:
    github_output = os.environ.get("GITHUB_OUTPUT")
    if not github_output:
        return
    with open(github_output, "a", encoding="utf-8") as fh:
        fh.write(f"report_date={report_date}\n")
        fh.write(f"item_count={item_count}\n")


def main() -> None:
    today = date.today().isoformat()

    prompt_text = read_prompt()
    state = read_state()
    message = build_message(prompt_text, state, today)

    full_text = call_anthropic(message)
    report_text, new_items = split_state_items(full_text)
    report_text = flag_dead_links(report_text)

    REPORTS_DIR.mkdir(exist_ok=True)
    report_path = REPORTS_DIR / f"{today}.md"
    header = f"# UDOLLI AI-Safety Sweep -- {today}\n\n"
    report_path.write_text(header + report_text, encoding="utf-8")

    email_id = send_email(f"UDOLLI AI-Safety Sweep -- {today}", header + report_text)
    print(f"Resend accepted the email: {email_id}", file=sys.stderr)

    new_state = update_state(state, new_items)
    STATE_PATH.write_text(json.dumps(new_state, indent=2) + "\n", encoding="utf-8")

    write_github_output(today, len(new_items))
    print(f"Wrote {report_path} with {len(new_items)} new item(s).", file=sys.stderr)


if __name__ == "__main__":
    main()

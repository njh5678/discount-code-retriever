"""
Coupon Puller Agent (multi-store, structured output)
----------------------------------------------------
Give it one or more websites. For each, the agent searches the web, reads
coupon pages, and saves what it found to coupons.csv.

Setup:
    pip install anthropic requests
    export ANTHROPIC_API_KEY="your-key-here"

Run:
    python coupon_puller.py nike.com bestbuy.com "home depot"
"""

import csv
import re
import sys

import anthropic
import requests

client = anthropic.Anthropic()
MODEL = "claude-sonnet-5-5"
MAX_STEPS = 12          # hard cap per store
OUTPUT_CSV = "coupons.csv"

SYSTEM = """You are a coupon researcher. For the given store:

1. Search the web for current promo codes and offers.
2. Open the most promising pages with fetch_page and read the actual codes.
3. Call save_coupons exactly ONCE with everything you found (an empty list is
   fine if you found nothing).

Rules:
- Only save codes you actually saw on a page you fetched. NEVER invent or guess.
- source_url must be the page where you saw the code.
- confidence: high = from the store's own site or clearly dated and recent;
  medium = recent-looking coupon site; low = undated, old, or user-submitted.
- Include non-code offers (newsletter signup, student discount) with code
  set to "NO CODE NEEDED" and a description of how to get it.
- After saving, reply with a one-line summary."""

tools = [
    {"type": "web_search_20250305", "name": "web_search", "max_uses": 5},
    {
        "name": "fetch_page",
        "description": "Download a web page and return its visible text so you can read the codes on it.",
        "input_schema": {
            "type": "object",
            "properties": {"url": {"type": "string", "description": "Full http(s) URL"}},
            "required": ["url"],
        },
    },
    {
        "name": "save_coupons",
        "description": "Save the coupons found for the store. Call once, when finished researching.",
        "input_schema": {
            "type": "object",
            "properties": {
                "coupons": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "code": {"type": "string"},
                            "description": {"type": "string", "description": "What the code gives, plus any minimum spend or restrictions"},
                            "source_url": {"type": "string"},
                            "expires": {"type": "string", "description": "Expiry or last-verified date if the page shows one, else 'unknown'"},
                            "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                        },
                        "required": ["code", "description", "source_url", "confidence"],
                    },
                }
            },
            "required": ["coupons"],
        },
    },
]


def fetch_page(url: str, pages_seen: dict) -> str:
    if not url.startswith(("http://", "https://")):
        return "Error: URL must start with http:// or https://"
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": "Mozilla/5.0 (coupon-agent learning project)"},
            timeout=15,
        )
        resp.raise_for_status()
    except requests.RequestException as e:
        return f"Error fetching page: {e}"

    html = re.sub(r"(?is)<(script|style|noscript).*?</\1>", " ", resp.text)
    text = re.sub(r"(?s)<[^>]+>", " ", html)
    text = re.sub(r"\s+", " ", text).strip()
    pages_seen[url] = text  # remember it so we can cross-check saved codes later
    return text[:8000]


def save_coupons(store: str, coupons: list, pages_seen: dict, collected: list) -> str:
    """Store results, plus a guardrail: check each code really appears on its source page."""
    for c in coupons:
        page_text = pages_seen.get(c["source_url"], "")
        is_real_code = c["code"] != "NO CODE NEEDED"
        found_on_page = c["code"].lower() in page_text.lower() if is_real_code else True
        collected.append(
            {
                "store": store,
                "code": c["code"],
                "description": c["description"],
                "expires": c.get("expires", "unknown"),
                "confidence": c["confidence"],
                "seen_on_source_page": "yes" if found_on_page else "NO - double check",
                "source_url": c["source_url"],
            }
        )
    return f"Saved {len(coupons)} coupons."


def run_agent(store: str, collected: list) -> str:
    pages_seen: dict = {}
    messages = [{"role": "user", "content": f"Find current coupons for: {store}"}]

    for step in range(MAX_STEPS):
        response = client.messages.create(
            model=MODEL, max_tokens=2048, system=SYSTEM, tools=tools, messages=messages
        )
        messages.append({"role": "assistant", "content": response.content})

        if response.stop_reason == "pause_turn":  # long server-side search; keep going
            continue
        if response.stop_reason != "tool_use":
            return "".join(b.text for b in response.content if b.type == "text")

        results = []
        for block in response.content:
            if block.type != "tool_use":
                continue
            if block.name == "fetch_page":
                print(f"  reading {block.input['url']}")
                output = fetch_page(block.input["url"], pages_seen)
            elif block.name == "save_coupons":
                output = save_coupons(store, block.input["coupons"], pages_seen, collected)
            else:
                output = f"Unknown tool: {block.name}"
            results.append({"type": "tool_result", "tool_use_id": block.id, "content": output})
        messages.append({"role": "user", "content": results})

    return "Stopped: hit the step limit."


def write_csv(rows: list) -> None:
    fields = ["store", "code", "description", "expires", "confidence", "seen_on_source_page", "source_url"]
    with open(OUTPUT_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    stores = sys.argv[1:] or [input("Which store? ")]
    collected: list = []
    for store in stores:
        print(f"\n=== {store} ===")
        print(run_agent(store, collected))
    write_csv(collected)
    print(f"\nDone. {len(collected)} coupons saved to {OUTPUT_CSV}")
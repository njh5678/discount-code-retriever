"""Find publicly listed coupon codes without using a paid AI API."""

import base64
import csv
import json
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, HTTPServer
import os
import re
import sys
import webbrowser
from urllib.parse import parse_qs, unquote, urljoin, urlparse

import requests

OUTPUT_CSV = "coupons.csv"
MAX_SEARCH_RESULTS = 5
MAX_COUPONS_PER_STORE = 20
SEARCH_URL = "https://www.bing.com/search"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
}

CODE_PATTERNS = (
    re.compile(
        r"(?i:\b(?:promo(?:tional)?|coupon|discount)\s+code\s*"
        r"(?:(?:is)\s+|[:=-]\s*))"
        r"([A-Z0-9][A-Z0-9_-]{2,19})\b",
    ),
    re.compile(
        r"(?i:\buse\s+(?:the\s+)?code\s+(?:is\s+)?)"
        r"([A-Z0-9][A-Z0-9_-]{2,19})\b",
    ),
    re.compile(
        r"(?i:\b\d{1,3}%\s+off\s+)"
        r"([A-Z0-9][A-Z0-9_-]{2,19})\b",
    ),
)
NON_CODE_WORDS = {
    "a", "an", "and", "applied", "are", "at", "before", "by", "code",
    "coupon", "during", "enter", "entered", "for", "from", "if", "in",
    "is", "it", "nike", "off", "on", "or", "the", "this", "to", "use",
    "used", "when", "with", "your",
}


class PageParser(HTMLParser):
    """Extract visible page text and search-result links."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.text_parts: list[str] = []
        self.result_links: list[str] = []
        self._hidden_depth = 0
        self._bing_result_depth = 0
        self._in_result_heading = False
        self._anchor_href: str | None = None
        self._anchor_is_result = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        classes = (attributes.get("class") or "").split()
        if tag in {"script", "style", "noscript"}:
            self._hidden_depth += 1
        if tag == "li" and "b_algo" in classes:
            self._bing_result_depth += 1
        if tag == "h2" and self._bing_result_depth:
            self._in_result_heading = True
        if tag == "a":
            self._anchor_href = attributes.get("href")
            self._anchor_is_result = (
                "result__a" in classes
                or (self._bing_result_depth > 0 and self._in_result_heading)
            )

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "noscript"} and self._hidden_depth:
            self._hidden_depth -= 1
        if tag == "h2":
            self._in_result_heading = False
        if tag == "a":
            if self._anchor_is_result and self._anchor_href:
                self.result_links.append(self._anchor_href)
            self._anchor_href = None
            self._anchor_is_result = False
        if tag == "li" and self._bing_result_depth:
            self._bing_result_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._hidden_depth:
            return
        text = data.strip()
        if text:
            self.text_parts.append(text)

    def text(self) -> str:
        return re.sub(r"\s+", " ", " ".join(self.text_parts)).strip()


def parse_search_result_url(href: str) -> str | None:
    """Resolve search-engine redirect links to their destination."""
    absolute_url = urljoin(SEARCH_URL, href)
    parsed = urlparse(absolute_url)
    if parsed.hostname and parsed.hostname.endswith("bing.com"):
        encoded_destination = parse_qs(parsed.query).get("u", [""])[0]
        if encoded_destination.startswith("a1"):
            encoded_destination = encoded_destination[2:]
            encoded_destination += "=" * (-len(encoded_destination) % 4)
            try:
                absolute_url = base64.urlsafe_b64decode(
                    encoded_destination
                ).decode("utf-8")
            except (ValueError, UnicodeDecodeError):
                return None

    parsed = urlparse(absolute_url)
    if parsed.hostname and parsed.hostname.endswith("duckduckgo.com"):
        destination = parse_qs(parsed.query).get("uddg", [None])[0]
        if destination:
            absolute_url = unquote(destination)

    parsed = urlparse(absolute_url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    if parsed.hostname.endswith("duckduckgo.com"):
        return None
    return absolute_url


def search_pages(store: str, session: requests.Session) -> list[str]:
    links: list[str] = []
    queries = (
        f"site:retailmenot.com {store} coupon codes",
        f"{store} coupon codes promo codes",
    )
    for query in queries:
        response = session.get(
            SEARCH_URL,
            params={"q": query},
            headers=HEADERS,
            timeout=20,
        )
        response.raise_for_status()
        parser = PageParser()
        parser.feed(response.text)
        for href in parser.result_links:
            result_url = parse_search_result_url(href)
            if result_url and result_url not in links:
                links.append(result_url)
            if len(links) >= MAX_SEARCH_RESULTS:
                return links
    return links


def fetch_page(url: str, session: requests.Session) -> tuple[str, str]:
    response = session.get(url, headers=HEADERS, timeout=20)
    response.raise_for_status()
    parser = PageParser()
    parser.feed(response.text)
    return response.url, parser.text()


def extract_coupons(store: str, url: str, text: str) -> list[dict[str, str]]:
    coupons = []
    seen_codes: set[str] = set()
    for pattern in CODE_PATTERNS:
        for match in pattern.finditer(text):
            code = match.group(1).strip(".,:;)")
            if code.casefold() in NON_CODE_WORDS:
                continue
            normalized = code.casefold()
            if normalized in seen_codes:
                continue
            seen_codes.add(normalized)
            start = max(0, match.start() - 120)
            end = min(len(text), match.end() + 180)
            snippet = text[start:end].strip()
            coupons.append(
                {
                    "store": store,
                    "code": code,
                    "description": snippet,
                    "expires": "unknown",
                    "confidence": "low",
                    "seen_on_source_page": "yes",
                    "source_url": url,
                }
            )
            if len(coupons) >= MAX_COUPONS_PER_STORE:
                return coupons
    return coupons


def run_search(store: str, session: requests.Session) -> list[dict[str, str]]:
    print(f"Searching public results for {store}...")
    urls = search_pages(store, session)
    if not urls:
        print("  No search results found.")
        return []

    collected: list[dict[str, str]] = []
    for url in urls:
        print(f"  reading {url}")
        try:
            final_url, text = fetch_page(url, session)
        except requests.RequestException as error:
            print(f"  could not read page: {error}")
            continue
        collected.extend(extract_coupons(store, final_url, text))
        if len(collected) >= MAX_COUPONS_PER_STORE:
            break
    return collected[:MAX_COUPONS_PER_STORE]


def write_csv(rows: list[dict[str, str]]) -> None:
    fields = [
        "store",
        "code",
        "description",
        "expires",
        "confidence",
        "seen_on_source_page",
        "source_url",
    ]
    with open(OUTPUT_CSV, "w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


WEB_PAGE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Discount Code Retriever</title>
  <style>
    :root { color-scheme: light; font-family: system-ui, sans-serif; }
    body { max-width: 760px; margin: 3rem auto; padding: 0 1rem; color: #172033; }
    h1 { margin-bottom: .4rem; }
    p { line-height: 1.5; }
    form { display: flex; gap: .6rem; margin: 1.5rem 0; }
    input { flex: 1; min-width: 0; padding: .8rem; font: inherit; }
    button { padding: .8rem 1rem; border: 0; border-radius: .35rem; background: #185adb; color: white; font: inherit; cursor: pointer; }
    button:disabled { opacity: .6; cursor: wait; }
    .card { border: 1px solid #d5dbea; border-radius: .5rem; padding: 1rem; margin: .8rem 0; }
    .code { font: 700 1.3rem ui-monospace, monospace; }
    .copy { padding: .4rem .7rem; margin-left: .5rem; }
    .muted { color: #526078; font-size: .92rem; }
    #status { min-height: 1.5rem; }
    @media (max-width: 520px) { form { flex-direction: column; } }
  </style>
</head>
<body>
  <h1>Discount Code Retriever</h1>
  <p>Enter a store URL to search public coupon pages. Results are candidates;
     check the source page before using a code.</p>
  <form id="search-form">
    <input id="store-url" name="url" type="text" placeholder="https://example.com"
           autocomplete="url" required>
    <button id="search-button" type="submit">Find codes</button>
  </form>
  <p id="status" role="status" aria-live="polite"></p>
  <section id="results" aria-label="Coupon results"></section>
  <script>
    const form = document.getElementById("search-form");
    const button = document.getElementById("search-button");
    const status = document.getElementById("status");
    const results = document.getElementById("results");

    function addText(parent, tag, value, className) {
      const element = document.createElement(tag);
      element.textContent = value;
      if (className) element.className = className;
      parent.appendChild(element);
      return element;
    }

    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      button.disabled = true;
      results.replaceChildren();
      status.textContent = "Searching public coupon pages…";
      try {
        const response = await fetch("/api/search", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ url: document.getElementById("store-url").value })
        });
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || "Search failed.");
        if (!data.coupons.length) {
          status.textContent = `No code candidates found for ${data.store}.`;
          return;
        }
        status.textContent = `${data.coupons.length} candidate(s) for ${data.store}; verify before using.`;
        for (const coupon of data.coupons) {
          const card = document.createElement("article");
          card.className = "card";
          const code = addText(card, "span", coupon.code, "code");
          const copy = addText(card, "button", "Copy", "copy");
          copy.type = "button";
          copy.addEventListener("click", async () => {
            await navigator.clipboard.writeText(coupon.code);
            copy.textContent = "Copied";
          });
          addText(card, "p", coupon.description);
          addText(card, "p", `Expiry: ${coupon.expires} · Confidence: ${coupon.confidence}`, "muted");
          const source = document.createElement("a");
          source.href = coupon.source_url;
          source.target = "_blank";
          source.rel = "noopener noreferrer";
          source.textContent = "Check source page";
          card.appendChild(source);
          results.appendChild(card);
        }
      } catch (error) {
        status.textContent = error.message || "Search failed.";
      } finally {
        button.disabled = false;
      }
    });
  </script>
</body>
</html>
"""


def normalize_store_url(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("Enter a store URL or domain.")
    if "://" not in value:
        value = f"https://{value}"
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Enter a valid http:// or https:// website URL.")
    return parsed.hostname.removeprefix("www.").lower()


class CouponRequestHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path != "/":
            self.send_error(404)
            return
        body = WEB_PAGE.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        if self.path != "/api/search":
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 4096:
                raise ValueError("Invalid request size.")
            payload = json.loads(self.rfile.read(length))
            store = normalize_store_url(payload.get("url", ""))
        except (ValueError, json.JSONDecodeError, AttributeError) as error:
            self._send_json({"error": str(error)}, status=400)
            return

        try:
            with requests.Session() as session:
                coupons = run_search(store, session)
            write_csv(coupons)
        except (requests.RequestException, OSError) as error:
            self._send_json({"error": f"Could not complete the search: {error}"}, status=502)
            return
        self._send_json({"store": store, "coupons": coupons})

    def _send_json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        print(f"{self.address_string()} - {format % args}")


def run_web_app(open_browser: bool) -> None:
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "10000"))
    address = f"http://127.0.0.1:{port}"
    server = HTTPServer((host, port), CouponRequestHandler)
    print(f"Serving coupon app on {host}:{port} (press Ctrl+C to stop)")
    if open_browser:
        webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping coupon app.")
    finally:
        server.server_close()


def main() -> None:
    if sys.argv[1:] == ["--serve"]:
        run_web_app(open_browser=False)
        return
    if not sys.argv[1:]:
        run_web_app(open_browser=True)
        return

    stores = sys.argv[1:]
    with requests.Session() as session:
        collected: list[dict[str, str]] = []
        for store in stores:
            print(f"\n=== {store} ===")
            try:
                collected.extend(run_search(store, session))
            except requests.RequestException as error:
                print(f"Search failed for {store}: {error}")
    write_csv(collected)
    print(f"\nDone. {len(collected)} coupon codes saved to {OUTPUT_CSV}")
    print("Please verify codes and expiry dates on the linked pages.")


if __name__ == "__main__":
    main()

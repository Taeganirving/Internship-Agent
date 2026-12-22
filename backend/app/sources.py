"""Public job boards. No credentials or listing-page visits."""
import threading
import time
from email.utils import parsedate_to_datetime
import html
import json
import os
import re
from html.parser import HTMLParser

import httpx
from pydantic import HttpUrl

# verified live 2026-12-17
SOURCES = [
    dict(company="Smartsheet", provider="greenhouse", token="smartsheet", verified=True),
    dict(company="OfferUp", provider="greenhouse", token="offerup", verified=True),
    dict(company="Mercury", provider="greenhouse", token="mercury", verified=True),
    dict(company="Figma", provider="greenhouse", token="figma", verified=True),
    dict(company="Airtable", provider="greenhouse", token="airtable", verified=True),
    dict(company="Databricks", provider="greenhouse", token="databricks", verified=True),
    dict(company="Stripe", provider="greenhouse", token="stripe", verified=True),
    dict(company="Anduril", provider="greenhouse", token="andurilindustries", verified=True),
    dict(company="Relativity", provider="greenhouse", token="relativity", verified=True),
    dict(company="Vast", provider="greenhouse", token="vast", verified=True),
    dict(company="Pivotal", provider="lever", token="pivotal", verified=True),
    dict(company="Ramp", provider="ashby", token="ramp", verified=True),
    dict(company="Notion", provider="ashby", token="notion", verified=True),
    dict(company="Linear", provider="ashby", token="linear", verified=True),
    dict(company="OpenAI", provider="ashby", token="openai", verified=True),
    dict(company="Perplexity", provider="ashby", token="perplexity", verified=True),
    # Copy a row, check the ENDPOINTS URL for a 200 and matching employer
    # and jobs, then set verified=True. Unverified examples only:
    # dict(company="Example Air", provider="lever", token="exampleair", verified=False),
    # dict(company="Example Labs", provider="ashby", token="examplelabs", verified=False),
]
ENDPOINTS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true",
    "lever": "https://api.lever.co/v0/postings/{token}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{token}",
}
MAX_DESCRIPTION = 20000


def settings():
    timeout = float(os.getenv("DISCOVER_TIMEOUT_SECONDS", "20"))
    agent = os.getenv("DISCOVER_USER_AGENT", "ProjectSeattle/0.4 (personal job discovery)").strip()
    if not 0 < timeout <= 300 or not agent or not agent.isascii() or not agent.isprintable():
        raise ValueError("Invalid discovery HTTP settings")
    return dict(timeout=timeout, headers={"User-Agent": agent}, trust_env=False,
                follow_redirects=False)


class Page(HTMLParser):
    def __init__(self, markup):
        super().__init__()
        self.meta = {}
        self.parts = []
        self.tags = {}
        self.tag = ""
        self.hidden = []
        self.feed(markup)
        self.close()

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        style = re.sub(r"\s+", "", data.get("style") or "").lower()
        if (self.hidden or tag in {"script", "style", "template", "noscript"}
                or "hidden" in data or (data.get("aria-hidden") or "").lower() == "true"
                or re.search(r"display:none|visibility:hidden|opacity:0(?:;|$)|font-size:0", style)):
            if tag not in {"area", "base", "br", "col", "embed", "hr", "img", "input",
                           "link", "meta", "param", "source", "track", "wbr"}:
                self.hidden.append(tag)
            return
        if tag == "meta":
            key = data.get("property") or data.get("name") or ""
            self.meta[key.lower()] = (data.get("content") or "").strip()
        if tag in ("title", "h1"):
            self.tag = tag

    def handle_endtag(self, tag):
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.pop()
            return
        if self.tag == tag:
            self.tag = ""

    def handle_data(self, data):
        if self.hidden:
            return
        if self.tag:
            self.tags.setdefault(self.tag, []).append(data.strip())
        if self.tag != "title":
            self.parts.append(data.strip())

    def text(self):
        return " ".join(" ".join(self.parts).split())


def greenhouse(row):
    return (row["title"], row["location"]["name"],
            Page(html.unescape(row.get("content") or "")).text(), row["absolute_url"])


def lever(row):
    parts = [row.get("descriptionPlain") or Page(row.get("description") or "").text()]
    for section in row.get("lists") or []:
        parts.append(Page(section["content"]).text())
    parts.append(row.get("additionalPlain") or "")
    return row["text"], row["categories"]["location"], " ".join(parts), row["hostedUrl"]


def ashby(row):
    locations = [row["location"]] + [v["location"] for v in row.get("secondaryLocations") or []]
    description = row.get("descriptionPlain") or Page(row.get("descriptionHtml") or "").text()
    return row["title"], " / ".join(locations), description, row["jobUrl"]


ADAPTERS = {"greenhouse": greenhouse, "lever": lever, "ashby": ashby}


BOARD_LIMIT = 16 * 1024 * 1024
PACE = 0.25


class HostBackoff(Exception):
    pass


class BoardTooLarge(ValueError):
    pass


class HostGate:
    def __init__(self):
        self.lock = threading.Lock()
        self.next_request = self.cooldown = 0

    def read(self, url, remaining):
        with self.lock:
            now = time.monotonic()
            if now < self.cooldown:
                raise HostBackoff
            if self.next_request > now:
                time.sleep(self.next_request - now)
            options = settings()
            options["headers"]["Accept-Encoding"] = "identity"
            if remaining:
                options["timeout"] = min(options["timeout"], remaining())
            try:
                with httpx.Client(**options) as client, client.stream("GET", url) as response:
                    if response.status_code in (429, 503):
                        self.cooldown = time.monotonic() + retry_delay(response.headers.get("Retry-After", ""))
                    response.raise_for_status()
                    if response.status_code == 206 or "next" in response.links:
                        raise ValueError("Partial board")
                    if response.headers.get("content-encoding", "identity").lower() != "identity":
                        raise ValueError("Unexpected encoding")
                    data = bytearray()
                    for chunk in response.iter_bytes():
                        if remaining:
                            remaining()
                        if len(data) + len(chunk) > BOARD_LIMIT:
                            raise BoardTooLarge
                        data.extend(chunk)
                    return data
            finally:
                self.next_request = time.monotonic() + PACE


def retry_delay(value):
    value = value.strip()
    if value.isascii() and value.isdigit():
        return max(PACE, float(value))
    try:
        return max(PACE, parsedate_to_datetime(value).timestamp() - time.time())
    except (ValueError, TypeError, OverflowError, OSError):
        return 60


GATES = {httpx.URL(endpoint).host: HostGate() for endpoint in ENDPOINTS.values()}


def fetch(source, *, remaining=None):
    provider = source["provider"]
    if not re.fullmatch(r"[A-Za-z0-9_-]+", source["token"]):
        raise ValueError("Invalid token")
    url = ENDPOINTS[provider].format(**source)
    payload = json.loads(GATES[httpx.URL(url).host].read(url, remaining))
    rows = payload if provider == "lever" else payload["jobs"]
    if not isinstance(rows, list):
        raise ValueError("Invalid job list")
    if isinstance(payload, dict) and (
            payload.get("hasMore") or payload.get("next") or
            (payload.get("meta") or {}).get("total", len(rows)) != len(rows)):
        raise ValueError("Partial board")
    jobs = []
    for row in rows:
        if remaining:
            remaining()
        if provider == "ashby" and row.get("isListed") is False:
            continue
        title, location, description, link = ADAPTERS[provider](row)
        HttpUrl(link)
        # Reject malformed JSON strings before SQLite attempts UTF-8 encoding.
        for value in (title, location, description, link):
            value.encode("utf-8")
        if not title.strip():
            raise ValueError("Missing title")
        jobs.append(dict(company=source["company"], title=title.strip(), location=location.strip(),
                         description=description.strip()[:MAX_DESCRIPTION], url=link.strip()))
    return jobs

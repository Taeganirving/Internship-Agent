"""Single-page manual imports with DNS pinning and no redirects."""
import asyncio
import ipaddress
import re
import socket

import httpx
from pydantic import HttpUrl
from urllib.parse import parse_qsl, urljoin, urlsplit

from . import policy
from .sources import MAX_DESCRIPTION, Page, settings

PAGE_LIMIT = 1_000_000


class HandsOff(Exception):
    pass


class UnsafeURL(ValueError):
    pass


def url_warnings(value):
    try:
        url = urlsplit(value)
    except ValueError:
        return ["Check this invalid listing URL before use."]
    warnings = []
    if url.scheme == "http":
        warnings.append("HTTP is insecure. Use HTTPS for import and Apply.")
    if any(re.search(r"token|key|secret|auth|password|signature|session|credential|^sig$|^code$", key, re.I)
           or re.fullmatch(r"[a-zA-Z0-9_.~-]{32,}", val)
           for key, val in parse_qsl(url.query, keep_blank_values=True)):
        warnings.append("Possible access token in URL. Remove private parameters before sharing.")
    return warnings


def public_address(value):
    ip = ipaddress.ip_address(value)
    if ("%" in str(ip) or getattr(ip, "is_site_local", False) or not ip.is_global
            or ip.is_multicast or ip.is_reserved or ip.is_loopback
            or ip.is_link_local or getattr(ip, "ipv4_mapped", None)
            or getattr(ip, "sixtofour", None) or str(ip) == "168.63.129.16"):
        raise UnsafeURL
    return str(ip)


async def read_page(url, host, options):
    # Validate every answer, then connect by address to prevent a second DNS lookup.
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        answers = await asyncio.get_running_loop().getaddrinfo(host, url.port, type=socket.SOCK_STREAM)
        addresses = [public_address(answer[4][0]) for answer in answers]
    else:
        addresses = [public_address(literal)]
    if not addresses:
        raise OSError
    headers = {"Host": url.netloc.decode(), "Accept-Encoding": "identity"}
    async with httpx.AsyncClient(**options) as client:
        async with client.stream("GET", url.copy_with(host=addresses[0]), headers=headers,
                                 extensions={"sni_hostname": host}) as response:
            if response.is_redirect and response.headers.get("location"):
                site = policy.service(str(response.url.join(response.headers["location"])))
                if site:
                    raise HandsOff(site)
            response.raise_for_status()
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                raise ValueError
            body = bytearray()
            async for chunk in response.aiter_raw():
                if len(body) + len(chunk) > PAGE_LIMIT:
                    raise ValueError
                body.extend(chunk)
            return body.decode("utf-8", errors="replace")


class ListingPage(Page):
    def handle_starttag(self, tag, attrs):
        if tag in {"iframe", "frame", "embed", "object", "form"}:
            for key, value in attrs:
                if key in {"src", "data", "action"} and value:
                    site = policy.service(urljoin("https://example.org/", value))
                    if site and site != "invalid":
                        raise HandsOff(site)
        super().handle_starttag(tag, attrs)


def extract(markup):
    page = ListingPage(markup)
    meta = page.meta
    text = page.text()
    fields = dict(title=meta.get("og:title") or " ".join(page.tags.get("h1", []))
                  or " ".join(page.tags.get("title", [])),
                  company=meta.get("og:site_name") or meta.get("company"),
                  location=meta.get("job:location") or meta.get("location") or meta.get("geo.placename"),
                  description=meta.get("description") or meta.get("og:description") or text)
    for key in ("company", "location"):
        match = re.search(rf"\b{key}:\s*([^|•]{{1,100}}?)(?=\s+\w+:|[|•]|$)", text, re.I)
        if match and not fields[key]:
            fields[key] = match[1].strip()
    return {k: v for k, v in fields.items() if v}


async def prepare(fields):
    parsed = HttpUrl(fields["url"])
    host = parsed.host.strip("[]").rstrip(".").lower()
    if (parsed.scheme != "https" or "@" in urlsplit(fields["url"]).netloc or parsed.username or parsed.password or "%" in host or not host
            or host in {"metadata", "metadata.google.internal", "instance-data", "metadata.azure.internal"}
            or host == "localhost" or host.endswith((".localhost", ".internal", ".local"))):
        raise UnsafeURL
    source, status = "manual_url", "failed"
    extracted = {}
    site = policy.service(fields["url"])
    if site:
        source, status = "manual_" + site, "not_fetched_hands_off"
    else:
        options = settings()
        try:
            async with asyncio.timeout(options["timeout"]):
                markup = await read_page(httpx.URL(str(parsed)), host, options)
            extracted = extract(markup)
            if extracted:
                status = "extracted"
        except HandsOff as exc:
            source, status = "manual_" + str(exc), "not_fetched_hands_off"
        except UnsafeURL:
            raise
        except (OSError, httpx.HTTPError, httpx.InvalidURL, ValueError, AssertionError):
            pass
    job = dict(title="Untitled listing", company="Unknown company", location="", description="")
    job.update(extracted)
    job.update(fields)
    job["description"] = job["description"][:MAX_DESCRIPTION]
    return job, source, status

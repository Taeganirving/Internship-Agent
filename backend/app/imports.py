"""Single-page manual imports with DNS pinning and no redirects."""
import asyncio
import ipaddress
import re
import socket

import httpx
from pydantic import HttpUrl

from .sources import MAX_DESCRIPTION, Page, settings

PAGE_LIMIT = 1_000_000


class UnsafeURL(ValueError):
    pass


def public_address(value):
    ip = ipaddress.ip_address(value)
    if (not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_loopback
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
            response.raise_for_status()
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                raise ValueError
            body = bytearray()
            async for chunk in response.aiter_raw():
                if len(body) + len(chunk) > PAGE_LIMIT:
                    raise ValueError
                body.extend(chunk)
            return body.decode("utf-8", errors="replace")


def extract(markup):
    page = Page(markup)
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
    if (parsed.username or parsed.password or "%" in host or not host
            or host in {"metadata", "metadata.google.internal", "instance-data", "metadata.azure.internal"}
            or host == "localhost" or host.endswith((".localhost", ".internal", ".local"))):
        raise UnsafeURL
    source, status = "manual_url", "failed"
    extracted = {}
    for site in ("linkedin", "indeed"):
        if site in host.split(".")[:-1] or (site == "linkedin" and host in {"lnkd.in", "www.lnkd.in"}):
            source, status = "manual_" + site, "not_fetched_hands_off"
            break
    else:
        options = settings()
        try:
            async with asyncio.timeout(options["timeout"]):
                markup = await read_page(httpx.URL(str(parsed)), host, options)
            extracted = extract(markup)
            if extracted:
                status = "extracted"
        except UnsafeURL:
            raise
        except (OSError, httpx.HTTPError, httpx.InvalidURL, ValueError, AssertionError):
            pass
    job = dict(title="Untitled listing", company="Unknown company", location="", description="")
    job.update(extracted)
    job.update(fields)
    job["description"] = job["description"][:MAX_DESCRIPTION]
    return job, source, status

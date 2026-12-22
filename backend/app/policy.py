"""Offline classification shared by listings, imports and browser interception."""
from functools import lru_cache
import os
import re
from urllib.parse import unquote

from fastapi import HTTPException
from pydantic import HttpUrl, ValidationError

SHORT = {"bit.ly", "tinyurl.com", "t.co", "goo.gl", "ow.ly", "buff.ly", "is.gd",
         "rb.gy", "shorturl.at", "cutt.ly", "rebrand.ly", "tiny.cc", "linktr.ee",
         "short.io", "bl.ink", "s.id", "bitly.com", "dub.sh", "tiny.one", "short.link",
         "lnk.to", "shorturl.com", "bitly.is", "tinyurl.co", "short.gy", "v.gd"}
SHORT_URL = re.compile(r"(?:^|[^\w-])(?:" + "|".join(map(re.escape, SHORT)) + r")\b", re.I)


def service(url):
    try:
        host = HttpUrl(url).host.lower().rstrip(".")
    except ValidationError:
        return "invalid"
    labels = host.split(".")
    if "linkedin" in labels or "licdn" in labels or host in {"lnkd.in", "linked.in"} or host.endswith((".lnkd.in", ".linked.in")):
        return "linkedin"
    if (host == "indeedhi.re" or host.endswith(".indeedhi.re") or "indeed" in labels or "indeedcdn" in labels or "indeedapply" in labels
            or re.search(r"(^|\.)(indeedjobs|indeedemail|indeedassessments)\.(com|net|[a-z]{2}|co\.[a-z]{2})$", host)):
        return "indeed"
    if any(host == s or host.endswith("." + s) for s in SHORT):
        return "shortener"
    # Also reject recognizable embedded destinations in redirector URLs.
    for _ in range(4):
        decoded = unquote(url)
        if decoded == url:
            break
        url = decoded
    if re.search(r"(?i)(?:^|[^\w-])(?:linkedin\.|licdn\.|(?:lnkd|linked)\.in\b)", url):
        return "linkedin"
    if re.search(r"(?i)(?:^|[^\w-])(?:indeedhi\.re\b|indeed(?:cdn|apply)?\.|(?:indeedjobs|indeedemail|indeedassessments)\.(?:com|net|[a-z]{2})\b)", url):
        return "indeed"
    if SHORT_URL.search(url):
        return "shortener"
    return None


@lru_cache(maxsize=1)
def _suffix_list():
    from publicsuffixlist import PublicSuffixList
    return PublicSuffixList()


@lru_cache(maxsize=128)
def registrable(host):
    # HttpUrl supplies ASCII labels (including IDNA). Reject IPs and malformed DNS names.
    try:
        host = host.lower().rstrip(".")
        labels = host.split(".")
        if (len(host) <= 253 and not labels[-1].isdigit()
                and all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                        for label in labels)):
            domain = _suffix_list().privatesuffix(host)
            if domain:
                return domain
    except (ImportError, OSError, ValueError, AttributeError, TypeError):
        pass
    raise HTTPException(403, "Cannot verify registrable domain. Use the listing manually.")


def manual_host(host):
    return any(item and (host == item or host.endswith("." + item))
               for item in (s.strip().lower().rstrip(".") for s in
                            os.getenv("APPLY_MANUAL_DOMAINS", "").split(",")))


PROHIBITION = re.compile(
    r"\b(?:no\b|prohibit(?:s|ed)?|forbid(?:s|den)?|do not (?:use|allow|accept)|may not use|must not use|not permit)"
    r".{0,70}\b(?:bots?|automation|automated|autofill|auto-fill|ai tools?)\b|"
    r"\b(?:bots?|automation|automated (?:tools?|applications?|submissions?)|auto-?fill|ai tools?)"
    r".{0,70}\b(?:prohibited|forbidden|banned|not (?:allowed|accepted|permitted)|disqualified)\b|"
    r"\bmanual applications? only\b|\b(?:apply|complete (?:this|the) application) manually\b", re.I | re.S)

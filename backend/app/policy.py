"""Offline classification shared by listings, imports and browser interception."""
import ctypes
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


@lru_cache(maxsize=128)
def registrable(host):
    # Use the system's offline Public Suffix List including private suffixes.
    try:
        if os.name != "posix":
            raise OSError
        lib = ctypes.CDLL("libpsl.so.5")
        lib.psl_builtin.restype = ctypes.c_void_p
        lookup = lib.psl_registrable_domain
        lookup.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        lookup.restype = ctypes.c_char_p
        context = lib.psl_builtin()
        result = context and lookup(context, host.encode("ascii"))
        if result:
            return result.decode("ascii")
    except (OSError, AttributeError):
        # Portable fallback for common employer domains on desktop Windows.
        if re.fullmatch(r"[a-z0-9-]+\.(?:com|net|org|edu|co\.uk|com\.au)", host):
            return host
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

"""Single-worker browser boundary, resource limits and local audit events."""
import ipaddress
import json
import logging
import os
import re
import threading
import time
from collections import deque
from datetime import datetime, timezone
from urllib.parse import urlsplit

from fastapi import HTTPException

LOG = logging.getLogger("seattle.audit")
LOG.setLevel(logging.INFO)
if not LOG.handlers:
    LOG.addHandler(logging.StreamHandler())
LOG.propagate = False
# HTTP client INFO messages include full URLs.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)


def audit(event, *, provider=None, model=None, status=None, domain=None, categories=None):
    """Callers supply constant event/status/category labels only."""
    record = dict(event=event, time=datetime.now(timezone.utc).isoformat())
    if provider in {"greenhouse", "ashby", "lever", "rules", "gemini", "ollama"}:
        record["provider"] = provider
    if model and re.fullmatch(r"[a-zA-Z0-9_.:/-]{1,128}", model):
        record["model"] = model
    if status is not None:
        record["status"] = status
    if domain:
        record["domain"] = domain
    if categories is not None:
        record["categories"] = categories
    LOG.info(json.dumps(record))


LOCAL = {"localhost", "127.0.0.1", "::1"}


def trusted_hosts():
    hosts = {h.strip().lower() for h in os.getenv("APP_TRUSTED_HOSTS", "").split(",") if h.strip()}
    if any(h not in LOCAL and not re.fullmatch(r"(?:[a-z0-9][a-z0-9-]{0,62}\.){2,}ts\.net", h)
           for h in hosts):
        return None
    return LOCAL | hosts


def unsafe_config(server=None):
    if trusted_hosts() is None:
        return True
    if os.getenv("APP_ENV") == "development":
        return False
    if server:
        try:
            if not ipaddress.ip_address(server[0]).is_loopback:
                return True
        except ValueError:
            pass  # In-process ASGI transports may supply a DNS name.
    return (os.getenv("UVICORN_HOST", "127.0.0.1").lower() not in LOCAL
            or os.getenv("UVICORN_FORWARDED_ALLOW_IPS", "127.0.0.1") not in LOCAL
            or any(ip.strip() not in LOCAL for ip in os.getenv("FORWARDED_ALLOW_IPS", "127.0.0.1").split(","))
            or os.getenv("APP_COOKIE_SECURE", "true").lower() in ("0", "false"))


def browser_error(request):
    headers = request.headers
    if len(headers.getlist("host")) != 1:
        return "Invalid host"
    host = headers["host"].lower()
    peer = request.client.host if request.client else ""
    test = peer == "testclient" and host == "testserver"
    try:
        if not re.fullmatch(r"(?:[a-z0-9.-]+|\[::1\])(?::[0-9]{1,5})?", host):
            return "Invalid host"
        target = urlsplit(request.scope["scheme"] + "://" + host)
        if not test and target.hostname not in (trusted_hosts() or LOCAL):
            return "Untrusted host"
        production_login = (os.getenv("APP_ENV") != "development"
                            and request.method == "POST" and request.scope["path"] == "/login")
        if not test and target.scheme != "https" and (target.hostname not in LOCAL or production_login):
            return "HTTPS required"
        default = 443 if target.scheme == "https" else 80
        port = target.port
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            for name in ("origin", "referer"):
                for value in headers.getlist(name):
                    if (name == "origin" and value == "null" and not test
                            and target.scheme == "https" and port != 0
                            and headers.getlist("sec-fetch-site") == ["same-origin"]):
                        continue
                    source = urlsplit(value)
                    if (source.scheme != target.scheme or source.hostname != target.hostname
                            or source.username is not None or "\\" in value
                            or (source.port or default) != (port or default)
                            or source.port == 0 or port == 0
                            or (name == "origin" and (source.path or source.query or source.fragment))):
                        return "Same origin required"
    except ValueError:
        return "Invalid host or origin"


class ModelLimit:
    def __init__(self):
        self.calls = deque()
        self.lock = threading.Lock()

    def reserve(self):
        with self.lock:
            now = time.monotonic()
            while self.calls and self.calls[0] <= now - 60:
                self.calls.popleft()
            if len(self.calls) >= 20:
                raise HTTPException(429, "Analysis and draft limit reached. Retry in one minute.",
                                    headers={"Retry-After": "60"})
            self.calls.append(now)

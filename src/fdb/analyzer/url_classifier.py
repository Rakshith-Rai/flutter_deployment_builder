from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlparse


DEMO_RE = re.compile(r"(demo|sandbox)", re.IGNORECASE)
DEV_RE = re.compile(r"\b(dev|development)\b", re.IGNORECASE)
STAGING_RE = re.compile(r"\b(stage|staging|uat|qa|test)\b", re.IGNORECASE)


@dataclass(frozen=True)
class UrlClassification:
    environment_type: str
    url_kind: str
    host: str
    confidence: float


def classify_url(url: str, variable_name: Optional[str], file_hint: str) -> UrlClassification:
    try:
        parsed = urlparse(url)
    except ValueError:
        return UrlClassification(
            environment_type="unknown",
            url_kind=_classify_kind(url, variable_name),
            host="",
            confidence=0.2,
        )
    host = parsed.hostname or ""
    haystack = " ".join(part for part in [url, variable_name or "", file_hint] if part)

    if _is_local_host(host):
        environment = "local"
        confidence = 0.96
    elif DEMO_RE.search(haystack):
        environment = "demo"
        confidence = 0.9
    elif DEV_RE.search(haystack):
        environment = "development"
        confidence = 0.84
    elif STAGING_RE.search(haystack):
        environment = "staging"
        confidence = 0.84
    elif parsed.scheme == "https" and host:
        environment = "production"
        confidence = 0.86
    elif host:
        environment = "unknown"
        confidence = 0.45
    else:
        environment = "unknown"
        confidence = 0.25

    return UrlClassification(
        environment_type=environment,
        url_kind=_classify_kind(url, variable_name),
        host=host,
        confidence=confidence,
    )


def is_private_or_local_url(url: str) -> bool:
    try:
        return _is_local_host(urlparse(url).hostname or "")
    except ValueError:
        return False


def replace_url_host(url: str, new_host: str) -> str:
    try:
        parsed = urlparse(url)
    except ValueError:
        return url
    if not parsed.hostname:
        return url

    netloc = new_host
    if parsed.port:
        netloc = f"{new_host}:{parsed.port}"
    if parsed.username:
        userinfo = parsed.username
        if parsed.password:
            userinfo += f":{parsed.password}"
        netloc = f"{userinfo}@{netloc}"

    return parsed._replace(netloc=netloc).geturl()


def _is_local_host(host: str) -> bool:
    lowered = host.lower()
    if lowered in {"localhost", "127.0.0.1"}:
        return True
    try:
        ip = ipaddress.ip_address(lowered)
    except ValueError:
        return lowered.endswith(".local") or lowered.startswith("local")
    return ip.is_private or ip.is_loopback


def _classify_kind(url: str, variable_name: Optional[str]) -> str:
    name = (variable_name or "").lower()
    lowered = url.lower()
    if "socket" in name or re.search(r":\d{3,5}($|/)", lowered):
        return "socket"
    if any(token in name for token in ("api", "baseurl", "base_url", "endpoint")):
        return "api"
    if "staff" in name or "/staff" in lowered:
        return "staff"
    if "material" in name or "material" in lowered:
        return "material"
    if any(token in name for token in ("image", "logo", "upload")):
        return "asset"
    if any(token in lowered for token in ("/api", "admin_panel")):
        return "api"
    return "other"

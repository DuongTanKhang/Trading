"""Bounded, passive source capture validation and evidence metadata."""
from dataclasses import replace
import hashlib
from datetime import datetime
import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

from .models import SourceDocument
from .providers import hfm
from .providers.base import MAX_BYTES, SourceError

SOURCE_TTL = 6*3600000


class CanonicalReader(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.urls=[]
        self.published=None

    def handle_starttag(self, tag, attrs):
        attrs=dict(attrs)
        if tag=="link" and "canonical" in (attrs.get("rel") or "").lower().split():
            self.urls.append(attrs.get("href") or "")
        if tag=="meta" and (attrs.get("property") or attrs.get("name") or "").lower()=="article:published_time":
            value=attrs.get("content") or ""
            try:
                if len(value)<=64:
                    self.published=datetime.fromisoformat(value.replace("Z","+00:00")).isoformat()
            except ValueError:pass


def enrich(doc, raw, role, group, symbol):
    if doc.url not in hfm.ROLE_URLS.get(role, ()):
        raise SourceError("SOURCE_ROLE_URL_MISMATCH")
    hfm.validate_role(role,raw,group,symbol)
    dates=[]
    if role=="HOLIDAY_SCHEDULE":
        _,overrides=hfm.parse_schedule(raw,group,symbol)
        dates=sorted(o.day for o in overrides)
    metadata=CanonicalReader()
    metadata.feed(raw.decode("utf-8-sig"))
    return replace(doc,role=role,expires_at_msc=doc.retrieved_at_msc+SOURCE_TTL,
                   effective_start=dates[0] if dates else None,effective_end=dates[-1] if dates else None,
                   review_state=doc.review_state or "DIRECT_SOURCE",
                   original_published_at=metadata.published or doc.original_published_at)


def browser_capture(repo, *, role, url, raw, captured, now, scope, group, symbol):
    if (url not in hfm.ROLE_URLS.get(role,()) or urlsplit(url).scheme!="https"
            or not scope or type(captured) is not int or not 0<=now-captured<SOURCE_TTL):
        raise SourceError("INVALID_CAPTURE_SCOPE_OR_TIME")
    if not raw or len(raw)>MAX_BYTES:
        raise SourceError("INVALID_CAPTURE_SIZE")
    try:
        html=raw.decode("utf-8-sig",errors="strict")
        lower=html.lower()
        if (not "<html" in lower or any(s in lower for s in
                ("<title>just a moment", "cf-chl-", "normalized public table fixture", "test fixture"))):
            raise SourceError("INVALID_CAPTURE_HTML")
        if re.search(r"(?im)^\s*(?:authorization:\s*bearer\s+\S+|(?:set-)?cookie:\s*\S+)",html) or re.search(
                r'''["'](?:access_token|refresh_token|session_token|password)["']\s*:\s*["'][^"'\s]{8,}''',
                html,re.I):
            raise SourceError("SENSITIVE_CAPTURE_CONTENT")
        parser=CanonicalReader()
        parser.feed(html)
        if url not in parser.urls:
            raise SourceError("CAPTURE_CANONICAL_MISMATCH")
        if "hfm" not in lower:
            raise SourceError("CAPTURE_BRAND_MISMATCH")
    except UnicodeError:
        raise SourceError("INVALID_CAPTURE_ENCODING") from None
    sha=hashlib.sha256(raw).hexdigest()
    # Re-importing identical bytes cannot refresh the original capture.
    previous=[r for r in repo.source_events(role) if r["sha256"]==sha and
              r["origin"]=="OPERATOR_REVIEWED_BROWSER_CAPTURE"]
    if previous:
        captured=min(captured,min(r["retrieved_at_msc"] for r in previous))
    doc=SourceDocument(url,sha,captured,None,None,origin="OPERATOR_REVIEWED_BROWSER_CAPTURE",
        captured_at_msc=captured,imported_at_msc=now,verified_scope=scope,review_state="OPERATOR_REVIEWED")
    doc=enrich(doc,raw,role,group,symbol)
    repo.put_document(doc,raw)
    return doc

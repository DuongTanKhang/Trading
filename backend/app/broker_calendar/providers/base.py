"""Bounded HTTPS access to explicitly approved public sources."""
import hashlib
from html.parser import HTMLParser
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.error import HTTPError, URLError
import ssl
import socket
import time
from ..models import SourceDocument

MAX_BYTES = 2_000_000


class SourceError(ValueError):
    pass


class TableReader(HTMLParser):
    """Read table cells without executing scripts. Expand HTML row/column spans."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables, self.text = [], []
        self.table = self.row = self.cell = None
        self.span = (1, 1)
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self.hidden += 1
        if self.hidden:
            return
        if tag == "table":
            if self.table is not None:
                raise SourceError("UNSUPPORTED_NESTED_TABLE")
            self.table = []
        elif tag == "tr" and self.table is not None:
            self.row = []
        elif tag in ("td", "th") and self.row is not None:
            a = dict(attrs)
            try:
                self.span = (int(a.get("rowspan", 1)), int(a.get("colspan", 1)))
                if not all(1 <= n <= 32 for n in self.span):
                    raise ValueError()
            except ValueError:
                raise SourceError("UNSUPPORTED_TABLE_SPAN")
            self.cell = []
        elif tag == "br" and self.cell is not None:
            self.cell.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript") and self.hidden:
            self.hidden -= 1
            return
        if self.hidden:
            return
        if tag in ("td", "th") and self.cell is not None:
            self.row.append((" ".join("".join(self.cell).split()), *self.span))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.table.append(self.row)
            self.row = None
        elif tag == "table" and self.table is not None:
            self.tables.append(self.expand(self.table))
            self.table = None

    def handle_data(self, data):
        if self.hidden:
            return
        self.text.append(data)
        if self.cell is not None:
            self.cell.append(data)

    @staticmethod
    def expand(rows):
        pending, result = {}, []
        for row in rows:
            out, col = [], 0
            def take():
                nonlocal col
                while col in pending:
                    value, left = pending[col]
                    out.append(value)
                    if left == 1:
                        del pending[col]
                    else:
                        pending[col] = (value, left - 1)
                    col += 1
            for value, height, width in row:
                take()
                for _ in range(width):
                    out.append(value)
                    if height > 1:
                        pending[col] = (value, height - 1)
                    col += 1
            take()
            if pending and max(pending) >= col:
                raise SourceError("UNSUPPORTED_TABLE_SPAN")
            result.append(out)
        return result


def parse_html(raw):
    parser = TableReader()
    parser.feed(raw.decode("utf-8", errors="strict"))
    return parser


class AllowlistedRedirect(HTTPRedirectHandler):
    def __init__(self, allowed):
        self.allowed = allowed

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if newurl not in self.allowed or urlsplit(newurl).scheme != "https":
            raise SourceError("INVALID_REDIRECT")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_public(url, allowed, opener=None):
    if url not in allowed or urlsplit(url).scheme != "https":
        raise SourceError("SOURCE_NOT_ALLOWLISTED")
    client = opener or build_opener(AllowlistedRedirect(allowed))
    try:
        req = Request(url, headers={"User-Agent": "TradingStudio/3.3 public-calendar",
                                    "Accept": "text/html"})
        with client.open(req, timeout=12) as response:
            if response.geturl() not in allowed:
                raise SourceError("INVALID_REDIRECT")
            if response.headers.get_content_type() != "text/html":
                raise SourceError("UNSUPPORTED_CONTENT_TYPE")
            raw = response.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise SourceError("SOURCE_TOO_LARGE")
            if any(marker in raw[:16384].lower() for marker in
                   (b"<title>just a moment",b"cf-chl-",b"attention required! | cloudflare")):
                raise SourceError("SOURCE_ACCESS_CHALLENGE")
            doc = SourceDocument(response.geturl(), hashlib.sha256(raw).hexdigest(), int(time.time()*1000),
                                 response.headers.get("ETag"), response.headers.get("Last-Modified"))
            return doc, raw
    except HTTPError as exc:
        raise SourceError("HTTP_" + str(exc.code)) from None
    except URLError as exc:
        if isinstance(exc.reason, socket.gaierror):
            raise SourceError("SOURCE_DNS_ERROR") from None
        if isinstance(exc.reason, TimeoutError):
            message=str(exc.reason).lower()
            raise SourceError("SOURCE_TLS_OR_NETWORK_TIMEOUT" if "handshake" in message
                              else "SOURCE_CONNECT_TIMEOUT") from None
        if isinstance(exc.reason, ssl.SSLError):
            raise SourceError("SOURCE_TLS_ERROR") from None
        raise SourceError("SOURCE_CONNECT_ERROR") from None
    except TimeoutError:
        raise SourceError("SOURCE_READ_TIMEOUT") from None
    except OSError:
        raise SourceError("SOURCE_NETWORK_ERROR") from None

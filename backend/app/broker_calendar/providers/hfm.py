"""HFM public schedules. Unsupported layouts and ambiguous mappings fail closed."""
from datetime import datetime
import re
from .base import SourceError, fetch_public, parse_html
from ..models import HolidayOverride

SCHEDULE = "https://www.hfm.com/int/vn/trading-instruments/trading-hours"
SCHEDULE_EN = "https://www.hfm.com/int/en/trading-instruments/trading-hours"
CRYPTO = "https://www.hfm.com/int/en/trading-instruments/cryptocurrency"
CONTACT = "https://www.hfm.com/int/en/contact-us"
PRODUCT = "https://www.hfm.com/int/vn/trading-instruments/single-product?symbol=%23BTCUSD"
URLS = frozenset((SCHEDULE, SCHEDULE_EN, CRYPTO, CONTACT, PRODUCT))
ROLE_URLS = {"HOLIDAY_SCHEDULE": (SCHEDULE, SCHEDULE_EN), "CRYPTO_HOURS": (CRYPTO,),
             "CONTACT_HOURS": (CONTACT,), "PRODUCT_SPEC": (PRODUCT,)}
VERSION = "hfm-public-v1"
RULE = "HFM_LAST_SUNDAY_MAR_OCT_V1"
DATE = re.compile(r"\b(\d{2}/\d{2}/\d{4})\b")


def matches_server(server):
    return bool(re.fullmatch(r"HFMarketsGlobal-(?:Demo|Live)\d+", str(server), re.I))


def asset_group(symbol, metadata):
    """Only explicit symbol spelling and matching currency metadata establish mapping."""
    base = str(metadata.get("currency_base", "")).upper()
    quote = str(metadata.get("currency_profit", "")).upper()
    crypto = {"BTC", "ETH", "LTC", "XRP", "BCH", "ADA", "SOL", "DOT", "DOGE"}
    fiat = {"USD", "EUR", "GBP", "JPY", "AUD", "CAD", "CHF", "NZD"}
    # HFM Demo4 reports USD as currency_base for this product. Bind the
    # exact published product name and profit currency instead of stripping suffixes.
    description = " ".join(str(metadata.get("description", "")).casefold().split())
    if (symbol == "#BTCUSD" and quote == "USD" and base in ("BTC", "USD") and
            description in ("bitcoin vs us dollar", "bitcoin vs usd")):
        return "Cryptos"
    names = {"ETH":"ethereum", "LTC":"litecoin", "XRP":"ripple", "BCH":"bitcoin cash",
             "ADA":"cardano", "SOL":"solana", "DOT":"polkadot", "DOGE":"dogecoin"}
    if quote == "USD":
        for code, name in names.items():
            if (symbol == "#"+code+"USD" and base in (code, "USD") and
                    description in (name+" vs us dollar", name+" vs usd")):
                return "Cryptos"
    if base in crypto and quote in fiat and symbol == "#" + base + quote:
        return "Cryptos"
    if base in fiat and quote in fiat and base != quote and symbol == base + quote:
        return "Forex"
    return None


def cell_override(day, cell):
    text = " ".join(cell.split()).strip()
    if text == "-":
        return HolidayOverride(day, "NO_CHANGE")
    if text.casefold() == "closed":
        return HolidayOverride(day, "CLOSED")
    m = re.fullmatch(r"(Early Close|Late Open)\s+(\d{2}):(\d{2})", text, re.I)
    if not m:
        raise SourceError("UNSUPPORTED_SCHEDULE_CELL")
    hour, minute = int(m[2]), int(m[3])
    if hour > 24 or minute > 59 or (hour == 24 and minute):
        raise SourceError("INVALID_SCHEDULE_TIME")
    return HolidayOverride(day, "EARLY_CLOSE" if m[1].lower() == "early close" else "LATE_OPEN",
                           hour*3600 + minute*60)


def parse_schedule(raw, group, symbol, notices=None):
    page = parse_html(raw)
    text = " ".join(" ".join(page.text).split())
    offsets = re.findall(r"Trading Hours in GMT\s*([+-]\d{1,2})(?!\d)", text, re.I)
    if len(set(offsets)) != 1:
        raise SourceError("SCHEDULE_TIME_BASIS_UNSUPPORTED")
    offset = int(offsets[0])
    if not -12 <= offset <= 14:
        raise SourceError("INVALID_SCHEDULE_OFFSET")
    candidates = []
    for table in page.tables:
        for hi, header in enumerate(table):
            dates = {}
            for col, cell in enumerate(header):
                found = DATE.findall(cell)
                if len(found) == 1:
                    try:
                        dates[col] = datetime.strptime(found[0], "%d/%m/%Y").date().isoformat()
                    except ValueError:
                        raise SourceError("INVALID_SCHEDULE_DATE") from None
            if len(dates) < 2 or len(set(dates.values())) != len(dates):
                continue
            # The first two columns must explicitly identify group and symbol.
            if len(header) < 4 or min(dates) < 2:
                continue
            active_group = None
            group_rows, exact_rows = [], []
            for row in table[hi+1:]:
                if len(row) <= max(dates):
                    continue
                name, instrument = row[0].strip(), row[1].strip()
                if name != "^":
                    active_group = name
                if active_group.casefold() != group.casefold():
                    continue
                if instrument not in ("ALL", symbol):
                    continue
                values = [cell_override(day, row[col]) for col, day in dates.items()]
                (group_rows if instrument == "ALL" else exact_rows).append(values)
            chosen = exact_rows or group_rows
            if len(chosen) != 1:
                raise SourceError("SCHEDULE_MAPPING_AMBIGUOUS")
            if exact_rows and group_rows and exact_rows[0] != group_rows[0] and notices is not None:
                notices.append("EXACT_SYMBOL_DIFFERS_FROM_GROUP")
            candidates.append((offset*3600, chosen[0]))
            break
    if len(candidates) != 1:
        raise SourceError("SCHEDULE_TABLE_UNSUPPORTED")
    return candidates[0]


def maintenance(raw_crypto, raw_contact):
    def text(raw):
        return " ".join(" ".join(parse_html(raw).text).split())
    crypto, contact = text(raw_crypto), text(raw_contact)
    # The two statements describe different intervals. Treat the union as uncertain.
    a = re.search(r"maintenance.*?every Sunday between (\d\d:\d\d) and (\d\d:\d\d)", crypto, re.I)
    b = re.search(r"break on Sundays from (\d\d:\d\d) to (\d\d:\d\d)", contact, re.I)
    if not a or not b:
        raise SourceError("MAINTENANCE_SOURCE_UNSUPPORTED")
    def seconds(s):
        h, m = map(int, s.split(":"))
        if h > 23 or m > 59:
            raise SourceError("INVALID_MAINTENANCE_TIME")
        return h*3600 + m*60
    intervals = [(seconds(m[1]), seconds(m[2])) for m in (a, b)]
    if any(a >= b for a, b in intervals):
        raise SourceError("INVALID_MAINTENANCE_TIME")
    return intervals


def collect(group, symbol, fetch=fetch_public):
    urls = [SCHEDULE] + ([CRYPTO, CONTACT] if group == "Cryptos" else [])
    if symbol == "#BTCUSD":
        urls.append(PRODUCT)
    documents = [fetch(url, URLS) for url in urls]
    raw = {url: body for url, (_, body) in zip(urls, documents)}
    if symbol == "#BTCUSD":
        product = " ".join(" ".join(parse_html(raw[PRODUCT]).text).split()).casefold()
        if "#btcusd" not in product or "bitcoin vs us dollar" not in product:
            raise SourceError("PRODUCT_MAPPING_UNSUPPORTED")
    notices = []
    offset, overrides = parse_schedule(raw[SCHEDULE], group, symbol, notices)
    maintenance_windows = maintenance(raw[CRYPTO], raw[CONTACT]) if group == "Cryptos" else []
    return documents, offset, overrides, maintenance_windows, notices


def roles(group, symbol):
    return (["HOLIDAY_SCHEDULE"] + (["CRYPTO_HOURS", "CONTACT_HOURS"] if group == "Cryptos" else [])
            + (["PRODUCT_SPEC"] if symbol == "#BTCUSD" else []))


def standing_rule(crypto, contact):
    """Corroborate the standing rule without asserting complete holiday coverage."""
    texts=[" ".join(" ".join(parse_html(raw).text).split()) for raw in (crypto, contact)]
    if (not re.search(r"Crypto trading remains available 24/7", texts[0], re.I)
            or not re.search(r"Cryptocurrency pairs are tradable 24/7", texts[1], re.I)
            or not all(re.search(r"GMT\+2", t, re.I) and re.search(r"GMT\+3", t, re.I) for t in texts)):
        raise SourceError("STANDING_RULE_UNSUPPORTED")
    return True


def validate_role(role, raw, group, symbol):
    if role == "HOLIDAY_SCHEDULE":
        parse_schedule(raw, group, symbol)
    elif role == "CRYPTO_HOURS":
        text=" ".join(" ".join(parse_html(raw).text).split())
        if not re.search(r"Crypto trading remains available 24/7", text, re.I) or not re.search(
                r"maintenance.*?every Sunday between \d\d:\d\d and \d\d:\d\d", text, re.I):
            raise SourceError("CRYPTO_SOURCE_UNSUPPORTED")
    elif role == "CONTACT_HOURS":
        text=" ".join(" ".join(parse_html(raw).text).split())
        if not re.search(r"Cryptocurrency pairs are tradable 24/7", text, re.I) or not re.search(
                r"break on Sundays from \d\d:\d\d to \d\d:\d\d", text, re.I):
            raise SourceError("CONTACT_SOURCE_UNSUPPORTED")
    elif role == "PRODUCT_SPEC":
        text=" ".join(" ".join(parse_html(raw).text).split()).casefold()
        if "#btcusd" not in text or "bitcoin vs us dollar" not in text:
            raise SourceError("PRODUCT_MAPPING_UNSUPPORTED")
    else:
        raise SourceError("SOURCE_ROLE_UNSUPPORTED")

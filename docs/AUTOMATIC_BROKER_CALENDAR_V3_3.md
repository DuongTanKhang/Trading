# Automatic Broker Calendar V3.3

## Hướng dẫn nhanh

Mở Studio, chọn tài khoản và mã. Trong **Risk & Settings → Calendar Center**,
chờ hệ thống đồng bộ nền. Khi thấy **PROPOSAL_READY**, mở **Xem và xác nhận
lịch**, đối chiếu nguồn, phạm vi ngày, phiên trade/quote và khoảng hạn chế.
Xác nhận chỉ khi lịch công khai áp dụng cho đúng tài khoản đang chọn. Sau khi
duyệt, bot vẫn cần Arm Demo và Start theo quy trình hiện có.

Nếu thấy **OFFICIAL_SOURCE_UNAVAILABLE / HTTP_403**, máy không tải được nguồn
HFM. Bộ dịch vụ không vượt Cloudflare hoặc tự tạo lịch thay thế. Cần kết nối
truy cập bình thường được các trang HFM trước khi có thể tạo đề xuất.
Nếu chờ indicator, gắn hai indicator đọc dữ liệu phiên bản mới vào chart MT5
của terminal tương ứng.

## Scope

The service reads MT5 weekly trade and quote sessions, a separately verified server
clock, and allowlisted public HFM sources. It prepares proposals in the background
for the four slots. No broker credentials are sent to HFM. It never starts a bot
or submits an order. REAL_READ_ONLY remains read-only.

HFM mapping requires the connected server and exact symbol plus instrument
metadata. In particular, Demo4 reports USD as the base currency for #BTCUSD.
The HFM product name and profit currency are also checked. Unknown servers,
suffixes and asset groups remain unsupported. The reviewed V3.2 import remains
available as a fallback for other brokers.

## Calendar Center

1. Open Studio and select the connected account and symbol.
2. Wait for the weekly MT5 sample and verified native clock. The read-only
   TradingStudioTimeEvidence and TradingStudioSessionEvidence indicators must
   be attached in the assigned terminal. Install the compiled files in
   MQL5/Indicators and reattach updated versions if the terminal still has an
   older instance loaded. Only the session indicator writes the V3.3 file.
3. Open Risk & Settings → Calendar Center. Synchronization runs in the
   background. Đồng bộ lịch broker requests a refresh subject to rate limits.
4. When PROPOSAL_READY appears, choose Xem và xác nhận lịch. Review the exact
   server and symbol, public source text and hashes, published dates, UTC
   trade/quote windows and restricted periods. Confirm that the public schedule
   applies to this account before approving. Public HFM pages do not by themselves
   certify a specific demo server.
5. Approval pauses the previous command. Review the other execution checks, then
   use Arm Demo and Start when appropriate. Approval never starts the bot.

## Evidence and coverage

The compiler uses only explicitly published date columns. A dash means no
change was listed for that date. It does not prove unrestricted trading or
coverage of intervening dates. The weekly template supplies baseline sessions.
HFM's published server rule is GMT+2 in winter and GMT+3 in summer. Transition
days and adjacent dates are excluded where the transition instant is unknown.
The schedule table's own stated offset is used to convert its overrides.
Server wall dates label session segments; account risk days remain separate.

HFM's cryptocurrency and contact pages describe Sunday maintenance as 09:00–13:00
and 09:00–09:30 server time respectively. The union is restricted as uncertain.
Quote windows remain separate. A tick does not establish trading permission.
No D1/W1 bar close is inferred from the calendar.

The source text is stored by SHA256 in the local evidence database. Proposals
and revision approvals are stored transactionally. A same-material renewal may
refresh evidence for a previously approved scope. Changed hours, maintenance,
scope or clock evidence require revalidation. Source age is limited to six hours.
An expired or incomplete date, stale native sample, changed fingerprint, or
conflicting source prevents new entries. The execution path rechecks the
approved revision before sending. Historical replay cannot use a proposal
known only after the replay time.

## Source access and limitations

The service uses fixed HTTPS URLs, bounded responses and allowlisted redirects.
It does not solve challenges or bypass access controls. On the current Windows
host, direct HFM HTTP requests initially returned Cloudflare HTTP 403. After
the network setting was changed, HFM TLS handshakes timed out in Python and
failed in curl and PowerShell. MetaQuotes HTTPS remained reachable. The public pages
could be read through the research tool, but the service could not retrieve the
original HTML. The live smoke test therefore produced
OFFICIAL_SOURCE_UNAVAILABLE and no approval. The normalized HTML
fixture is for tests only and is never used as live evidence. A network that can
access the official pages normally is required for automatic collection.

Public sources reviewed on 2026-12-27:

- [HFM trading schedule](https://www.hfm.com/int/vn/trading-instruments/trading-hours)
- [HFM cryptocurrency hours](https://www.hfm.com/int/en/trading-instruments/cryptocurrency)
- [HFM contact and trading hours](https://www.hfm.com/int/en/contact-us)
- [HFM #BTCUSD product](https://www.hfm.com/int/vn/trading-instruments/single-product?symbol=%23BTCUSD)
- [MT5 trade sessions](https://www.mql5.com/en/docs/marketinformation/symbolinfosessiontrade)
- [MT5 quote sessions](https://www.mql5.com/en/docs/marketinformation/symbolinfosessionquote)

The December table lists an early close at 23:00 on 31 December and late open
at 02:00 on 1 January, GMT+2, for Cryptos / ALL. The fixture tests these as
21:00 UTC and 00:00 UTC respectively. It does not authorize those dates in
production.

## Windows verification

The HFM terminal's V3.3 read-only exporter was smoke-tested on
HFMarketsGlobal-Demo4 / #BTCUSD. It returned seven trade and seven quote
segments, with observed server offset +02:00. The existing indicator files were
backed up before updating that terminal. The separate V33 indicator instance
was attached for the smoke test. Other terminals still need the updated
indicator attached when used for this feature.

The running Studio processes must be restarted to load the new backend and UI.
No bot was armed, no order was sent, and no account ledger or risk limit was
changed. Check Execution Diagnostics after restart. Calendar verification alone
does not clear feed, spread, risk, signal, profile or control blockers.

## SMC runtime snapshot

At 2026-12-27 16:06 UTC, the existing worker reported #BTCUSD, LIVE feed,
3.38% drawdown and daily loss, limits 8% and 5% respectively. The profile and
demo cost assumption passed. Spread was 39.00 price units (39,000 points,
approximately 7.80 bps), with approved caps of 12 bps and 60 price units.
The spread check still reported SPREAD_DISTRIBUTION_REQUIRED. The calendar,
entry confirmation, setup and plan were not ready. Risk sizing, stop/margin
and daily-entry checks were unknown until a valid plan exists. Arm and Start
were off. The daily target was disabled. These are a point-in-time reading
from the old running worker and may change with the feed.

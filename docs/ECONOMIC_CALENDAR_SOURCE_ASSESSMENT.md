# Economic calendar source assessment

Last reviewed: 2026-12-09

## Design rule

Scheduled macroeconomic releases, geopolitical news, and natural-disaster alerts are separate data domains. A news search result is not a release calendar. A calendar must retain publisher attribution, source URL, event timestamp/time zone, retrieval timestamp, schedule update time where available, and whether the source provides an exact time or only a date.

A missing or incomplete required schedule must block event-dependent trading. An empty response is not proof that there are no events.

## Official no-key schedule candidates

### U.S. Bureau of Labor Statistics (BLS)

- Online calendar: https://www.bls.gov/schedule/news_release/bls.ics
- Release schedule: https://www.bls.gov/schedule/
- CPI schedule: https://www.bls.gov/schedule/news_release/cpi.htm
- Employment Situation schedule: https://www.bls.gov/schedule/news_release/empSit.htm

BLS says its online calendar covers most national-office releases in upcoming months and is updated as needed, usually at least a week before publication. The published release pages show Eastern Time. This is an official no-key source and a useful independent supplement for US inflation, employment and producer-price events.

Limitations: BLS does not cover BEA GDP/PCE releases, FOMC decisions, other central banks, or non-US economies. It must not be represented as a complete global calendar.

### U.S. Bureau of Economic Analysis (BEA)

- Official release schedule: https://www.bea.gov/news/schedule/
- Full release schedule: https://www.bea.gov/news/schedule/full
- Official machine-readable JSON: https://apps.bea.gov/API/signup/release_dates.json
- Official calendar-format information: https://www.bea.gov/news/schedule/icalendar

BEA publishes a machine-readable JSON release-date file covering GDP, personal income/outlays, trade and other releases. Its timestamps include explicit UTC offsets and can be parsed without scraping HTML. The current `file_last_updated` field is timezone-naive, so the adapter preserves that limitation rather than guessing a timezone; source-update freshness is not certified from that field. BEA coverage is supplemental US coverage only, not a global calendar.

### Federal Reserve / FOMC

- Official meeting calendar: https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm
- Official FOMC meeting announcements: https://www.federalreserve.gov/newsevents/pressreleases/monetary.htm

The Fed publishes meeting dates/ranges, statements and minutes. Its current calendar labels meeting dates as tentative until confirmed at the preceding meeting. The revised 2027 schedule includes a strategy-only meeting on October 26-27; that meeting should not be described as a rate decision. A statement/release time may be published separately when the decision is announced, but it must not be backfilled into a future meeting window.

`gazar/federal_reserve_calendar.py` now provides an isolated, fixture-tested adapter. It preserves start/end dates with `DATE_ONLY` precision, explicitly leaves the timezone unspecified rather than inferring one, labels strategy-only meetings, and records an advisory block for each published calendar date. It does not create a `MarketEvent`, midnight timestamp, or exact decision time. The adapter is not connected to runtime event-risk logic and its U.S.-only coverage cannot satisfy global scheduled-calendar requirements.

### Bank of England / Monetary Policy Committee (BoE)

- Confirmed MPC announcement dates: https://www.bankofengland.co.uk/monetary-policy/upcoming-mpc-dates
- Monetary policy publication-time guidance: https://www.bankofengland.co.uk/monetary-policy-

The Bank's official upcoming-dates page labels its 2026 and 2027 MPC announcement dates as confirmed and identifies the dates that also include a Monetary Policy Report. Its monetary-policy guidance states that MPC decisions and minutes are published at 12 noon on the announcement day. The adapter combines these two official facts: it parses the announced dates and applies the official noon publication rule in the IANA `Europe/London` timezone. UTC timestamps are calculated with timezone database rules, so GMT/BST changes are handled rather than hardcoded.

`gazar/boe_calendar.py` provides an isolated, fixture-tested adapter. It validates the displayed weekday against the calendar date, keeps the MPR flag, tracks the schedule page's last-updated date, rejects stale/future publisher dates, and uses bounded read-only HTTP. The current page's publisher update date is allowed a 180-day age window because the Bank labels these future dates confirmed; this is a freshness guard, not a claim that the page is continuously refreshed. Coverage is UK MPC announcements only. The adapter is not connected to runtime event-risk logic and cannot satisfy global scheduled-calendar requirements.

## Official API candidate with a key requirement

### FRED release dates

- API documentation: https://fred.stlouisfed.org/docs/api/fred/releases_dates.html
- API overview: https://fred.stlouisfed.org/docs/api/fred/

FRED provides release and release-date endpoints, but API requests require a registered API key. Its documentation notes that release dates are publisher-supplied and do not necessarily indicate when data will be available on FRED/ALFRED. It is therefore not a no-key drop-in replacement and must not be treated as a complete global event calendar.

## Current GAZAR implementation state

- Trading Economics remains the configured scheduled-calendar provider, but the current runtime reports `API_KEY_MISSING`.
- GDELT is geopolitical/news intelligence only. It is not a scheduled economic calendar.
- GDACS and USGS are natural-disaster alert sources.
- Provider diagnostics now expose separate scheduled-calendar, geopolitical-news and natural-disaster coverage lanes.
- Incomplete/degraded event coverage now blocks trading, even when no currently active event was returned.
- `gazar/bls_calendar.py` now contains an isolated, fixture-tested BLS ICS adapter. It is not connected to the runtime.
- `gazar/bea_calendar.py` now contains an isolated, fixture-tested BEA JSON adapter. It is not connected to the runtime.
- `gazar/federal_reserve_calendar.py` now contains an isolated, fixture-tested FOMC date-only adapter. It is not connected to the runtime.
- Both adapters remain supplemental US schedules and do not satisfy the configured global scheduled-calendar requirement.
- No new official source has yet been admitted into the runtime. These adapters are not claims of live connectivity or complete coverage.

## Admission gates for an official schedule adapter

1. Confirm source endpoint and terms/usage rights.
2. Confirm stable response format and publisher attribution.
3. Parse timezone-aware exact timestamps; preserve date-only precision without inventing times.
4. Detect malformed, empty, truncated, stale and future-dated responses.
5. Track source update time separately from fetch time.
6. Deduplicate without discarding source provenance.
7. Define which countries and event families are covered; partial US coverage cannot certify global coverage.
8. Add fixture tests from captured, attributed source samples plus malformed and schedule-change cases.
9. Keep all new adapters read-only and outside broker execution interfaces.
10. Keep trading blocked until all required coverage lanes and market-specific country requirements are verified.

## Explicit exclusions

- Do not recommend Finance Calendar's free tier for this project.
- Do not treat GDELT headlines as scheduled macro events.
- Do not promote third-party scraped calendars to authoritative sources without verifying their terms, freshness, coverage and source-level attribution.


### European Central Bank (ECB)

- Official Governing Council meeting and press-conference schedule: https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html
- Official monetary-policy decision publication-time guidance: https://www.ecb.europa.eu/press/govcdec/html/index.en.html

The ECB schedule distinguishes monetary-policy meeting Day 1 from Day 2, with the latter followed by a press conference. The ECB states that monetary-policy decisions are published at 14:15 CET on the decision day. The isolated adapter uses the IANA `Europe/Frankfurt` zone to convert the published 14:15 local clock time across CET/CEST seasonal offsets. It parses only Day 2 monetary-policy entries; non-monetary Governing Council meetings and Day 1 are not treated as rate-decision events.

`gazar/ecb_calendar.py` and `tests/test_ecb_calendar.py` provide an isolated read-only adapter and fixture tests. Important limitation: the public meeting schedule does not expose a reliable publisher-update timestamp. The adapter therefore marks every snapshot `DEGRADED`, records `SOURCE_UPDATE_TIMESTAMP_NOT_PUBLISHED_FRESHNESS_UNVERIFIED`, and cannot be admitted as READY scheduled-event coverage until independent freshness evidence is available. It is not connected to runtime event-risk logic and cannot satisfy global calendar coverage.

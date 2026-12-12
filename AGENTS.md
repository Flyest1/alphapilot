# AGENTS.md

## Purpose

This file is the single source of truth for AlphaPilot after MVP completion.

AlphaPilot is a single-user personal AI investment decision-support system. The MVP is implemented and deployed with free infrastructure. Future work must improve reliability, data quality, portfolio intelligence, and user experience. On 2026-09-10 the user approved staged autonomous-operation development using Toss Invest; the approval and activation boundaries below govern that work.

The product should act like a personal CIO / investment strategist:

```text
Return optimization = expected return * probability of success - downside risk - volatility risk - concentration risk - liquidity risk
```

All recommendations are decision-support information only. They must never imply guaranteed profit. A recommendation alone must never trigger a live trade; execution is governed by the staged authorization below.

---

## Meta Rules for Coding Agents

1. **This document is the single source of truth.** Do not infer, extrapolate, or add product requirements not stated here.
2. **Ask only when ambiguity blocks implementation.** If ambiguity affects architecture, security, external services, database schema, Pydantic models, or public API contracts, stop and ask the user.
3. **Whitelist enforcement.** Do not introduce libraries, external services, hosting providers, API providers, scraping methods, schedulers, or UI frameworks that are not explicitly allowed here.
4. **No silent omission.** If a documented requirement cannot be implemented in the current environment, state it clearly and keep the implementation locally testable with mocks where appropriate.
5. **Code-as-spec wins over prose.** Pydantic models, SQL schemas, public API contracts, and JSON examples in this document are authoritative.
6. **Staged trading development.** Toss Invest execution development is approved under the 2026-09-10 staged authorization below. Existing report, advisory, scheduler, and holdings-sync workflows must remain unable to place orders. Live execution is disabled until its activation conditions are met.
7. **Commit discipline.** Use Conventional Commits. Keep commits scoped to the current roadmap step.
8. **Test before commit.** Code changes must pass:

```powershell
pytest backend/tests -v
ruff check .
black --check .
```

Frontend changes must also pass:

```powershell
cd frontend
npm run build
```

9. **Protect existing user data.** Supabase migrations must be additive unless the user explicitly approves destructive migration.
10. **README language.** User-facing README content must remain Korean unless the user requests otherwise.

---

## Current Product Phase

```text
Phase: Post-MVP (development plan v2)
Status: MVP complete; Track R and Post-MVP Phases 1-6, 8-9 implemented in code
Primary goal now: keep improving reliability, signal quality, and daily usability.
Phase 10 is documented in docs/phase10_multi_user_design.md but remains implementation-blocked.
Signal-quality improvement Phase 6 shadow-evaluation foundation is implemented in code; migration 016
was applied manually to the operating Supabase project on 2026-07-17. No challenger model or promotion
threshold is configured yet.
The manually requested AI advisory baseline tracked in `docs/ai_advisory_plan_2026_07.md` is implemented
and deployed. Migration 017 and the original eight authenticated request-to-persistence workflows were
verified against the operating environment on 2026-07-17. On 2026-11-22, a read-only check of
the operating database confirmed enabled capability markers and completed jobs linked to saved
analyses for both profit_taking_review (migration 020) and high_upside_speculative_stocks (021).
```

The detailed upgrade plan lives in `docs/development_plan_v2.md` and the code review baseline in `docs/code_review_2026_06.md`. When this file and the plan conflict, this file wins.

The MVP already includes:

- GitHub Pages React frontend
- Oracle Cloud Always Free FastAPI backend, with Render config retained as rollback
- Supabase PostgreSQL persistence
- Oracle VM systemd scheduled report calls
- OpenAI structured report generation
- technical-only report fallback
- pykrx and yfinance market data
- GDELT DOC 2.0 news/trend context
- asset CRUD
- candidate asset management
- settings management
- portfolio summary
- dashboard charts
- manual report generation
- persisted manual report job status with step timings
- scheduled domestic/global reports
- strategy table and candidate strategy view
- performance log backfill
- portfolio snapshots saved after report generation
- recommendation lifecycle tracking through `recommendation_cycles`
- lightweight single-user token access gate

Future work must preserve these capabilities while improving reliability and investment usefulness.

---

## Non-Negotiable Product Boundaries

AlphaPilot must not:

- place live orders before the staged activation conditions below are met
- connect to broker APIs other than Toss Invest within the approved staged scope
- implement paper trading as if it were execution
- expose unfinished execution paths to operating workflows
- promise guaranteed profit
- imply risk-free returns
- expose OpenAI keys, Supabase keys, scheduler secrets, or database credentials to the frontend
- add unapproved external services
- scrape websites with browsers or HTML scraping, except the explicitly approved SEC EDGAR
  official-data normalization described below

Allowed recommendation language:

- consider
- candidate
- watch
- risk-managed entry
- partial buy
- reduce exposure
- stop-loss
- invalidation condition

Forbidden recommendation language:

- guaranteed profit
- certain return
- risk-free
- must buy
- must sell

---

## Required Technology Stack

### Frontend

- React 18.x
- Vite 5.x
- plain CSS / CSS modules
- Tailwind CSS 3.x (approved 2026-07 for frontend styling)
- GSAP 3.x (approved 2026-07 for UI motion only)
- Recharts (charting; approved in development plan v2 to replace hand-rolled SVG charts)
- GitHub Pages deployment
- `VITE_API_BASE_URL` for backend URL

Tailwind may be used for utility styling, component layers, and design tokens. GSAP may be used only for
non-essential UI transitions and must respect reduced-motion preferences. Do not use GSAP for financial
logic, report generation logic, data fetching, persistence, or any behavior that changes investment
recommendations.

Do not add MUI, Chakra, Bootstrap, Next.js, or other UI frameworks unless the user explicitly approves an AGENTS.md update.

### Backend

- Python 3.10
- FastAPI
- Uvicorn
- supabase-py
- openai Python SDK v1.x
- pandas
- numpy
- pykrx
- yfinance
- pydantic v2.x
- tenacity
- python-dotenv

### Code Quality

- ruff
- black, line length 100
- pytest
- ESLint + Prettier (frontend, approved in development plan v2)
- Vitest + React Testing Library (frontend tests, approved in development plan v2)
- GitHub Actions CI workflow must run: `pytest backend/tests`, `ruff check .`, `black --check .`, frontend lint/test/build

### Forbidden Technical Analysis Libraries

Do not use:

- `ta`
- `pandas-ta`
- `TA-Lib`
- `finta`
- any other technical-analysis library

All technical indicators must be implemented from scratch using pandas and numpy in `backend/app/services/technical_analysis_service.py`.

---

## Allowed External Services

Only these external services are allowed:

```text
- OpenAI API                  (LLM)
- Supabase                    (database, auth-disabled unless explicitly approved later)
- Neon                        (PostgreSQL database replacing Supabase; user-approved 2026-12-12; backend connects with DATABASE_URL)
- Render                      (legacy backend rollback hosting; paid tier upgrade pre-approved when a phase requires it)
- Oracle Cloud Always Free    (backend hosting replacement for Render only; Supabase remains the database unless explicitly approved later)
- Let's Encrypt               (TLS certificate issuance for the Oracle-hosted backend only)
- GitHub Pages                (frontend hosting)
- GitHub Actions              (CI, deployment, weekly candidate refresh and manual dispatch)
- pykrx                       (KR market data)
- yfinance                    (US/ETF/FX market data)
- GDELT DOC 2.0 API           (news/trend context)
- SEC EDGAR public data       (free, read-only submissions/companyfacts JSON, structured filing
                               XML, official Archives complete-submission text, and N-PORT data)
- FRED API                    (free, read-only macroeconomic observations; backend API key required)
- Telegram Bot API            (notification channel, Phase 9; user must provide bot token via backend env var)
- Toss Invest Open API        (holdings sync; staged execution development approved 2026-09-10)
```

Toss Invest Open API exception (approved 2026-06):

- Operating integration remains read-only account and holdings synchronization; staged execution
  development is governed by the 2026-09-10 authorization below.
- Approved 2026-09-10: include KRW/USD `cashBuyingPower` from
  `GET /api/v1/buying-power?currency=KRW|USD` solely for read-only available-cash sync.
  Label it "토스 가용 현금" (cash-based buying power, not actual deposits/withdrawable cash)
  and include it in portfolio CASH totals. No execution-related use is permitted.
  Migration 025 extends reconciliation to CASH:KRW and CASH:USD; fetch and validate both
  currencies before atomically saving stocks and cash. Preserve all assets on any fetch failure.
- API-linked assets must be visibly marked separately from manually entered assets.
- Approved 2026-09-10: after a valid full holdings sync, delete absent or zero-quantity Toss-linked
  assets only for the synchronized account. Preserve manual assets, other accounts, historical
  reports, strategies, performance logs, recommendation cycles, and portfolio snapshots. Migration
  024 replaces the reconciliation function; existing strategy asset links use ON DELETE SET NULL.
  Failed or invalid sync responses must not delete assets.
- Manual assets must remain supported so the user can delete duplicates after sync review.
- Toss credentials must live only in backend environment variables or `.env`, never in frontend code, localStorage, Supabase, GitHub Pages, or committed files.
- The original read-only restriction is superseded only for the staged development scope below. Operating holdings synchronization remains read-only and must not invoke execution endpoints.

SEC EDGAR and FRED exceptions (approved 2026-07):

- SEC access is read-only and restricted to `data.sec.gov`, approved `www.sec.gov` ticker mapping
  files, and official `www.sec.gov/Archives` filing artifacts.
- Direct retrieval and parsing of SEC JSON/XML and complete-submission SGML/text, including markup
  normalization inside that official submission artifact, is allowed. Browser automation, rendered
  page crawling, issuer-site scraping, SEC index-page scraping, and third-party mirrors remain
  forbidden.
- SEC requests must declare `SEC_EDGAR_USER_AGENT`, stay at or below 5 requests per second
  application-wide, cache immutable accession documents, use bounded retries/backoff, and fail
  closed on missing or malformed data.
- SEC N-PORT holdings and flow data must display its filing period and disclosure delay. It must not
  be presented as current or daily ETF flow.
- FRED access is read-only, restricted to allowlisted macro series over HTTPS JSON, and requires
  `FRED_API_KEY` in backend environment variables.
- FRED observations must preserve series id, units, observation date, retrieval time, and
  revision/vintage metadata where available. FRED data is historical evidence, not a guaranteed
  forecast.
- User-facing FRED-backed results must state: "This product uses the FRED® API but is not endorsed
  or certified by the Federal Reserve Bank of St. Louis."

2026-06 decision: the user approved paid tiers and additional services in principle.
Paid upgrades of already-allowed services (Render, Supabase, OpenAI usage) may proceed
when a roadmap phase requires them; record the change in README. Entirely new providers
(paid market data APIs, email providers, additional LLM providers, vector databases,
file storage) are allowed in principle but the specific provider and cost must be
confirmed with the user before implementation and added to this list.

Still requiring case-by-case approval before implementation:

- specific paid market data APIs
- email/push providers other than Telegram
- external cron/ping services
- alternative LLM providers
- Supabase Auth login flow (Phase 7/10 decision)

---

## Security Model

### Current Security

AlphaPilot remains single-user.

Current access control:

- Scheduler endpoints use `SCHEDULER_SECRET`.
- Normal API endpoints use `API_ACCESS_TOKEN`.
- The frontend asks the user to enter `API_ACCESS_TOKEN` and stores it in browser `localStorage`.
- `API_ACCESS_TOKEN` is not embedded in the frontend bundle.
- Supabase service role key is server-side only.

This is an MVP access gate, not production-grade authentication.

### Security Rules

1. Never commit `.env`.
2. Keep `.env` ignored by Git.
3. Never expose OpenAI keys, Supabase keys, or `SCHEDULER_SECRET` to frontend code.
4. CORS must allow only configured frontend origins.
5. API token and scheduler secret must be different values.
6. Do not add login/signup, user tables, `user_id`, or multi-user permissions unless the user explicitly approves the security model change.

### Future Security Decision

Before implementing stronger authentication, stop and ask the user to choose one:

```text
A. Keep single-user token gate
B. Add server-side password/session gate
C. Use Supabase Auth
```

Choice C requires AGENTS.md update because MVP explicitly avoided Supabase Auth and multi-user flows.

---

## Environment Variables

### Backend Infrastructure Secrets

These live only in `.env` or hosting environment variables:

```env
APP_ENV=development
FRONTEND_ORIGIN=http://localhost:5173,http://127.0.0.1:5173

SUPABASE_URL=https://your-project.supabase.co
SUPABASE_SERVICE_ROLE_KEY=your-service-role-key
SUPABASE_ANON_KEY=your-anon-key

OPENAI_API_KEY=your-openai-api-key
SCHEDULER_SECRET=change-this-secret
API_ACCESS_TOKEN=change-this-user-token
TELEGRAM_BOT_TOKEN=your-telegram-bot-token
TELEGRAM_CHAT_ID=your-telegram-chat-id
TOSS_INVEST_CLIENT_ID=your-toss-invest-client-id
TOSS_INVEST_CLIENT_SECRET=your-toss-invest-client-secret
TOSS_INVEST_ACCOUNT_ID=your-toss-invest-account-id
FRED_API_KEY=your-fred-api-key
SEC_EDGAR_USER_AGENT=AlphaPilot contact@example.com
SEC_EDGAR_CACHE_MAX_BYTES=1073741824
```

### Application Defaults

These may exist in `.env.example`, SQL defaults, and Pydantic settings models:

```env
DOMESTIC_REPORT_TIME=08:30
GLOBAL_REPORT_TIME=22:30
AI_PROVIDER=openai
OPENAI_MODEL=gpt-6-luna
RISK_PROFILE=balanced
CANDIDATE_HORIZON=medium
FRONTEND_TIMEZONE=Asia/Seoul
MARKET_DATA_PROVIDER_KR=pykrx
MARKET_DATA_PROVIDER_US=yfinance
STALE_DATA_BUSINESS_DAYS=2
USD_KRW_RATE=1400
TELEGRAM_NOTIFY_REPORT_COMPLETED=false
TELEGRAM_NOTIFY_TARGET_HIT=false
TELEGRAM_NOTIFY_STOP_HIT=false
TELEGRAM_NOTIFY_CYCLE_CLOSED=false
TELEGRAM_NOTIFY_DRIFT_WARNING=false
```

Runtime resolution order:

1. Supabase `settings` table row
2. `.env` value
3. Pydantic default

When changing an application default, update all relevant locations and add/update tests for consistency.

### Frontend

```env
VITE_API_BASE_URL=http://localhost:8000
```

Do not use `VITE_API_ACCESS_TOKEN` in the current implementation. The access token is entered by the user at runtime.

---

## Current Public API Contracts

### Health

```text
GET /health
```

### Assets

```text
GET    /api/assets
POST   /api/assets
PUT    /api/assets/{asset_id}
DELETE /api/assets/{asset_id}
```

Supported markets:

```text
KR
US
ETF
CASH
```

### Candidate Assets

```text
GET    /api/candidates
POST   /api/candidates
PUT    /api/candidates/{candidate_id}
DELETE /api/candidates/{candidate_id}
```

### Portfolio

```text
GET /api/portfolio/summary
```

Must include:

```text
total_market_value
total_cost
total_profit_loss
total_return_rate
domestic_value
global_value
cash_value
base_currency
usd_krw_rate
asset_allocation
asset_returns
value_history
latest_report_summary
```

### Reports

Scheduler-protected:

```text
POST /api/reports/domestic/generate
POST /api/reports/global/generate
```

User-token protected:

```text
POST /api/reports/domestic/manual-generate
POST /api/reports/global/manual-generate
GET  /api/reports/manual-jobs/{job_id}
GET  /api/reports/latest
GET  /api/reports
GET  /api/reports/{report_id}
```

Manual report generation must be asynchronous from the frontend perspective:

- return a job id quickly
- keep existing reports visible
- poll job status
- refresh latest report after completion

Report jobs are persisted in Supabase `report_jobs`.

Report history listing retains `id`, `report_type`, `title`, `summary`, `content`, `created_at`,
and `report_inputs.ai_generation`, without transferring every historical raw input snapshot.
Optional `report_type` and `limit` (1–100) bound history reads. For older rows pass both
`before_at` (timezone-aware) and `before_id` from the last row. Ordering is newest first by
`created_at`, then `id`. Requests without parameters return the complete array.
The existing report detail and latest-report endpoints retain full `report_inputs`. The frontend
loads the selected report's detail to preserve historical ticker data-quality information.
This read-path optimization must not rewrite stored reports or remove historical content/strategies.

### Performance

```text
GET /api/performance-logs
```

With optional `report_id` (UUID), return only the matching ticker/action pairs and their
1d/5d/20d returns for the displayed report. Within the newest 500 logs, use the newest
matching row linked to that report or with no linked report. Preserve null returns.

### Recommendation Cycles

```text
GET /api/recommendation-cycles
```

With `recent_hits=true`, return at most three target/stop hits from the newest 500 cycles
whose close was within the last seven days, ordered by close time descending. Both dashboard
filters require additive migration 029 on the backend database before deploying the new backend.
Unfiltered calls retain their history response for other screens.

### Notifications

```text
GET  /api/notifications
POST /api/notifications/{notification_id}/read
POST /api/notifications/read-all
```

### Signal Quality

Scheduler-protected:

```text
POST /api/candidate-universe/refresh
```

User-token protected:

```text
POST /api/backtests/rules/run
GET  /api/signal-models/evaluation
```

The signal-model evaluation endpoint is read-only and research-only. It must not expose mutation,
automatic promotion, scheduling, or trading behavior. Scheduled reports are official future shadow
samples; manual reports may store input lineage only. The evaluation window is fixed at 12 weeks.

### AI Advisory

User-token protected and manual-request only:

```text
GET  /api/advisory/status
POST /api/advisory/jobs
GET  /api/advisory/jobs/{job_id}
GET  /api/advisory/analyses
GET  /api/advisory/analyses/{analysis_id}
```

Supported analysis types:

```text
undervalued_us_stocks
etf_rebalancing
post_earnings_opportunities
ai_beneficiaries
high_dividend_etfs
sec_filing_risk
etf_overlap
sector_outlook
profit_taking_review
high_upside_speculative_stocks
```

AI advisory requests must be asynchronous, persisted, traceable to evidence, and manual only. Missing
or stale source data must produce `data-limited`, `insufficient_data`, or an unavailable result rather
than fabricated facts. `GET /api/advisory/status` must distinguish migration availability from OpenAI
narrative configuration. Existing `ReportContent` remains unchanged.

### Settings

```text
GET  /api/settings
POST /api/settings
```

### System Status

```text
GET /api/system/status
```

For each market the scheduler section shows the latest due weekday slot in KST and the last
`generation_source=scheduled` job received for that market between the slot and the status check.
Use job creation for receipt and the completed job's last update for completion. Show whole minutes
from slot to receipt. A completed run is late if receipt missed the scheduled minute or completion
exceeded the six-hour grace period. Without a receipt, show pending through the grace period and
missing thereafter. A failed lookup is unavailable. App-initiated manual reports do not satisfy a slot.

---

## Authoritative Report Models

The stored report JSON must validate against `ReportContent`.

```python
from typing import Literal, Optional
from pydantic import BaseModel, Field, ConfigDict


class AssetStrategy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str
    name: str
    current_price: Optional[float] = None
    action: Literal["BUY", "HOLD", "REDUCE", "SELL", "WATCH"]
    confidence: int = Field(ge=0, le=100)
    buy_range_low: Optional[float] = None
    buy_range_high: Optional[float] = None
    sell_range_low: Optional[float] = None
    sell_range_high: Optional[float] = None
    target_price: Optional[float] = None
    stop_loss: Optional[float] = None
    reasoning: str
    risk: str
    invalidation_condition: str
    confidence_detail: Optional[dict] = None
    position_sizing: Optional[dict] = None


class MarketSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str
    key_indices: list[dict] = Field(default_factory=list)
    macro_factors: list[str] = Field(default_factory=list)


class PortfolioSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_market_value: Optional[float]
    total_return_rate: Optional[float]
    risk_level: Literal["low", "medium", "high"]
    allocation_comment: str


class ReportContent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    report_type: Literal["domestic", "global"]
    generated_at: str
    market_summary: MarketSummary
    portfolio_summary: PortfolioSummary
    key_risks: list[str] = Field(default_factory=list)
    opportunities: list[str] = Field(default_factory=list)
    asset_strategies: list[AssetStrategy] = Field(default_factory=list)
    disclaimer: str
```

The 2026-09-10 delegated implementation permits null valuation fields when current quotes are
incomplete; required keys remain present and data-limited context must be shown. Do not convert
unknown portfolio values to zero. If news/trend information is used, fold it into `summary`,
`macro_factors`, `key_risks`, `opportunities`, `reasoning`, or `risk`.

---

## Current Database Baseline

Existing Supabase tables:

- `assets`
- `reports`
- `strategies`
- `settings`
- `performance_logs`
- `candidate_assets`
- `report_jobs`
- `portfolio_snapshots`
- `recommendation_cycles`
- `market_data_cache`
- `candidate_universe`
- `notifications`
- `signal_model_versions`
- `signal_model_assignments`
- `signal_model_evaluation_runs`
- `signal_model_evaluation_observations`
- `signal_model_report_links`

Migration 017 adds these advisory tables when manually applied:

- `advisory_jobs`
- `advisory_analyses`
- `advisory_capabilities`

Migration 020 expands the existing advisory analysis-type constraints to allow
`profit_taking_review` and adds the `advisory_capabilities` marker used for read-only capability
status checks. It does not remove or rewrite existing advisory rows.

Migration 021 expands those constraints and capability markers to allow
`high_upside_speculative_stocks`. The workflow is restricted to US-listed public equities, excludes
private startups, treats all outputs as `WATCH`, and presents relative upside-evidence and downside-
risk scores rather than jackpot probability or expected return.

Existing additive settings columns:

- `candidate_horizon`
- `usd_krw_rate`
- target allocation, rebalance, risk-per-trade, and cost-rate columns from migration 011
- Telegram event opt-in columns from migration 013

Signal-model lineage tables are introduced by additive migration 016. It seeds the immutable current
champion only; it must not seed a challenger, evaluation run, promotion decision, or automatic workflow.

Do not alter or remove existing columns without explicit approval. New tables must be introduced through migration files under:

```text
backend/app/db/migrations/
```

---

## Market Data Rules

Provider routing:

- `KR`: pykrx
- `US`: yfinance
- `ETF`: yfinance unless it is a KR ticker explicitly handled as KR
- `CASH`: no market data fetch

Market data result must include:

```text
provider
last_trading_date
is_stale
data_quality_note
```

Stale data threshold:

```text
business_days_since(last_trading_close, now_in_market_timezone) > stale_data_business_days
```

If data is stale or unavailable:

```text
action = WATCH
confidence = 0
reasoning = "data-limited"
```

Do not fabricate current prices.

---

## Technical Analysis Requirements

Maintain these indicators:

```text
SMA 5
SMA 20
SMA 60
SMA 120
EMA 12
EMA 26
RSI 14
MACD 12/26/9
MACD signal
Bollinger Band 20, 2 sigma
Volume change rate, 5-day MA vs 20-day MA
20-day high/low
Trend score
```

Technical score must remain 0-100 with this weighting unless explicitly approved:

```text
Trend:          30
Momentum:       25
Volume:         15
Volatility:     15
Price position: 15
```

Score interpretation:

```text
80-100: strong bullish setup
65-79:  bullish but needs confirmation
50-64:  neutral / watch
35-49:  weak / reduce risk
0-34:   bearish / sell or avoid
```

---

## Strategy Actions

Only these action values are allowed:

```text
BUY
HOLD
REDUCE
SELL
WATCH
```

For non-owned candidate ideas:

- `BUY` means risk-managed new entry candidate.
- `WATCH` means attractive enough to monitor but not yet an entry.
- Avoid `HOLD` for non-owned candidates in user-facing output.

Each strategy must include:

- action
- confidence
- entry or watch range
- target price
- stop-loss
- reasoning
- risk
- invalidation condition

---

## AI Report Generation

OpenAI is the default AI provider.

Model selection:

1. `settings.ai_model`
2. `OPENAI_MODEL`
3. Pydantic default

Current default:

```text
gpt-6-luna
```

GPT-6 Luna report and advisory requests use `reasoning_effort=xhigh`, validated against the
operating API. Do not send `temperature`. The API rejected `max` on 2026-09-30 despite
model documentation listing it. Preserve existing GPT-5.6 `max` options and custom models.
At startup upgrade only previous defaults `gpt-5.4-mini` and `gpt-5.6-luna`.

Fallback:

- If OpenAI fails after retries, generate a technical-only report.
- If OpenAI output fails Pydantic validation twice, generate a technical-only report.
- Technical-only confidence is capped at 60.
- Add `"AI reasoning unavailable for this report"` to `key_risks`.

Do not call a different AI provider unless explicitly approved and added to this file.

---

## Scheduler Requirements

As approved on 2026-12-07, run the two weekday report schedules on the operating Oracle VM
using systemd calendar timers. Use the same authenticated scheduler API as before and check
local backend health first. Keep the GitHub report workflows available for explicit manual
dispatch only. GitHub Actions still schedules the weekly candidate-universe refresh.

- Domestic generation starts at 08:20 Asia/Seoul. Target notification by 08:30 KST.
- US generation starts at 08:50 America/New_York. Target notification by 09:00 Eastern.
  The timer follows US daylight saving time automatically.
- These are weekday schedules for normal market hours. Both allow ten minutes for report
  generation and notification. While the VM is offline a missed slot is not replayed at boot.
- Display the latest due market-local weekday slot in KST. The existing report time fields
  remain compatible with old settings records. The installed timers govern actual delivery.

Do not add external ping or cron services without explicit approval.

---

## Frontend Product Requirements

Maintain these pages:

- Dashboard
- Assets
- Reports
- Settings
- Status

Frontend priorities:

- mobile-friendly layout
- readable Korean UI
- compact strategy summaries
- expandable details
- visible risk controls
- clear loading, background refresh, and generation status
- no decorative UI framework presets; Tailwind/GSAP usage must stay consistent with AlphaPilot's product UI

Dashboard must show:

- total portfolio value in KRW
- total profit/loss
- total return rate
- domestic/global/cash allocation
- asset allocation
- 1-day change
- daily value/profit chart
- latest report summary
- top opportunities
- key risks

Reports must show:

- latest domestic/global report
- historical report list with pagination or collapsed list
- owned strategies
- additional candidate strategies
- strategy action
- confidence
- buy/watch range
- target price
- stop loss
- period returns when available
- performance tracking

---

## Post-MVP Roadmap

### Phase 1: Operational Reliability

Status: implemented.

Goal: Make report generation observable and reliable.

Implemented baseline:

- `report_jobs` Supabase table
- persisted manual report job status
- report generation step timing
- failure reason categories safe for UI
- recent job visibility in Status page
- latest report schedule guidance in Status page

Do not add a separate worker, queue service, or external scheduler unless the user explicitly approves a new architecture.

### Phase 2: Portfolio Snapshots

Status: implemented.

Goal: Make dashboard history real, not inferred only from current price history.

Implemented baseline:

- `portfolio_snapshots` table
- daily portfolio total value
- daily cost basis
- cash value
- domestic/global/ETF allocation
- dashboard chart backed by snapshots

Decision: snapshots are saved when report generation completes. If fewer than two snapshots exist, dashboard history may fall back to market-data-derived history.

### Phase 3: Recommendation Lifecycle Tracking

Status: implemented.

Goal: Track whether recommendations are useful over time.

Implemented baseline:

- `recommendation_cycles` table
- start date
- ticker
- report type
- action
- target horizon
- entry/reference price
- target price
- stop loss
- status: active, hit_target, hit_stop, expired, superseded
- 1d/5d/20d/60d returns

Rules:

- Repeated same ticker/horizon/action does not reset an active cycle.
- A new cycle starts when action changes, target/stop changes by at least 5%, horizon changes, or the prior cycle is closed.
- Current `performance_logs` remains preserved and runs in parallel.

### Phase R (Track R): Structural Refactoring and Quality Infrastructure

Status: implemented (2026-06).

Goal: Remove structural debt before feature expansion. Behavior-preserving; public API contracts unchanged.

Implement:

- split `backend/app/services/report_service.py` into `report/` package: pipeline orchestration, candidate screener, prompt builder, persistence, tracking (performance/cycle backfill)
- single `app/utils/tickers.py` (normalize/infer market) and `app/utils/labels.py` (Korean labels); remove duplicates
- backfill efficiency: query only unevaluated rows; reuse price history per ticker
- persist intraday market data cache in Supabase (`market_data_cache`, additive migration)
- replace plain token comparison with `secrets.compare_digest`
- frontend: shared `src/utils/formatters.js`; split `Reports.jsx` and `Dashboard.jsx` into sub-components; ErrorBoundary, retry, skeleton loaders; API client timeout/cold-start retry; UI strings to constants module (no i18n library)
- frontend tooling: ESLint, Prettier, Vitest + React Testing Library
- replace hand-rolled SVG/CSS charts with Recharts
- add `.github/workflows/ci.yml` running backend and frontend checks

### Phase 4: Analysis Quality and Performance Feedback

Status: implemented (2026-06). Migrations 009 (sector columns) and 010 (report_inputs) required.

Goal: Feed accumulated `recommendation_cycles` outcomes back into confidence and transparency.

Implement:

- `GET /api/recommendation-stats`: win rate, average 5d/20d returns, sample size by action x horizon x score band
- new frontend performance-analysis view for those stats
- calibrated confidence: blend technical score with measured win rate once a band has >= 30 samples; otherwise keep current score and show an "uncalibrated (low sample)" badge
- confidence explanation breakdown (technical/news/history contributions)
- sector/country/currency exposure summary (`sector` column on assets/candidates, additive; filled from yfinance info / pykrx sectors)
- concentration risk warnings (single asset >= 25%, single sector >= 40%, thresholds configurable)
- data-quality badges (freshness, provider, news availability)
- input snapshot stored with each report (`report_inputs` JSONB, additive)

Do not add new data providers without approval.

### Phase 5: Portfolio Decision Support

Status: implemented (2026-06) except sell/reduce condition checklist, which is folded into the
Phase 6 action briefing. Migration 011 (allocation/cost settings columns) required.

Goal: Move from reports to actionable portfolio management without execution.

Implement:

- ATR(14)-based stop-loss/target in `StrategyService` (replace fixed percentages; ATR implemented from scratch in `technical_analysis_service.py`)
- target allocation settings (domestic/global/cash %, per-asset cap; additive `settings` columns)
- rebalance drift card and suggestions (threshold default 5 percentage points); drift context passed to the LLM
- cash deployment suggestions
- position sizing guidance as decision support only: fixed-fractional amount ranges, never share counts or order tickets
- fee/tax-aware return estimates (commission, KR transaction tax, FX spread from settings)
- sell/reduce watchlist and condition-based checklist

Forbidden:

- order tickets
- order preview
- broker linking
- trade execution
- automatic rebalance

### Phase 6: UX and Mobile Polish

Status: implemented (2026-06). The service worker caches static assets only; offline last-report
viewing relies on the existing localStorage API cache (tokens never enter SW caches).

Goal: Make daily use comfortable on mobile.

Implement:

- "today's actions" briefing card on dashboard (stop/target hits, drift warnings, new BUY candidates, stale data)
- report diff view versus the previous report (action changes, confidence changes, added/removed candidates)
- mobile-first report cards with sorting
- faster cached first paint
- improved empty/loading/error states
- PWA install support (manifest + service worker caching static assets and the latest report; no external services)
- CSV import/export for assets

Web Push or any external notification channel requires approval (see Phase 9).

### Phase 7: Security Upgrade

Goal: Improve access control if the user decides AlphaPilot should be less exposed.

Requires user decision:

- token gate
- server-side password/session (recommended if staying single-user)
- Supabase Auth (choose this directly if Phase 10 multi-user is intended)

Do not implement until selected.

### Phase 8: Signal Quality Engine

Status: implemented (2026-06). Migration 012 (candidate_universe) required.

Goal: Improve the quality of candidate screening and validate strategy rules with evidence.

Implement:

- move hardcoded `CANDIDATE_UNIVERSE` to a `candidate_universe` table (seed migration); periodic refresh job from pykrx market-cap ranks and major yfinance ETFs (no new external services)
- offline rule backtest service validating score-to-action rules on historical prices; results shown in the performance-analysis view, clearly labeled as simulation, never as execution
- dividend/earnings calendar for owned assets within yfinance capabilities, surfaced in report risks/opportunities and dashboard

### Phase 9: Notification Center

Status: implemented (2026-06). Migration 013 (notifications and Telegram opt-in settings)
required.

Goal: Surface important events without requiring the user to open every report.

Implement:

- `notifications` table (additive): report completed, target/stop hit, cycle closed, drift warning; populated during scheduled report generation
- in-app notification badge and list with read state
- Telegram Bot API delivery for the same events (approved 2026-06): backend env vars `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`, opt-in per event type in settings, graceful no-op when unset

Other external channels (email, Web Push) still require provider-specific approval before implementation.

### Phase 10 (Optional): Multi-User / Commercialization

Status: design documented only in `docs/phase10_multi_user_design.md`; no implementation.

Goal: Convert AlphaPilot into a multi-user (potentially paid) service. Design-only until explicitly approved.

Requires before any implementation:

- explicit user approval and a major AGENTS.md revision
- security model C (Supabase Auth), `user_id` on all tables, RLS
- hosting/cost plan (Render paid tier, per-user OpenAI budget caps)
- legal review of Korean investment-advisory regulation

Do not implement any part of this phase without approval.

### AI Advisory (Manual Analysis)

Status: the original eight-workflow baseline is implemented and deployed (2026-07). Migration 017 was
applied to the operating Supabase project, and Bundle A operational verification completed on
2026-07-17. Follow-up Bundle B
(persistent SEC accession cache and advisory job recovery) and Bundle C (eight dedicated result views
and active-job browser recovery) were implemented, deployed, and operationally verified on
2026-07-17. The 2026-07-18 follow-up adds a one-job in-process runner, a 1GB default persistent SEC
cache byte cap with status metrics, inline advanced request forms, `gpt-5.6-luna` as the application
default, lazy-loaded frontend pages, and a 30-stock curated US equity universe.

The ninth `profit_taking_review` and tenth `high_upside_speculative_stocks` workflows are
implemented. Their database capabilities and persisted job-to-analysis links were verified on
2026-11-22. New installations require migrations 020 and 021 respectively.

Goal: provide the ten manual analysis workflows defined in `docs/ai_advisory_plan_2026_07.md`
without automatic trading, order tickets, or unsupported factual claims.

Implement:

- persisted asynchronous advisory jobs and analysis history
- deterministic calculations before OpenAI explanation
- evidence ids, source dates, providers, freshness, missing fields, and limitations
- the ten advisory analysis types listed in the public API contract
- Korean AI advisory tab with manual inputs, polling, history, and result tables
- bounded local-disk SEC accession cache with SHA-256 integrity checks and atomic writes
- periodic advisory job heartbeat and single-process startup recovery without an external worker
- one-job bounded in-process execution with queue-depth status, without an external queue service
- dedicated Korean result views for all ten analysis types with evidence-safe links
- inline advanced request inputs and severity-aware partial/data-limited notices

SEC EDGAR, FRED, delayed SEC N-PORT data, and clearly labeled yfinance ETF-flow proxies were approved
in 2026-07. Exact current/daily ETF flows, analyst consensus, and unfiled transcripts still require
separate provider-specific approval.

---

## Post-MVP Development Order

Follow this order unless the user explicitly changes priority:

1. Update AGENTS.md and roadmap document. Done.
2. Persist manual report jobs in Supabase. Done.
3. Add report generation step timing and status UI. Done.
4. Add portfolio snapshots. Done.
5. Replace dashboard history with snapshot-backed history. Done.
6. Design and implement recommendation lifecycle tracking. Done.
7. Track R refactoring: backend report package split, shared utils, frontend component split, ESLint/Prettier/Vitest, Recharts, CI workflow.
8. Phase 4: recommendation stats API/view, calibrated confidence, exposure/concentration analysis, data-quality badges.
9. Phase 5: ATR-based risk levels, target allocation and rebalance drift, position sizing guidance, fee/tax-aware returns.
10. Phase 6: today's-actions briefing, report diff view, mobile cards, PWA, CSV import/export.
11. Phase 8: candidate universe table and refresh, rule backtest service, dividend/earnings calendar.
12. Phase 9: in-app notification center.
13. Decide and implement stronger security (Phase 7) if approved; Phase 10 only with explicit approval.
14. Complete the eight manual AI advisory workflows and deploy migration 017. Done.
15. Implement the independent profit-taking review workflow and deploy migration 020. Done.

Each step must include:

- focused implementation
- tests for service/API changes
- README update when setup, behavior, or limitations change
- Conventional Commit
- push after successful checks if deployment is expected

---

## Testing Requirements

Backend service modules must have pytest coverage with external calls mocked.

Minimum coverage to preserve:

- auth middleware
- asset CRUD
- candidate asset CRUD
- settings defaults
- portfolio summary
- market data routing and stale handling
- technical indicators
- OpenAI structured output
- AI validation retry
- technical-only fallback
- strategy generation
- report generation
- manual report job status
- performance tracking/backfill
- system status
- rate limiting

New post-MVP modules must add tests in `backend/tests/`.

Frontend (once Track R tooling lands): Vitest + React Testing Library tests are required for shared formatters, the API client, and any component containing filtering/sorting/calculation logic. UI-only presentational components may be excluded.

---

## Deployment Rules

Frontend:

- GitHub Pages
- GitHub Actions Pages workflow
- `VITE_API_BASE_URL` secret points to the active backend host
- GitHub Pages production builds must use an HTTPS backend URL to avoid browser mixed-content blocking

Backend:

- Oracle Cloud Always Free VM is approved as the active backend host replacing Render
- Supabase remains the database; do not migrate database storage to Oracle without explicit approval
- `deploy/oracle/` contains the Oracle VM systemd/nginx deployment files
- `render.yaml` remains as a legacy rollback config
- required secrets must be set in the Oracle VM environment file, never committed

Database:

- Supabase Free PostgreSQL
- migrations are run manually through SQL Editor for MVP/post-MVP unless a migration runner is explicitly approved

Scheduler:

- Oracle VM report timers and GitHub Actions weekly candidate refresh
- no external cron/ping service

---

## README Requirements

README must document:

- Korean usage instructions
- architecture
- local setup
- backend environment variables
- frontend environment variables
- Supabase setup and service-role risk
- Oracle Cloud Always Free backend deployment
- Render rollback notes
- GitHub Pages deployment
- Oracle VM report timer setup and GitHub Actions candidate scheduler setup
- manual report generation behavior
- security scope
- single-user limitation
- no automatic trading
- GitHub Actions cron drift
- Render rollback cold start
- Oracle VM operation and TLS renewal responsibilities
- GDELT limitations
- free market data limitations
- any new migration files

---

## Completion Definition for Post-MVP Steps

A post-MVP step is complete when:

1. The requested behavior works locally or is mocked if external setup is required.
2. Tests are added or updated.
3. Required commands pass.
4. README or setup instructions are updated if needed.
5. No unapproved external services or libraries were added.
6. Any trading-related development complies with the staged authorization below; no live execution was activated without explicit activation approval.
7. Changes are committed with a Conventional Commit.
8. Deployment changes are pushed when the user expects the hosted site to update.


## Staged Autonomous Operation Authorization (approved 2026-09-10)

The user explicitly approved revising this document and starting implementation toward autonomous
operation and improved profitability. This section overrides historical blanket prohibitions on
trading development in this document **only for this new roadmap**. Existing Phase 5 decision-support
and manual advisory behavior remains unchanged. No profit or best-performing strategy is guaranteed.

- Approved broker: Toss Invest. Official documentation at https://developers.tossinvest.com/llms.txt
  and https://openapi.tossinvest.com/openapi-docs/latest/openapi.json describes order creation,
  modification, cancellation and order/account queries. Verify the current official contract before
  implementing each integration; documentation availability does not establish this account's
  entitlement, market access, or production readiness.
- Start with measurement correctness, data quality, reproducible evaluation and strategy validation.
  Follow with offline execution simulation, isolated broker integration, supervised limited operation,
  and only then bounded autonomous operation. Simulation must be clearly labeled and cannot be
  presented as an actual account return or real execution.
- Local execution-component development and mock contract tests are approved. New public API contracts,
  database schemas and security-model choices remain subject to the existing explicit-approval rules.
  No new broker, service or dependency is approved by this amendment.
- Live order activation is NOT authorized by this development approval. Before activation, record the
  user's chosen account, allowed markets/assets, capital allocation, per-order/position limits,
  daily loss and maximum drawdown limits, operating hours and explicit live-mode approval. Resolve the
  stronger-authentication decision before exposing execution controls; the existing browser token gate
  must not silently become sufficient authorization for trading.
- Design execution to fail closed and default to disabled. Validate order idempotency, duplicate-request
  handling, uncertain responses, partial fills, cancel/replace races, broker/ledger reconciliation,
  stale-data rejection, emergency stop, loss-limit enforcement and auditability before live use.
  Do not retry an uncertain order submission blindly.
- Strategy changes and increases in capital/risk limits require human review; autonomous operation must
  not increase its own permissions or loss limits. Reports, advisory jobs and holdings sync must not
  acquire implicit execution side effects.
- Preserve credentials rules and historical data. Historical metric corrections require a reproducible
  comparison and preserved provenance; do not bulk rewrite operating outcomes as part of local tests.

Implementation and research baseline: `docs/profitability_research_plan_2026_09_10.md`.

### Delegated implementation decisions (approved 2026-09-10, follow-up)

The user authorized continuing the entire plan, making reversible decisions autonomously and
committing each verified task. For this roadmap this overrides routine approval gates for design,
additive local schemas, API/model changes, research configurations and security implementation.
Record decisions and their tradeoffs in the execution ledger and report them after implementation.
Existing production behavior must not silently change through unvalidated strategy promotion.
Stop for explicit approval before irreversible effects, including live financial orders, destructive
data changes or non-refundable purchases. Development authorization does not activate live orders.
Use existing approved providers and dependencies where adequate; any new choice must be documented.

### Account ledger storage and statement ingestion (2026-09-11)

The user approved the non-destructive ledger storage and statement connection bundle.
Migration `026_add_account_ledger.sql` is additive and independent of all existing asset,
report, performance and holdings-sync tables. It introduces `ledger_accounts`,
`ledger_import_runs`, `ledger_source_records`, `ledger_import_sources`, `ledger_events`,
`ledger_import_results`, `ledger_reconciliation_runs`, and `ledger_postings`.
All eight tables are append-only, enable RLS, and allow only server-side service-role
SELECT/INSERT; no frontend or authenticated/anon direct access is granted.

Internal service-role RPCs are `ledger_capture_import`, `ledger_publish_import`,
`ledger_read_account`, and `ledger_save_reconciliation`. No public FastAPI route or
scheduler is added. Source capture and event publication use separate atomic transactions.
Same event/revision content may be observed again later without replacing the first
observation; earlier observation times or changed content require explicit review/revision.
Reconciliation results and postings are versioned per run, not updated in place.

Only explicitly mapped UTF-8 CSV statements are supported initially. Real Toss statement
files were unavailable on 2026-09-11; broker-specific CSV/XLSX/PDF support is not verified.
Original files and exact mapping bytes remain in Git-ignored `backups/ledger_statements`
(or another directory beneath `backups`). The database receives source hashes/row metadata
and allowlisted normalized events, never raw documents, arbitrary memo fields or credentials.
The CLI defaults to local validation; `--persist` explicitly opts into server-side storage.
Schema/CSV validation is not economic verification: default quality is provisional,
coverage remains false, and return/realized-profit calculations remain unavailable.
Operating migration application and real-statement reconciliation must be reported separately
from successful disposable PostgreSQL tests. See `docs/account_ledger_storage_2026_09_11.md`.

### Ledger recovery reviews (approved 2026-09-23)

The user requested recovery bundle 1, push and deployment. Additive migration 027 adds
append-only `ledger_reviews` and server-only `ledger_record_review` / `ledger_read_review_state`
RPCs. Server timestamps and expected-revision checks preserve history and reject conflicting
concurrent decisions. A shared account lock also serializes new event insertions.
Import resolution requires a validated replacement of the same document and row count.
Reopen appends history. Cross-document equivalent financial rows are duplicate candidates;
only explicit duplicate/distinct decisions affect replay. Decisions bind immutable event
revisions and apply only to selected as-of heads at or before known_at. Earlier and later
revisions may be reviewed independently; stale decisions do not exclude new revisions.
Contradictions and unreviewed candidates keep replay incomplete. No review upgrades evidence
quality, verifies full coverage, or activates returns or live trading.

Original-file backup/verify/restore uses standard-library ZIP and SHA-256 with strict
path/type/filename/size checks. Restore fully verifies before reserving a new directory under
Git-ignored backups. It never overwrites existing files/directories; interrupted copies retain
the partial new destination and require a different destination on retry. Backups are private,
unencrypted local files. No external storage service or scheduler is added.
See `docs/ledger_recovery_2026_09_23.md` for CLI contracts and deployment verification.

### Database direct-access hardening (approved 2026-09-23)

Migration 028 enables RLS on the 20 existing application tables and revokes client
access to public tables/sequences. FastAPI continues to use service_role; no direct
frontend database access or Supabase Auth flow is introduced. Ledger SELECT/INSERT-only
permissions and immutable triggers remain unchanged. Four legacy signal trigger functions
become server-only with a fixed trusted search_path.

New postgres-owned public objects must not automatically grant anon/authenticated access.
Postgres-owned functions require explicit execution grants (the implicit global PUBLIC
EXECUTE default is removed). Supabase-managed owner defaults are outside this migration.
Future migrations must enable RLS and explicitly review server permissions, including when
created under a different owner. See `docs/database_access_hardening_2026_09_23.md`.

### Operating ledger preparation (approved 2026-09-23)

The local `prepare_account_ledger.py init/check` workflow creates incomplete templates and
checks explicitly supplied CSV mappings, statement periods, balance evidence hashes and
reconciliation. It never opens the database, reads credentials, calls a broker or persists
events. `ready_for_review` is a local preparation result, not source authenticity, complete
coverage, production reconciliation or authorization to persist. Empty/unknown amounts stay
null until supplied; buying power is not settled cash. Original files and existing output
directories are not overwritten. See `docs/ledger_operating_preparation_2026_09_23.md`.

### Operating ledger storage preview (approved 2026-09-29)

`prepare_account_ledger.py preview` compares supplied material with an atomic account-scoped
`ledger_read_review_state` snapshot. Offline `--snapshot` never loads credentials; explicit
`--read-operating --expected-project-id` uses server-side credentials and GET RPC only.
Missing/malformed evidence prevents operating reads. Local projection differences may be
re-evaluated against existing events, preserving correction chains and review decisions.
The preview detects idempotent imports, re-observations, revision conflicts, pending imports,
unreviewed duplicates, broken corrections and combined balance residuals. It never publishes
imports, records reviews or changes existing data. Snapshot hashes bind review evidence, not
authorization. Refresh before actual persistence. No schema, broker calls or trading are added.
See `docs/ledger_storage_preview_2026_09_29.md`.

### Read-only Toss order evidence collection (approved 2026-09-29)

The internal `TossOrderEvidenceReader` may call only GET order-list and order-detail endpoints for an
explicit configured account and CLOSED date range. It reads all OPEN orders without a date filter and
all CLOSED cursor pages with a one-day start overlap, and may refresh explicitly known open order ids.
It returns raw list pages and cumulative execution observations only. It must not infer individual
fills, replacement links, missing fees/taxes, cash flows, settlement balances, or performance.

The evidence packet is local and non-persistent: no public FastAPI route, scheduler, operating DB
write, or frontend is added. Tokens, authorization headers and raw `accountNo` values must not enter the
packet. Unknown statuses are preserved and quarantined; malformed data, account mismatch and
non-progressing pagination fail closed. API pagination completion never upgrades economic coverage,
which remains false until statements and balance evidence reconcile. The reader shares an in-process
token/read lock with holdings sync because issuing a new token invalidates the previous token. This is
not cross-process coordination. No live account request or order mutation is authorized by this scope.
See `docs/toss_ledger_capabilities_2026_09_11.md`.

### Published BUY recommendation scorecard (2026-12-07)

Authenticated `GET /api/recommendation-stats/buy-scorecard` reads migration 035's service-role-only
evidence snapshot. The Performance page requests this 90-day historical study on demand. Retain
original-decision linkage, in-app publication timing, same-market ETF session alignment, original
entry range, independent 5/20-session overlap control, cost assumptions and exclusions.
This research workflow has no broker, persistence, scheduling or strategy promotion side effects.

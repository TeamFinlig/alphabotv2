
import { useEffect, useMemo, useState } from 'react'
import {
  Activity, LayoutDashboard, RadioTower, BrainCircuit, ChartNoAxesCombined,
  FlaskConical, ShieldCheck, History, ChartPie, Settings, Bell, Search,
  ChevronDown, Menu, X, ArrowUpRight, ArrowDownRight, CircleHelp,
  Zap, SlidersHorizontal, Plus, Play, Pause, LockKeyhole, Database,
  Wifi, Clock3, TrendingUp, CircleDot, CheckCircle2, AlertTriangle, Copy, Check
} from 'lucide-react'

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? ''

const getSelectedMarket = () => window.localStorage.getItem('alpha-bot-market') || 'R_50'
const marketUrl = (path: string) => {
  const separator = path.includes('?') ? '&' : '?'
  return `${API_BASE_URL}${path}${separator}symbol=${encodeURIComponent(getSelectedMarket())}`
}
const marketUrlForSymbol = (path: string, symbol: string) => {
  const separator = path.includes('?') ? '&' : '?'
  return `${API_BASE_URL}${path}${separator}symbol=${encodeURIComponent(symbol)}`
}

type Page = 'Overview' | 'Live Signals' | 'Strategies' | 'Market Analysis' | 'Backtesting' | 'Risk Manager' | 'Trade History' | 'Settings'
type Mode = 'Signals' | 'Automated'

type MarketTick = {
  symbol: string
  price: number
  epoch: number
  datetime: string
}

const nav: { label: Page; icon: React.ElementType }[] = [
  { label: 'Overview', icon: LayoutDashboard },
  { label: 'Market Analysis', icon: ChartNoAxesCombined },
  { label: 'Live Signals', icon: RadioTower },
  { label: 'Trade History', icon: History },
  { label: 'Settings', icon: Settings },
]

function App() {
  // Perform a real browser reload every 10 minutes while this dashboard is open.
  useEffect(() => {
    const reloadTimer = window.setInterval(() => window.location.reload(), 10 * 60 * 1000)
    return () => window.clearInterval(reloadTimer)
  }, [])

  const [page, setPage] = useState<Page>('Overview')
  const [mode, setMode] = useState<Mode>('Signals')
  const [strategy, setStrategy] = useState('ALPHA PULLBACK')
  const [mobileOpen, setMobileOpen] = useState(false)
  const [risk, setRisk] = useState(1)
  const [acknowledged, setAcknowledged] = useState(false)
  const [customName, setCustomName] = useState('My Momentum Strategy')
  const [showNewStrategy, setShowNewStrategy] = useState(false)

  // Live market data state
  const [feedConnected, setFeedConnected] = useState(false)
  const [latestTick, setLatestTick] = useState<MarketTick | null>(null)
  const [liveTickCount, setLiveTickCount] = useState(0)
  const [activeMarket, setActiveMarket] = useState(() => window.localStorage.getItem('alpha-bot-market') || 'R_50')
  const [marketSwitching, setMarketSwitching] = useState(false)

  // Fetch live Deriv market data every two seconds
  useEffect(() => {
    let active = true

    const loadMarketData = async () => {
      try {
        const [marketResponse, historyResponse] = await Promise.all([
          fetch(marketUrl('/api/market')),
          fetch(marketUrl('/api/market/history?limit=120'))
        ])

        if (!marketResponse.ok || !historyResponse.ok) {
          throw new Error('Market API request failed')
        }

        const [market, history] = await Promise.all([marketResponse.json(), historyResponse.json()])

        if (!active) return

        setFeedConnected(market.feed_connected === true)
        setLatestTick(market.latest_tick ?? null)
        setLiveTickCount(Array.isArray(history.ticks) ? history.ticks.length : 0)

      } catch (error) {
        if (active) {
          setFeedConnected(false)
          console.error('Unable to load live market data:', error)
        }
      }
    }

    loadMarketData()

    const interval = window.setInterval(loadMarketData, 2000)

    return () => {
      active = false
      window.clearInterval(interval)
    }
  }, [])

  const changeMarket = (symbol: string) => {
    if (symbol === activeMarket || marketSwitching) return
    if (symbol !== 'R_50' && symbol !== '1HZ75V') return

    window.localStorage.setItem('alpha-bot-market', symbol)
    setMarketSwitching(true)
    setActiveMarket(symbol)
    setFeedConnected(false)
    setLatestTick(null)
    setLiveTickCount(0)

    // Each browser sends its own selected symbol with every data request.
    // No server-wide market switch is performed.
    window.setTimeout(() => setMarketSwitching(false), 250)
  }

  const pageDescription = useMemo(() => ({
    'Overview': 'Your market intelligence and strategy workspace.',
    'Live Signals': 'Review qualified signals, evidence and validity windows.',
    'Strategies': 'Choose the built-in strategy or configure your own rules.',
    'Market Analysis': 'Explore market behaviour, features and volatility regimes.',
    'Backtesting': 'Evaluate strategies on chronological historical data.',
    'Risk Manager': 'Set account-level limits before enabling execution.',
    'Trade History': 'Audit signals, orders and settled outcomes separately.',
    'Settings': 'Manage account connections, permissions and preferences.'
  } as Record<Page, string>)[page], [page])

  const selectPage = (p: Page) => {
    setPage(p)
    setMobileOpen(false)
  }

  return (
    <div className="app-shell">
      <aside className={`sidebar ${mobileOpen ? 'sidebar-open' : ''}`}>
        <div className="brand">
          <div className="brand-mark"><Activity size={22} /></div>
          <div>
            <div className="brand-name">ALPHA <span>BOT</span></div>
            <div className="brand-sub">QUANTITATIVE INTELLIGENCE</div>
          </div>
          <button className="icon-btn mobile-close" onClick={() => setMobileOpen(false)}>
            <X size={19}/>
          </button>
        </div>

        <div className="workspace-label">WORKSPACE</div>

        <nav className="nav-list">
          {nav.map(({ label, icon: Icon }) => (
            <button
              key={label}
              className={`nav-item ${page === label ? 'active' : ''}`}
              onClick={() => selectPage(label)}
            >
              <Icon size={18}/>
              <span>{label}</span>
              {page === label && <span className="nav-active-dot"/>}
            </button>
          ))}
        </nav>

      </aside>

      {mobileOpen && (
        <button
          className="mobile-scrim"
          aria-label="Close navigation"
          onClick={() => setMobileOpen(false)}
        />
      )}

      <main className="main-area">
        <header className="topbar">
          <div className="topbar-left">
            <button className="icon-btn menu-btn" onClick={() => setMobileOpen(true)}>
              <Menu size={20}/>
            </button>
            <div className="breadcrumb">
              <span>Workspace</span>
              <b>/</b>
              <strong>{page}</strong>
            </div>
          </div>

          <div className="topbar-actions">
            <div className="connection-pill">
              <span className={`status-dot ${feedConnected ? 'green' : 'amber'}`}/>
              {feedConnected ? 'Live data connected' : 'Data feed disconnected'}
            </div>
            <button className="icon-btn" aria-label="Search">
              <Search size={18}/>
            </button>
            <button className="icon-btn notification" aria-label="Notifications">
              <Bell size={18}/>
              <i/>
            </button>
          </div>
        </header>

        <div className="content">
          <div className="page-heading">
            <div>
              <div className="eyebrow">ALPHA BOT / QUANTITATIVE INTELLIGENCE</div>
              <h1>{page}</h1>
              <p>{pageDescription}</p>
            </div>
            <div className="heading-market">
              <select
                aria-label="Select Deriv market"
                value={activeMarket}
                disabled={marketSwitching}
                onChange={(event) => changeMarket(event.target.value)}
              >
                <option value="R_50">Volatility 50</option>
                <option value="1HZ75V">Volatility 75 (1s)</option>
              </select>
              <span className="market-symbol">{activeMarket}</span>
              {marketSwitching && <span className="market-switching">Switching…</span>}
            </div>
          </div>

          {page === 'Overview' && (
            <Overview
              feedConnected={feedConnected}
              latestTick={latestTick}
              liveTickCount={liveTickCount}
              activeMarket={activeMarket}
            />
          )}

          {page === 'Live Signals' && <Signals/>}

          {page === 'Strategies' && (
            <Strategies
              strategy={strategy}
              setStrategy={setStrategy}
              customName={customName}
              setCustomName={setCustomName}
              showNew={showNewStrategy}
              setShowNew={setShowNewStrategy}
            />
          )}

          {page === 'Market Analysis' && <MarketAnalysis/>}
          {page === 'Backtesting' && <Backtesting/>}
          {page === 'Risk Manager' && <RiskManager risk={risk} setRisk={setRisk}/>}
          {page === 'Trade History' && <TradeHistory/>}
          {page === 'Settings' && <SettingsPage/>}

          <footer className="footer">
            <span>ALPHA BOT · Research build 0.2.0</span>
            <span><LockKeyhole size={12}/> Live execution disabled</span>
          </footer>
        </div>
      </main>
      <nav className="mobile-bottom-nav" aria-label="Primary navigation">
        {[
          { label: 'Home', page: 'Overview' as Page, icon: LayoutDashboard },
          { label: 'Market', page: 'Market Analysis' as Page, icon: ChartNoAxesCombined },
          { label: 'Signal', page: 'Live Signals' as Page, icon: RadioTower },
          { label: 'Trade History', page: 'Trade History' as Page, icon: History },
          { label: 'Settings', page: 'Settings' as Page, icon: Settings },
        ].map(({label, page: target, icon: Icon}) => (
          <button key={label} className={page === target ? 'active' : ''} onClick={() => selectPage(target)} aria-label={label}>
            <Icon size={19}/><span>{label}</span>
          </button>
        ))}
      </nav>
    </div>
  )
}

function SectionTitle({ title, action }: { title: string; action?: React.ReactNode }) {
  return (
    <div className="section-title">
      <h3>{title}</h3>
      {action}
    </div>
  )
}

function StatCard({
  label,
  value,
  note,
  icon: Icon,
  tone = 'blue'
}: {
  label: string
  value: string
  note: string
  icon: React.ElementType
  tone?: string
}) {
  return (
    <div className="stat-card">
      <div className={`stat-icon ${tone}`}><Icon size={18}/></div>
      <div className="stat-label">{label}</div>
      <div className="stat-value">{value}</div>
      <div className="stat-note">{note}</div>
    </div>
  )
}

type Candle = { timestamp: number; open: number; high: number; low: number; close: number; is_closed?: boolean }

function DerivCandlestickChart({ feedConnected, latestTick, liveTickCount, activeMarket }: { feedConnected: boolean; latestTick: MarketTick | null; liveTickCount: number; activeMarket: string }) {
  const [timeframe, setTimeframe] = useState('1m')
  const [candles, setCandles] = useState<Candle[]>([])
  const [loading, setLoading] = useState(true)
  const [chartError, setChartError] = useState('')

  useEffect(() => {
    let active = true
    const load = async () => {
      try {
        const response = await fetch(marketUrl(`/api/market/candles?timeframe=${timeframe}&limit=100`))
        if (!response.ok) throw new Error(`Candle service returned ${response.status}`)
        const data = await response.json()
        if (!active) return
        setCandles(Array.isArray(data.candles) ? data.candles : [])
        setChartError('')
      } catch (error) {
        if (active) setChartError(error instanceof Error ? error.message : 'Unable to load candles')
      } finally {
        if (active) setLoading(false)
      }
    }
    setLoading(true)
    load()
    const timer = window.setInterval(load, 5000)
    return () => { active = false; window.clearInterval(timer) }
  }, [timeframe, activeMarket])

  const plotted = candles.slice(-75)
  const width = 1000
  const height = 330
  const pad = { top: 18, right: 78, bottom: 28, left: 12 }
  const values = plotted.flatMap(c => [c.high, c.low])
  const min = values.length ? Math.min(...values) : 0
  const max = values.length ? Math.max(...values) : 1
  const spread = Math.max(max - min, Math.abs(max) * 0.0001, 0.00001)
  const y = (price: number) => pad.top + ((max + spread * 0.08 - price) / (spread * 1.16)) * (height - pad.top - pad.bottom)
  const plotWidth = width - pad.left - pad.right
  const step = plotted.length ? plotWidth / plotted.length : plotWidth
  const bodyWidth = Math.max(3, Math.min(10, step * 0.62))
  const priceLabel = (price: number) => price.toFixed(2)

  return (
    <section className="panel deriv-chart-panel overview-candles">
      <div className="panel-header deriv-chart-header">
        <div><h3>Market overview</h3><p>Live Deriv market ticks · {activeMarket}</p></div>
        <span className={`tag ${feedConnected ? 'tag-green' : 'tag-muted'}`}><i className={`status-dot ${feedConnected ? 'green' : 'amber'}`}/> {feedConnected ? 'LIVE MARKET' : 'WAITING'}</span>
      </div>
      <div className="overview-price-row">
        <div><span className="overview-price-label">LATEST PRICE</span><strong>{latestTick ? latestTick.price.toFixed(4) : '—'}</strong></div>
        <span className="overview-tick-count">{liveTickCount} / 120 live ticks · {timeframe.toUpperCase()}</span>
      </div>
      <div className="deriv-chart-toolbar">
        <div className="deriv-timeframes">
          {['1m','5m','15m','1h','4h','1d'].map(tf => <button key={tf} className={timeframe === tf ? 'selected' : ''} onClick={() => setTimeframe(tf)}>{tf}</button>)}
        </div>
        <div className="deriv-chart-legend"><span><i style={{background:'#35c98b'}}/> Bullish</span><span><i style={{background:'#ef7777'}}/> Bearish</span></div>
      </div>
      <div className="deriv-chart-canvas">
        {plotted.length > 0 ? <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`${timeframe} 1HZ75V candlestick chart`}>
          {[0,1,2,3,4].map(i => { const yy = pad.top + i * (height-pad.top-pad.bottom)/4; const val = max + spread*.08 - (i/4)*(spread*1.16); return <g key={i}><line x1={pad.left} x2={width-pad.right} y1={yy} y2={yy} stroke="#223147" strokeDasharray="4 6"/><text x={width-pad.right+9} y={yy+4} fill="#8192a8" fontSize="11">{priceLabel(val)}</text></g> })}
          {plotted.map((c,i) => { const cx=pad.left+i*step+step/2; const up=c.close>=c.open; const color=up?'#35c98b':'#ef7777'; const top=y(Math.max(c.open,c.close)); const bottom=y(Math.min(c.open,c.close)); const bodyH=Math.max(2,bottom-top); return <g key={c.timestamp}><line x1={cx} x2={cx} y1={y(c.high)} y2={y(c.low)} stroke={color} strokeWidth="1.4"/><rect x={cx-bodyWidth/2} y={top} width={bodyWidth} height={bodyH} rx="1" fill={color}/></g> })}
          {plotted.length > 0 && <text x={pad.left} y={height-7} fill="#718096" fontSize="10">{new Date(plotted[0].timestamp*1000).toLocaleTimeString()}</text>}
          {plotted.length > 1 && <text x={width-pad.right} y={height-7} fill="#718096" fontSize="10" textAnchor="end">{new Date(plotted[plotted.length-1].timestamp*1000).toLocaleTimeString()}</text>}
        </svg> : <div className="deriv-chart-empty">{loading ? 'Loading live candles…' : chartError || 'Waiting for candle data'}</div>}
      </div>
      <div className="deriv-chart-footer"><span>{chartError ? chartError : `${plotted.length} recent OHLC candles`}</span><span>Chart refreshes every 5 seconds</span></div>
    </section>
  )
}


function Overview({ feedConnected, latestTick, liveTickCount, activeMarket }: any) {
  return (
    <div className="overview-layout">
      <Signals compact />
      <DerivCandlestickChart
        feedConnected={feedConnected}
        latestTick={latestTick}
        liveTickCount={liveTickCount}
        activeMarket={activeMarket}
      />
    </div>
  )
}

function Status({
  label,
  value,
  tone
}: {
  label: string
  value: string
  tone: string
}) {
  return (
    <div className="status-row">
      <span><i className={`status-dot ${tone}`}/>{label}</span>
      <strong>{value}</strong>
    </div>
  )
}

type Opportunity = {
  symbol: string
  timeframe: string
  status: string
  decision: string
  direction?: string | null
  signal_type?: string
  entry?: number | null
  stop_loss?: number | null
  targets?: { tp1: number | null; tp2: number | null; tp3: number | null } | null
  forecast_horizon?: string
  valid_until?: string
  validity_seconds?: number
  reasons?: string[]
  higher_timeframe_context?: string
  trend_direction?: string
  reference_trend_direction?: string
  reference_trend_source?: string
  trend_timeframes?: string[]
  entry_timeframe?: string
  signal_role?: string
  countertrend?: boolean
  checks_passed?: number
  checks_detail?: { key: string; label: string; passed: boolean; explanation: string }[]
  buy_score?: number
  sell_score?: number
  directional_score_explanation?: string
  reversal_evidence?: { confirmed: boolean; method: string; explanation: string }
  analysis_explanation?: { direction: string; higher_timeframe: string; classification: string; risk: string }
}

type TradeManagement15m = {
  status?: string
  message?: string
  reason?: string
  suggested_action?: string
  close_recommendation?: string | boolean
  active_direction?: string
  signal_direction?: string
  signal_status?: string
  latest_price?: number | null
  current_price?: number | null
  nearest_resistance?: number | { price?: number; level?: number; distance?: number } | null
  nearest_support?: number | { price?: number; level?: number; distance?: number } | null
  distance_to_resistance?: number | null
  distance_to_support?: number | null
  management_scope?: string
  research_only?: boolean
  automated_execution?: boolean
  [key: string]: unknown
}

type MarketContinuation = {
  status?: string
  direction?: string | null
  suggested_action?: string
  message?: string
  timeframe_trends?: Record<string, string>
  bullish_timeframes?: string[]
  bearish_timeframes?: string[]
  ready_timeframes?: number
  local_15m_direction?: string | null
  evidence?: string[]
  expired_signal_context?: {
    direction?: string
    entry?: number | null
    outcome_price?: number | null
    issued_at?: string
    valid_until?: string
    status?: string
  } | null
  fresh_opportunity?: Opportunity | null
}

type OpportunityFeed = {
  timestamp: string
  feed_connected: boolean
  higher_timeframe_context: string
  timeframes_monitored: string[]
  entry_timeframes?: string[]
  timeframes_ready: number
  opportunity_count: number
  opportunities: Opportunity[]
  trade_management_15m?: TradeManagement15m
  market_continuation?: MarketContinuation
  market_condition?: { condition?: string; reason?: string }
  timeframes: Record<string, { status: string; decision: string; ready: boolean; reason?: string; market_trend?: string }>
  disclaimer: string
}

function TradeManagementPanel({ management, continuation, activeSignal }: { management?: TradeManagement15m; continuation?: MarketContinuation; activeSignal?: Opportunity }) {
  // The invalidation engine's qualified opportunity is authoritative for the live entry.
  // The legacy 15M management panel must never overwrite a qualified signal with WAIT.
  const signalDirection = String(activeSignal?.direction ?? '').toUpperCase()
  const managementDirection = String(management?.active_direction ?? management?.signal_direction ?? '').toUpperCase()
  const hasQualifiedSignal = signalDirection === 'BUY' || signalDirection === 'SELL'
  const managementMatchesSignal = !hasQualifiedSignal || managementDirection === signalDirection
  const direction = hasQualifiedSignal ? signalDirection : managementDirection
  const status = hasQualifiedSignal
    ? `QUALIFIED_${signalDirection}`
    : String(management?.status ?? 'WAIT').toUpperCase()
  const action = hasQualifiedSignal
    ? 'ENTRY QUALIFIED'
    : String(management?.suggested_action ?? management?.close_recommendation ?? '')
  const message = hasQualifiedSignal
    ? `${signalDirection} is the current qualified ${activeSignal?.timeframe?.toUpperCase() ?? ''} entry from the invalidation strategy. Other timeframe bias messages are context only.`
    : String(management?.message ?? 'No qualified entry is currently active.')
  const reason = hasQualifiedSignal
    ? (activeSignal?.reasons ?? []).join(' · ')
    : String(management?.reason ?? '')
  const tone =
    status.includes('CLOSE') || status.includes('CRITICAL') ? 'critical' :
    status.includes('WARNING') || status.includes('DEVELOPING') || status.includes('CONSOLIDAT') ? 'warning' :
    status.includes('UNAVAILABLE') ? 'muted' : 'normal'

  const levelValue = (value: unknown) => {
    if (typeof value === 'number') return value.toFixed(5)
    if (value && typeof value === 'object') {
      const item = value as { price?: number; level?: number }
      const price = item.price ?? item.level
      return typeof price === 'number' ? price.toFixed(5) : '—'
    }
    return '—'
  }
  const price = management?.latest_price ?? management?.current_price

  return (
    <section className={`panel trade-management-panel management-${tone}`}>
      <div className="panel-header">
        <div>
          <div className="management-eyebrow"><Activity size={13}/> QUALIFIED SIGNAL STATUS</div>
          <h3>Trade management</h3>
          <p>One consistent status for the latest qualified invalidation-strategy entry.</p>
        </div>
        <span className={`management-status management-status-${tone}`}>{status.replace(/_/g, ' ')}</span>
      </div>

      <div className="management-main">
        <div className="management-direction">
          <span>MANAGED SIGNAL</span>
          <strong className={direction === 'BUY' ? 'positive-text' : direction === 'SELL' ? 'negative-text' : ''}>
            {direction || 'NO ACTIVE SIGNAL'}
          </strong>
          <small>{hasQualifiedSignal ? `${activeSignal?.timeframe?.toUpperCase() ?? ''} · CURRENT QUALIFIED ENTRY` : management?.signal_status ? String(management.signal_status).replace(/_/g, ' ') : 'No active entry'}</small>
        </div>
        <div className="management-guidance">
          <strong>{action ? action.replace(/_/g, ' ') : status.replace(/_/g, ' ')}</strong>
          <p>{message}</p>
          {reason && <small>{reason}</small>}
        </div>
      </div>

      {managementMatchesSignal && <div className="management-levels">
        <div><span>ANALYSED PRICE</span><strong>{typeof price === 'number' ? price.toFixed(5) : '—'}</strong></div>
        <div><span>NEAREST RESISTANCE</span><strong>{levelValue(management?.nearest_resistance)}</strong></div>
        <div><span>NEAREST SUPPORT</span><strong>{levelValue(management?.nearest_support)}</strong></div>
      </div>}

      <div className="management-footer">
        <span>{hasQualifiedSignal ? 'Showing the active signal published by the invalidation strategy.' : 'No active qualified entry is being managed.'}</span>
        <span>RESEARCH ONLY · MANUAL TRADING</span>
      </div>

      {!hasQualifiedSignal && <div className="continuation-watch">
        <div className="management-eyebrow"><Activity size={13}/> CONTINUOUS MARKET DIRECTION</div>
        <div className="management-main">
          <div className="management-direction">
            <span>CURRENT MARKET BIAS</span>
            <strong className={continuation?.direction === 'BUY' ? 'positive-text' : continuation?.direction === 'SELL' ? 'negative-text' : ''}>
              {continuation?.direction ? `${continuation.direction} BIAS` : 'MIXED / UNKNOWN'}
            </strong>
            <small>{String(continuation?.status ?? 'WAITING').replace(/_/g, ' ')}</small>
          </div>
          <div className="management-guidance">
            <strong>{String(continuation?.suggested_action ?? 'WAIT_FOR_ALIGNMENT').replace(/_/g, ' ')}</strong>
            <p>{continuation?.message ?? 'Waiting for multi-timeframe continuation assessment.'}</p>
          </div>
        </div>
        <div className="management-levels">
          <div><span>BULLISH TIMEFRAMES</span><strong>{continuation?.bullish_timeframes?.length ?? 0}</strong></div>
          <div><span>BEARISH TIMEFRAMES</span><strong>{continuation?.bearish_timeframes?.length ?? 0}</strong></div>
          <div><span>15M DIRECTION</span><strong>{continuation?.local_15m_direction ?? '—'}</strong></div>
        </div>
        {continuation?.expired_signal_context && (
          <div className="notice">
            Previous expired signal: {continuation.expired_signal_context.direction ?? '—'} ·
            Entry {typeof continuation.expired_signal_context.entry === 'number' ? continuation.expired_signal_context.entry.toFixed(5) : '—'} ·
            Outcome price {typeof continuation.expired_signal_context.outcome_price === 'number' ? continuation.expired_signal_context.outcome_price.toFixed(5) : '—'}.
            This is historical context; its entry and targets are no longer active.
          </div>
        )}
        {continuation?.fresh_opportunity && (
          <div className="notice">
            Fresh qualified {continuation.fresh_opportunity.direction} opportunity available at {typeof continuation.fresh_opportunity.entry === 'number' ? continuation.fresh_opportunity.entry.toFixed(5) : '—'}. Review its new stop loss and targets.
          </div>
        )}
        <div className="management-footer">
          <span>Directional assessment uses completed-candle timeframe structure, not an open broker position.</span>
          <span>RESEARCH ONLY · NO AUTO-EXECUTION</span>
        </div>
      </div>
    </section>
  )
}

function Signals({ compact = false }: { compact?: boolean }) {
  return (
    <div className="dual-market-signals">
      <MarketSignals symbol="R_50" marketLabel="Volatility 50" compact={compact} />
      <MarketSignals symbol="1HZ75V" marketLabel="Volatility 75 (1s)" compact={compact} />
    </div>
  )
}

function MarketSignals({ symbol, marketLabel, compact = false }: { symbol: string; marketLabel: string; compact?: boolean }) {
  const [feed, setFeed] = useState<OpportunityFeed | null>(null)
  const [error, setError] = useState('')
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null)
  const [copiedKey, setCopiedKey] = useState('')

  useEffect(() => {
    let active = true
    const load = async () => {
      try {
        const response = await fetch(marketUrlForSymbol('/api/signals/opportunities', symbol), { cache: 'no-store' })
        if (!response.ok) throw new Error(`Signal API returned ${response.status}`)
        const data: OpportunityFeed = await response.json()
        if (!active) return
        setFeed(data)
        setError('')
        setLastUpdated(new Date())
      } catch (err) {
        if (!active) return
        setError(err instanceof Error ? err.message : 'Unable to load signal feed')
      }
    }
    load()
    const timer = window.setInterval(load, 5000)
    return () => { active = false; window.clearInterval(timer) }
  }, [symbol])

  const opportunities = feed?.opportunities ?? []
  const timeframeOrder = ['1d', '4h', '1h', '15m', '5m']
  const formatPrice = (value?: number | null) => value == null ? '—' : value.toFixed(5)
  const formatExpiry = (value?: string) => value ? new Date(value).toLocaleTimeString() : '—'

  return (
    <div className="signals-workspace">
      <section className="panel page-panel">
        <div className="panel-header">
          <div>
            <h3>{marketLabel} · Live opportunity feed</h3>
            <p>Market {symbol}. H4 provides primary trend context; H1 is advisory. 15M entries are independent, while 5M entries require H4 alignment.</p>
          </div>
          <span className={`tag ${feed?.feed_connected ? 'tag-green' : 'tag-amber'}`}>
            {feed?.feed_connected ? 'LIVE SCANNING' : 'FEED DISCONNECTED'}
          </span>
        </div>
        <div className="signal-summary-row">
          <div><span>QUALIFIED OPPORTUNITIES</span><strong>{feed?.opportunity_count ?? '—'}</strong></div>
          <div><span>HIGHER-TF CONTEXT</span><strong>{feed?.higher_timeframe_context ?? 'Waiting'}</strong></div>
          <div><span>TIMEFRAMES READY</span><strong>{feed ? `${feed.timeframes_ready}/6` : '—'}</strong></div>
          <div><span>LAST SCAN</span><strong>{lastUpdated ? lastUpdated.toLocaleTimeString() : 'Waiting'}</strong></div>
        </div>
        {error && <div className="notice notice-warn">Signal feed unavailable: {error}. Check that the backend is running and updated.</div>}
        <TradeManagementPanel
          management={feed?.trade_management_15m}
          continuation={feed?.market_continuation}
          activeSignal={(opportunities.filter(signal => signal.signal_role !== 'TREND_CONTEXT' && (signal.direction === 'BUY' || signal.direction === 'SELL') && Number(signal.validity_seconds ?? 0) > 0)).slice(-1)[0]}
        />
        {opportunities.length > 0 ? (
          <div className="opportunity-grid">
            {opportunities.map((signal) => (
              <article className="opportunity-card" key={`${signal.timeframe}-${signal.direction}-${signal.valid_until}`}>
                <div className="opportunity-topline">
                  <span className="tag tag-blue">{signal.timeframe}</span>
                  <span className={`tag ${signal.direction === 'BUY' ? 'tag-green' : 'tag-red'}`}>{signal.decision}</span>
                  <span className="tag tag-muted">{signal.signal_type}</span>
                </div>
                <div className="opportunity-price">{formatPrice(signal.entry)}</div>
                <div className="muted-copy">{signal.timeframe === '15m' ? `Independent 15M entry · H4 reference: ${signal.reference_trend_direction ?? 'unavailable'} · ${signal.checks_passed ?? 0}/5 local checks` : `${signal.trend_direction ?? signal.direction} trend · H4 primary + H1 advisory · ${signal.entry_timeframe ?? signal.timeframe} entry · ${signal.checks_passed ?? 0}/5 checks`}</div>
                <div className="signal-level-grid">
                  <div><span>ENTRY</span><strong>{formatPrice(signal.entry)}</strong></div>
                  <div><span>STOP LOSS</span><strong>{formatPrice(signal.stop_loss)}</strong></div>
                  <div><span>TP1</span><strong>{formatPrice(signal.targets?.tp1)}</strong></div>
                  <div><span>TP2</span><strong>{formatPrice(signal.targets?.tp2)}</strong></div>
                  <div><span>TP3</span><strong>{formatPrice(signal.targets?.tp3)}</strong></div>
                  <div><span>VALID UNTIL</span><strong>{formatExpiry(signal.valid_until)}</strong></div>
                </div>
                <div className="signal-reason">{signal.reasons?.join(' · ')}</div>
                <div className="signal-analysis">
                  <h4>WHY THIS SIGNAL?</h4>
                  <p>{signal.analysis_explanation?.direction ?? 'Direction is based on the local timeframe checks.'}</p>
                  <p>{signal.analysis_explanation?.higher_timeframe ?? `Higher-timeframe context: ${signal.higher_timeframe_context ?? 'not available'}.`}</p>
                  <p>{signal.analysis_explanation?.classification ?? 'Classification is based on higher-timeframe context.'}</p>
                  <div className="signal-check-list">
                    {(signal.checks_detail ?? []).map(check => (
                      <div className="signal-check-row" key={check.key}>
                        <strong className={check.passed ? 'check-pass' : 'check-fail'}>{check.passed ? 'PASS' : 'FAIL'}</strong>
                        <span><b>{check.label}</b><small>{check.explanation}</small></span>
                      </div>
                    ))}
                  </div>
                  {signal.directional_score_explanation && <p>{signal.directional_score_explanation}</p>}
                  {signal.reversal_evidence && (signal.signal_type === 'EARLY REVERSAL' || signal.signal_type === 'CONFIRMED REVERSAL') && <div className="reversal-evidence">
                    <b>{signal.reversal_evidence.confirmed ? 'STRUCTURAL REVERSAL CONFIRMED' : 'EARLY REVERSAL — STRUCTURE NOT CONFIRMED'}</b>
                    <small>{signal.reversal_evidence.explanation}</small>
                  </div>}
                  <p className="muted-copy">{signal.analysis_explanation?.risk}</p>
                </div>
                <div className="signal-horizon">Forecast horizon: {signal.forecast_horizon} · Manual execution only</div>
                <button className="copy-signal-btn" onClick={async () => {
                  const text = [
                    `ALPHA BOT — ${signal.symbol}`, `${signal.decision} · Signal timeframe: ${signal.timeframe} · ${signal.signal_type}`,
                    `Trend context: ${signal.timeframe === '15m' ? `Independent 15M setup · H4 reference: ${signal.reference_trend_direction ?? 'unavailable'}` : `${signal.trend_direction ?? signal.direction} (H4 primary; H1 advisory)`} · ${signal.signal_type}`,
                    `Entry timeframe: ${signal.entry_timeframe ?? signal.timeframe}`,
                    `Entry: ${formatPrice(signal.entry)}`, `Stop Loss: ${formatPrice(signal.stop_loss)}`,
                    `TP1: ${formatPrice(signal.targets?.tp1)}`, `TP2: ${formatPrice(signal.targets?.tp2)}`,
                    `TP3: ${formatPrice(signal.targets?.tp3)}`, `Valid until: ${formatExpiry(signal.valid_until)}`,
                    `Forecast horizon: ${signal.forecast_horizon}`, `Reason: ${signal.reasons?.join('; ') || 'See live analysis'}`,
                    'Research signal only. Confidence is not calibrated; verify price and risk before acting.'
                  ].join('\n')
                  try { await navigator.clipboard.writeText(text); setCopiedKey(`${signal.timeframe}-${signal.direction}-${signal.valid_until}`); window.setTimeout(() => setCopiedKey(''), 1800) }
                  catch { setError('Clipboard access was blocked by the browser. Copy is available on localhost/HTTPS.') }
                }}>
                  {copiedKey === `${signal.timeframe}-${signal.direction}-${signal.valid_until}` ? <Check size={14}/> : <Copy size={14}/>}
                  {copiedKey === `${signal.timeframe}-${signal.direction}-${signal.valid_until}` ? 'Copied' : 'Copy signal'}
                </button>
              </article>
            ))}
          </div>
        ) : (
          <div className="empty-state large">
            <div className="empty-icon"><RadioTower size={23}/></div>
            <strong>{feed ? 'WAIT — NO QUALIFIED SETUP' : 'CONNECTING TO SIGNAL ENGINE'}</strong>
            <span>{!feed ? 'Waiting for the live opportunity scanner.' : 'No qualified setup yet. ALPHA BOT is monitoring for the next independently qualified entry.'}</span>
          </div>
        )}
      </section>

      {!compact && <section className="panel page-panel">
        <div className="panel-header">
          <div><h3>Timeframe monitor</h3><p>Independent status for every market horizon.</p></div>
          <span className="tag tag-muted">Refreshes every 5 seconds</span>
        </div>
        <div className="timeframe-monitor">
          {timeframeOrder.map(tf => {
            const row = feed?.timeframes?.[tf]
            const qualified = row?.status === 'QUALIFIED'
            return (
              <div className="timeframe-row" key={tf}>
                <strong>{tf}</strong>
                <span className={qualified ? 'monitor-qualified' : 'monitor-wait'}>{row?.decision ?? 'WAITING'}</span>
                <span>{row?.market_trend ?? (row?.ready ? 'NEUTRAL' : 'DATA NOT READY')}</span>
                <small>{row?.reason ?? 'Awaiting candle history'}</small>
              </div>
            )
          })}
        </div>
      </section>}
      <p className="signal-disclaimer">{feed?.disclaimer ?? 'Research signals only. Confidence is not calibrated. Public Deriv tick prices may differ from execution prices due to spread and slippage. No automated execution.'}</p>
    </div>
  )
}

function Info({ label, value }: { label: string; value: string }) {
  return (
    <div className="info-tile">
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  )
}

function Strategies({
  strategy,
  setStrategy,
  customName,
  setCustomName,
  showNew,
  setShowNew
}: any) {
  return (
    <div className="strategy-layout">
      <section className="panel">
        <div className="panel-header">
          <div>
            <h3>Strategy library</h3>
            <p>Choose a strategy to monitor or configure.</p>
          </div>
          <button className="primary-btn" onClick={() => setShowNew(!showNew)}>
            <Plus size={15}/> New strategy
          </button>
        </div>

        {showNew && (
          <div className="create-form">
            <label>STRATEGY NAME</label>
            <input
              value={customName}
              onChange={e => setCustomName(e.target.value)}
              placeholder="Enter strategy name"
            />
            <button
              className="secondary-btn"
              onClick={() => {
                setStrategy('My Custom Strategy')
                setShowNew(false)
              }}
            >
              Create draft
            </button>
          </div>
        )}

        <div className={`strategy-card ${strategy === 'Default Quant' ? 'strategy-selected' : ''}`}>
          <div className="strategy-card-icon green"><BrainCircuit/></div>
          <div className="strategy-card-main">
            <div className="strategy-name">
              Default Quant <span className="tag tag-green">Built-in</span>
            </div>
            <p>Platform-managed strategy. Its rules and model versions are controlled by the research team.</p>
            <div className="strategy-meta">
              <span>1HZ75V</span>
              <span>Versioned</span>
              <span>Research status: In development</span>
            </div>
          </div>
          <button className="secondary-btn" onClick={() => setStrategy('Default Quant')}>
            {strategy === 'Default Quant' ? 'Selected' : 'Select'}
          </button>
        </div>

        <div className={`strategy-card ${strategy === 'Momentum Research' ? 'strategy-selected' : ''}`}>
          <div className="strategy-card-icon purple"><TrendingUp/></div>
          <div className="strategy-card-main">
            <div className="strategy-name">
              Momentum Research <span className="tag tag-purple">Research</span>
            </div>
            <p>Experimental momentum and displacement rules. Not approved for live trading.</p>
            <div className="strategy-meta">
              <span>1HZ75V</span>
              <span>Experimental</span>
              <span>Unvalidated</span>
            </div>
          </div>
          <button className="secondary-btn" onClick={() => setStrategy('Momentum Research')}>
            {strategy === 'Momentum Research' ? 'Selected' : 'Select'}
          </button>
        </div>

        <div className={`strategy-card ${strategy === 'My Custom Strategy' ? 'strategy-selected' : ''}`}>
          <div className="strategy-card-icon blue"><SlidersHorizontal/></div>
          <div className="strategy-card-main">
            <div className="strategy-name">
              {customName || 'My Custom Strategy'} <span className="tag tag-blue">Custom</span>
            </div>
            <p>User-defined conditions, direction filters and exit rules.</p>
            <div className="strategy-meta">
              <span>Draft</span>
              <span>Private</span>
              <span>Backtest required</span>
            </div>
          </div>
          <button className="secondary-btn" onClick={() => setStrategy('My Custom Strategy')}>
            {strategy === 'My Custom Strategy' ? 'Selected' : 'Select'}
          </button>
        </div>
      </section>

      <aside className="panel side-panel">
        <h3>Strategy lifecycle</h3>
        <div className="lifecycle">
          <div className="life-step done">
            <i><CheckCircle2 size={14}/></i>
            <div><strong>Draft</strong><span>Configure strategy rules</span></div>
          </div>
          <div className="life-step">
            <i>2</i>
            <div><strong>Backtest</strong><span>Evaluate on historical data</span></div>
          </div>
          <div className="life-step">
            <i>3</i>
            <div><strong>Paper trade</strong><span>Test with live prices, no orders</span></div>
          </div>
          <div className="life-step">
            <i>4</i>
            <div><strong>Approval</strong><span>Risk and execution review</span></div>
          </div>
        </div>
        <div className="notice">
          <CircleHelp size={15}/> Custom rules run in a constrained strategy engine, not arbitrary server-side code.
        </div>
      </aside>
    </div>
  )
}

function MarketAnalysis() {
  const [feed, setFeed] = useState<any>(null)
  const [error, setError] = useState('')
  const [updated, setUpdated] = useState<Date | null>(null)

  useEffect(() => {
    let active = true
    const load = async () => {
      try {
        const response = await fetch(marketUrl('/api/signals/opportunities'), {cache:'no-store'})
        if (!response.ok) throw new Error(`Signal scanner returned ${response.status}`)
        const data = await response.json()
        if (!active) return
        setFeed(data); setError(''); setUpdated(new Date())
      } catch (e) { if (active) setError(e instanceof Error ? e.message : 'Unable to load market report') }
    }
    load(); const timer = window.setInterval(load, 10000)
    return () => { active = false; window.clearInterval(timer) }
  }, [])

  const order = ['1d','4h','1h','15m','5m']
  const rows = feed?.timeframes || {}
  const trendCounts = order.reduce((a, tf) => { const t = rows[tf]?.market_trend || rows[tf]?.market_structure?.trend; if (t === 'BULLISH') a.bull++; else if (t === 'BEARISH') a.bear++; else if (t) a.neutral++; return a }, {bull:0,bear:0,neutral:0})
  const overall = trendCounts.bull > trendCounts.bear ? 'BULLISH BIAS' : trendCounts.bear > trendCounts.bull ? 'BEARISH BIAS' : 'MIXED / NEUTRAL'
  const activeSignals = (feed?.opportunities || []).filter((signal:any) => signal.signal_role !== 'TREND_CONTEXT')
  const invalidations = feed?.invalidation || {}
  const m15Event = invalidations.m15
  const h1Event = invalidations.h1
  const h4Transition = feed?.structure_transition?.h4 || {}
  return (
    <div className="market-report-layout">
      <section className="panel page-panel">
        <div className="panel-header"><div><h3>Live market intelligence report</h3><p>Structural invalidation, origin retest and closed-candle confirmation.</p></div><span className="tag tag-green">{updated ? `UPDATED ${updated.toLocaleTimeString()}` : 'CONNECTING'}</span></div>
        {error && <div className="notice notice-warn">Market report unavailable: {error}</div>}
        <div className="report-summary-grid">
          <Info label="MARKET STRUCTURE" value={overall}/><Info label="MARKET CONDITION" value={feed?.market_condition?.condition || 'WAITING'}/><Info label="M15 INVALIDATION" value={m15Event?.event || 'NOT CONFIRMED'}/><Info label="QUALIFIED ENTRIES" value={String(activeSignals.length)}/>
        </div>
        <h3 className="report-section-heading">Multi-timeframe structure</h3>
        <div className="report-timeframe-list">{order.map(tf => { const r=rows[tf] || {}; const trend=r.market_trend || r.market_structure?.trend || 'UNKNOWN'; const decision=r.decision || r.status || 'WAIT'; return <div className="report-timeframe-row" key={tf}><strong>{tf.toUpperCase()}</strong><span className={trend==='BULLISH'?'positive-text':trend==='BEARISH'?'negative-text':''}>{trend}</span><span>{decision}</span><small>{r.reason || (r.ready ? `${r.candles_analyzed} completed candles · confirmed swing structure` : 'At least 30 completed candles are required')}</small></div> })}</div>
        <h3 className="report-section-heading">H4 trend transition — pullback or reversal?</h3>
        <div className="report-timeframe-list">
          <div className="report-timeframe-row"><strong>H4 STATE</strong><span>{h4Transition.status || 'WAITING FOR H4 STRUCTURE'}</span><small>{h4Transition.reason || 'The bot is identifying the protected H4 swing.'}</small></div>
          <div className="report-timeframe-row"><strong>PROTECTED LEVEL</strong><span>{h4Transition.protected_level != null ? Number(h4Transition.protected_level).toFixed(5) : 'NOT IDENTIFIED'}</span><small>{h4Transition.second_to_last_protected_level != null ? `Second-to-last protected level: ${Number(h4Transition.second_to_last_protected_level).toFixed(5)}` : 'A second protected swing will be shown when confirmed.'}</small></div>
        </div>
        <h3 className="report-section-heading">Countertrend reversal watch</h3>
        <div className="report-timeframe-row"><strong>{feed?.countertrend_reversal?.pattern || 'W-PATTERN'}</strong><span>{feed?.countertrend_reversal?.status || 'SCANNING'}</span><small>{feed?.countertrend_reversal?.neckline != null ? `Neckline: ${Number(feed.countertrend_reversal.neckline).toFixed(5)} · Breakout ${feed.countertrend_reversal.breakout_candles_ago} closed candle(s) ago.` : 'Looking for a confirmed M15 W double-bottom break (BUY) or M double-top break (SELL). A valid pattern can qualify a countertrend entry even while D1/H4 remain in the opposite trend.'}</small></div>
        <h3 className="report-section-heading">Structural invalidation assessment</h3>
        <div className="report-summary-grid">
          <Info label="H1 INVALIDATION" value={h1Event?.event || 'WAITING'}/>
          <Info label="M15 INVALIDATION" value={m15Event?.event || 'WAITING'}/>
          <Info label="ORIGIN RETEST" value={feed?.origin_retest?.status || 'NOT CONFIRMED'}/>
          <Info label="M5 CONFIRMATION" value={feed?.m5_confirmation?.confirmed ? 'CONFIRMED' : 'WAITING'}/>
        </div>
        <div className="report-timeframe-list">
          <div className="report-timeframe-row"><strong>H1</strong><span>{h1Event?.level_rank || 'NO BREAK'}</span><small>{h1Event ? `Closed beyond ${Number(h1Event.broken_level).toFixed(5)}` : 'Waiting for a close beyond a protected structural level.'}</small></div>
          <div className="report-timeframe-row"><strong>M15</strong><span>{m15Event?.level_rank || 'NO BREAK'}</span><small>{m15Event ? `Closed beyond ${Number(m15Event.broken_level).toFixed(5)}` : 'A wick alone does not invalidate structure.'}</small></div>
          <div className="report-timeframe-row"><strong>ORIGIN</strong><span>{feed?.origin_retest?.confirmed ? 'RETEST CONFIRMED' : 'WAITING'}</span><small>{feed?.origin_retest?.reason || 'The origin of the displacement must be retested and rejected by a completed M15 candle.'}</small></div>
          <div className="report-timeframe-row"><strong>M5</strong><span>{feed?.m5_confirmation?.confirmed ? 'CONFIRMED' : 'WAITING'}</span><small>{feed?.m5_confirmation?.reason || 'M5 must close directionally and break the previous candle extreme.'}</small></div>
        </div>
        {feed?.reason && <div className="notice">{feed.reason}</div>}
        <h3 className="report-section-heading">What the bot is checking</h3>
        <div className="report-narrative">
          <p><strong>{overall}.</strong> D1 and H4 establish the wider structure, H1 confirms or challenges the directional change, M15 identifies the structural invalidation and origin retest, and M5 provides the final entry confirmation.</p>
          <p>A wick through a protected high or low is treated as a liquidity sweep, not an invalidation. The bot requires a completed candle close beyond the protected level. It checks both the latest and second-to-last protected structural levels.</p>
          <p>A bullish rally inside a bearish H4 trend remains a corrective pullback until a completed H4 candle closes above the protected lower high. That close invalidates the bearish structure, but a new bullish trend is not confirmed until a post-break higher low forms and price subsequently closes above the invalidation candle high. The reverse applies to bearish reversals inside bullish structure.</p>
          <p>In ranging markets, the H4 range is built from 20 completed candles and requires at least two distinct tests of both boundaries. A range breakout must close beyond the boundary. Choppy conditions block new signals.</p>
          <p>The bot does not publish an entry until price returns to the origin of the displacement, a completed M15 candle rejects that zone, and M5 confirms direction. If any step is missing, the decision remains WAIT.</p>
        </div>
        <h3 className="report-section-heading">Qualified trade opportunities</h3>
        {activeSignals.length ? activeSignals.map((sig:any) => <div className="report-signal-row" key={`${sig.timeframe}-${sig.direction}-${sig.valid_until}`}><strong className={sig.direction==='BUY'?'positive-text':'negative-text'}>{sig.decision} · {sig.timeframe}</strong><span>{sig.signal_type} · Entry {sig.entry} · SL {sig.stop_loss}</span><small>{sig.reasons?.join(' · ')}</small></div>) : <div className="notice">No qualified entry at the latest scan. The bot is waiting for structural invalidation, origin retest and M5 confirmation.</div>}
        <div className="notice notice-warn"><AlertTriangle size={15}/> Experimental research signals only. Validate through historical backtesting and demo trading before relying on them.</div>
      </section>
    </div>
  )
}

function Backtesting() {
  return (
    <div className="panel page-panel">
      <div className="panel-header">
        <div>
          <h3>Backtesting laboratory</h3>
          <p>Run chronological, reproducible strategy experiments.</p>
        </div>
        <span className="tag tag-amber">Data collection in progress</span>
      </div>

      <div className="info-grid">
        <Info label="Dataset target" value="6 months of 1HZ75V ticks"/>
        <Info label="Evaluation" value="Walk-forward validation"/>
        <Info label="Benchmarks" value="Always UP · Always DOWN · Momentum"/>
        <Info label="Execution model" value="Payout-aware simulation"/>
      </div>

      <div className="empty-state">
        <div className="empty-icon"><FlaskConical size={22}/></div>
        <strong>Ready for historical data</strong>
        <span>Backtest runs will become available when the verified historical archive is connected.</span>
      </div>
    </div>
  )
}

function RiskManager({ risk, setRisk }: any) {
  return (
    <div className="content-grid">
      <section className="panel">
        <h3>Risk profile</h3>
        <p className="muted-copy">
          Configure proposed account-level limits. These are not active until connected to the backend and explicitly approved.
        </p>

        <div className="field-group">
          <div className="label-row">
            <label>RISK PRESET</label>
            <strong>{risk.toFixed(2)}%</strong>
          </div>
          <input
            type="range"
            min=".25"
            max="2"
            step=".25"
            value={risk}
            onChange={e => setRisk(Number(e.target.value))}
          />
        </div>

        <div className="field-group">
          <label>MAXIMUM DAILY LOSS</label>
          <select defaultValue="1">
            <option value="1">1% of account balance</option>
            <option value="2">2% of account balance</option>
            <option value="3">3% of account balance</option>
          </select>
        </div>

        <div className="field-group">
          <label>MAXIMUM CONSECUTIVE LOSSES</label>
          <select defaultValue="3">
            <option>2</option>
            <option>3</option>
            <option>4</option>
            <option>5</option>
          </select>
        </div>
      </section>

      <section className="panel">
        <h3>Execution safeguards</h3>
        <div className="status-list">
          <Status label="Daily loss stop" value="Not configured" tone="amber"/>
          <Status label="Maximum open positions" value="Not configured" tone="amber"/>
          <Status label="Emergency stop" value="Design required" tone="slate"/>
          <Status label="Live order permission" value="Disabled" tone="slate"/>
        </div>
      </section>
    </div>
  )
}

function TradeHistory() {
  const [rows, setRows] = useState<any[]>([])
  const [total, setTotal] = useState(0)
  const [historyPage, setHistoryPage] = useState(0)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [performance, setPerformance] = useState<any>(null)
  const [performancePage, setPerformancePage] = useState(0)
  const [performanceError, setPerformanceError] = useState('')
  const [performanceLoading, setPerformanceLoading] = useState(true)
  const pageSize = 10

  useEffect(() => {
    let active = true
    const load = async () => {
      try {
        const response = await fetch(marketUrl(`/api/trade-history?limit=${pageSize}&offset=${historyPage * pageSize}`), { cache: 'no-store' })
        if (!response.ok) throw new Error(`Trade history API returned ${response.status}`)
        const data = await response.json()
        if (active) {
          setRows(Array.isArray(data.signals) ? data.signals : [])
          setTotal(Number(data.total ?? data.count ?? 0))
          setError('')
        }
      } catch (e) {
        if (active) setError(e instanceof Error ? e.message : 'Unable to load trade history')
      } finally { if (active) setLoading(false) }
    }
    load()
    const timer = window.setInterval(load, 15000)
    return () => { active = false; window.clearInterval(timer) }
  }, [historyPage])

  useEffect(() => {
    let active = true
    const load = async () => {
      try {
        const response = await fetch(marketUrl(`/api/performance?limit=${pageSize}&offset=${performancePage * pageSize}`), { cache: 'no-store' })
        if (!response.ok) throw new Error(`Performance API returned ${response.status}`)
        const result = await response.json()
        if (active) { setPerformance(result); setPerformanceError('') }
      } catch (e) {
        if (active) setPerformanceError(e instanceof Error ? e.message : 'Unable to load performance')
      } finally { if (active) setPerformanceLoading(false) }
    }
    load()
    const timer = window.setInterval(load, 15000)
    return () => { active = false; window.clearInterval(timer) }
  }, [performancePage])

  const price = (v: any) => v == null ? '—' : Number(v).toFixed(5)
  const date = (v: any) => v ? new Date(v).toLocaleString() : '—'
  const fmt = (v: any) => v == null ? '—' : `${v}%`
  const historyPages = Math.max(1, Math.ceil(total / pageSize))
  const performancePages = Math.max(1, Math.ceil(Number(performance?.total ?? 0) / pageSize))
  const performanceRows = Array.isArray(performance?.records) ? performance.records : []
  const timeframes = Object.entries(performance?.by_timeframe || {}) as [string, any][]
  const grades = Object.entries(performance?.by_grade || {}) as [string, any][]

  const Pager = ({ page, pages, onChange, totalRows }: { page: number; pages: number; onChange: (next: number) => void; totalRows: number }) => (
    <div className="history-pagination">
      <span>Showing {totalRows === 0 ? 0 : page * pageSize + 1}–{Math.min((page + 1) * pageSize, totalRows)} of {totalRows}</span>
      <div className="pagination-actions">
        <button type="button" className="btn btn-secondary" disabled={page === 0} onClick={() => onChange(Math.max(0, page - 1))}>Previous</button>
        <span>Page {page + 1} of {pages}</span>
        <button type="button" className="btn btn-secondary" disabled={page + 1 >= pages} onClick={() => onChange(Math.min(pages - 1, page + 1))}>Next</button>
      </div>
    </div>
  )

  return (
    <div className="trade-history-stack">
      <section className="panel page-panel">
        <div className="panel-header">
          <div><h3>Signal & outcome history</h3><p>Every qualified signal is archived and monitored against its stop loss and take-profit levels.</p></div>
          <span className="tag tag-blue">{total} recorded</span>
        </div>
        {error && <div className="notice notice-warn">{error}. Restart the updated backend if this endpoint is unavailable.</div>}
        <div className="table-wrap"><table>
          <thead><tr><th>ISSUED</th><th>TIMEFRAME</th><th>TYPE</th><th>DIRECTION</th><th>ENTRY</th><th>STOP</th><th>TP1</th><th>TP2</th><th>TP3</th><th>OUTCOME</th></tr></thead>
          <tbody>{rows.length ? rows.map((r: any) => (
            <tr key={r.id ?? r.signal_key}>
              <td>{date(r.issued_at)}</td><td>{r.timeframe}</td><td>{r.signal_type}</td>
              <td className={r.direction === 'BUY' ? 'positive-text' : 'negative-text'}>{r.direction}</td>
              <td>{price(r.entry)}</td><td>{price(r.stop_loss)}</td><td>{price(r.tp1)}</td><td>{price(r.tp2)}</td><td>{price(r.tp3)}</td>
              <td><span className={`tag ${String(r.status).includes('TP') ? 'tag-green' : r.status?.includes('STOP') ? 'tag-red' : 'tag-muted'}`}>{r.status}</span>{Array.isArray(r.events) && r.events.length > 0 && <div className="history-events">{r.events.map((event:any, index:number) => <span key={`${event.event_type}-${index}`}>{event.event_type.replaceAll('_',' ')} · {price(event.price)}</span>)}</div>}</td>
            </tr>
          )) : <tr><td colSpan={10} className="table-empty">{loading ? 'Loading signal history…' : 'No qualified signals recorded yet. New signals will be saved automatically.'}</td></tr>}</tbody>
        </table></div>
        <Pager page={historyPage} pages={historyPages} onChange={setHistoryPage} totalRows={total}/>
        <div className="notice"><History size={15}/> Signal outcomes are market-price observations, not confirmed broker fills or realised profit. Execution spread and slippage are not included.</div>
      </section>

      <section className="panel page-panel">
        <div className="panel-header">
          <div><h3>Performance</h3><p>Predictive quality and observed market-price outcomes from archived signals.</p></div>
          <span className={`tag ${performance?.completed ? 'tag-green' : 'tag-muted'}`}>{performanceLoading ? 'LOADING' : `${performance?.total ?? 0} records`}</span>
        </div>
        {performanceError && <div className="notice notice-warn">{performanceError}</div>}
        <div className="stat-grid compact">
          <StatCard label="COMPLETED SIGNAL ACCURACY" value={fmt(performance?.completed_signal_accuracy)} note={`${performance?.completed_tp3 ?? 0} TP3 · ${performance?.completed_stops ?? 0} stop outcomes`} icon={TrendingUp}/>
          <StatCard label="TP1 MILESTONES" value={String(performance?.tp_milestones?.tp1 ?? 0)} note="Signals that reached first target" icon={CheckCircle2}/>
          <StatCard label="TP2 MILESTONES" value={String(performance?.tp_milestones?.tp2 ?? 0)} note="Signals that reached second target" icon={ChartPie}/>
          <StatCard label="TP3 MILESTONES" value={String(performance?.tp_milestones?.tp3 ?? 0)} note={`${performance?.open_or_in_progress ?? 0} open or in progress`} icon={ShieldCheck}/>
        </div>
        <h3 className="report-section-heading">Performance records</h3>
        <div className="table-wrap"><table><thead><tr><th>ISSUED</th><th>TIMEFRAME</th><th>GRADE</th><th>DIRECTION</th><th>ENTRY</th><th>OUTCOME</th><th>TP1</th><th>TP2</th><th>TP3</th><th>STOP</th></tr></thead>
          <tbody>{performanceRows.length ? performanceRows.map((r: any) => <tr key={r.id ?? r.signal_key}>
            <td>{date(r.issued_at)}</td><td>{r.timeframe}</td><td>{r.grade}</td><td className={r.direction === 'BUY' ? 'positive-text' : 'negative-text'}>{r.direction}</td><td>{price(r.entry)}</td>
            <td><span className={`tag ${String(r.status).includes('TP') ? 'tag-green' : r.status?.includes('STOP') ? 'tag-red' : 'tag-muted'}`}>{r.status}</span></td>
            <td>{(r.events || []).some((e: any) => e.event_type === 'TP1_HIT') ? 'HIT' : '—'}</td><td>{(r.events || []).some((e: any) => e.event_type === 'TP2_HIT') ? 'HIT' : '—'}</td><td>{(r.events || []).some((e: any) => e.event_type === 'TP3_HIT') ? 'HIT' : '—'}</td><td>{price(r.stop_loss)}</td>
          </tr>) : <tr><td colSpan={10} className="table-empty">{performanceLoading ? 'Loading performance records…' : 'No performance records yet.'}</td></tr>}</tbody>
        </table></div>
        <Pager page={performancePage} pages={performancePages} onChange={setPerformancePage} totalRows={Number(performance?.total ?? 0)}/>
        <h3 className="report-section-heading">Performance by timeframe</h3>
        <div className="table-wrap"><table><thead><tr><th>TIMEFRAME</th><th>SIGNALS</th><th>TP1</th><th>TP2</th><th>TP3</th><th>STOPS</th><th>EXPIRED</th></tr></thead><tbody>
          {timeframes.length ? timeframes.map(([tf, v]) => <tr key={tf}><td>{tf}</td><td>{v.signals}</td><td>{v.tp1}</td><td>{v.tp2}</td><td>{v.tp3}</td><td>{v.stops}</td><td>{v.expired}</td></tr>) : <tr><td colSpan={7} className="table-empty">{performanceLoading ? 'Loading results…' : 'No archived outcomes yet.'}</td></tr>}
        </tbody></table></div>
        <h3 className="report-section-heading">Performance by signal grade</h3>
        <div className="table-wrap"><table><thead><tr><th>GRADE</th><th>SIGNALS</th><th>TP3</th><th>STOPS</th><th>EXPIRED</th></tr></thead><tbody>
          {grades.length ? grades.map(([grade, v]) => <tr key={grade}><td>{grade}</td><td>{v.signals}</td><td>{v.tp3}</td><td>{v.stops}</td><td>{v.expired}</td></tr>) : <tr><td colSpan={5} className="table-empty">Grade breakdown will appear as signals are archived.</td></tr>}
        </tbody></table></div>
        <div className="notice notice-warn"><AlertTriangle size={15}/> Accuracy counts TP3 outcomes against completed TP3 or stop outcomes only. Expired and open signals are excluded. These are market-price observations, not broker fills. Expectancy, drawdown and probability calibration are deliberately not reported until actual executed positions and equity history are available.</div>
      </section>
    </div>
  )
}

function SettingsPage() {
  return (
    <div className="content-grid">
      <section className="panel">
        <h3>Market and account</h3>
        <div className="field-group">
          <label>DEFAULT MARKET</label>
          <div className="notice">Select the active market from the market selector at the top of the workspace.</div>
        </div>
        <div className="field-group">
          <label>DERIV CONNECTION</label>
          <div className="notice">
            <Wifi size={15}/> Public market data is connected separately from account authorization.
          </div>
        </div>
      </section>

      <section className="panel">
        <h3>Platform security</h3>
        <div className="status-list">
          <Status label="Live execution" value="Disabled" tone="slate"/>
          <Status label="API credentials" value="Not stored" tone="slate"/>
          <Status label="Audit logging" value="Planned" tone="blue"/>
        </div>
      </section>
    </div>
  )
}

export default App

import { useEffect, useMemo, useState } from 'react'
import {
  AlertTriangle, BarChart3, BriefcaseBusiness, CalendarDays, ChevronDown,
  ChevronRight, CircleAlert, Database, FileSearch, Filter, LineChart,
  ListFilter, LoaderCircle, Search, ShieldCheck, Sparkles,
} from 'lucide-react'
import { getJson } from './api'

const NAV = [
  ['universe', '观察池', ListFilter],
  ['research', '研究明细', FileSearch],
  ['portfolio', '组合持仓', BriefcaseBusiness],
  ['earnings', '预期差', CalendarDays],
]
const MARKET_LABEL = { US: '美股', HK: '港股', CN: 'A股', INDEX: '指数', FUTURE: '期货', CRYPTO: '加密' }
const CATEGORY_LABEL = { valuation: '估值', quality: '质量', technical: '技术', flow: '资金', risk: '风控', unit_economics: '单位经济', demand: '需求', expectation_gap: '预期差' }

function display(value, fallback = '待补') {
  return value?.value === null || value?.value === undefined ? fallback : (value.display || String(value.value))
}

function ValueText({ value, className = '' }) {
  if (!value || value.value === null) return <span className={`pending ${className}`} title={value?.reason}>{value?.display || '待补'}</span>
  return <span className={className} title={`${value.source} · ${value.tier} · ${value.as_of} · ${value.method}`}>{display(value)}</span>
}

function Score({ value }) {
  if (!value || value.value === null) return <span className="score pending-score" title={value?.reason}>待补</span>
  const score = Number(value.value)
  const tone = score >= 75 ? 'high' : score >= 55 ? 'medium' : score >= 35 ? 'watch' : 'low'
  return <span className={`score ${tone}`} title={`${value.source} · ${value.as_of}`}>{display(value)}</span>
}

export default function App() {
  const [page, setPage] = useState('universe')
  const [universe, setUniverse] = useState(null)
  const [portfolio, setPortfolio] = useState(null)
  const [calendar, setCalendar] = useState(null)
  const [quadrant, setQuadrant] = useState(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [selectedCode, setSelectedCode] = useState('')

  useEffect(() => {
    getJson('/api/universe').then((data) => {
      setUniverse(data)
      const first = data.markets?.find((group) => group.items.length)?.items[0]
      if (first) setSelectedCode(first.code)
    }).catch((reason) => setError(reason.message)).finally(() => setLoading(false))
  }, [])

  useEffect(() => {
    if (page === 'portfolio' && !portfolio) getJson('/api/portfolio').then(setPortfolio).catch((reason) => setError(reason.message))
    if (page === 'earnings' && !calendar) Promise.all([getJson('/api/earnings/calendar'), getJson('/api/earnings/quadrant')]).then(([a, b]) => { setCalendar(a); setQuadrant(b) }).catch((reason) => setError(reason.message))
  }, [page, portfolio, calendar])

  return <div className="app-shell">
    <aside className="sidebar">
      <div className="brand"><span className="brand-mark"><BarChart3 size={20} /></span><div><b>QY RESEARCH</b><small>Evidence Console</small></div></div>
      <nav>{NAV.map(([key, label, Icon]) => <button key={key} className={page === key ? 'active' : ''} onClick={() => setPage(key)}><Icon size={17} /><span>{label}</span></button>)}</nav>
      <div className="trust"><ShieldCheck size={16} /><div><b>只读模式</b><small>数据与评分不可修改</small></div></div>
    </aside>
    <main>
      <header className="topbar"><div><p className="eyebrow">INVESTMENT RESEARCH SYSTEM</p><h1>{NAV.find(([key]) => key === page)?.[1]}</h1></div><div className="asof"><span>数据时点</span><b>{universe?.as_of || '载入中'}</b></div></header>
      {universe && <HealthBar health={universe.health} />}
      {error && <div className="error"><CircleAlert size={17} />{error}</div>}
      {loading ? <Loading /> : <>
        {page === 'universe' && <UniversePage data={universe} selectedCode={selectedCode} setSelectedCode={setSelectedCode} />}
        {page === 'research' && <ResearchPage universe={universe} code={selectedCode} setCode={setSelectedCode} />}
        {page === 'portfolio' && <PortfolioPage data={portfolio} />}
        {page === 'earnings' && <EarningsPage calendar={calendar} quadrant={quadrant} />}
      </>}
    </main>
    <MobileNav page={page} setPage={setPage} />
  </div>
}

function HealthBar({ health }) {
  return <section className="healthbar"><span className="health-title"><Database size={15} />数据体检</span>{health.metrics.map((metric) => <div key={metric.label}><span>{metric.label}</span><b>{display(metric.available)}/{display(metric.total)}</b></div>)}<small>截至 {health.as_of}</small></section>
}

function UniversePage({ data, setSelectedCode }) {
  const [market, setMarket] = useState(data.markets[0]?.market || 'US')
  const [watcher, setWatcher] = useState('')
  const [template, setTemplate] = useState('')
  const [query, setQuery] = useState('')
  const [panel, setPanel] = useState('')
  const [expanded, setExpanded] = useState('')
  const group = data.markets.find((item) => item.market === market)
  const watchers = [...new Set(data.markets.flatMap((item) => item.items.flatMap((row) => row.watchers)))].sort()
  const templates = [...new Set(data.markets.flatMap((item) => item.items.map((row) => row.template).filter(Boolean)))].sort()
  const items = useMemo(() => (group?.items || []).filter((item) =>
    (!watcher || item.watchers.includes(watcher)) && (!template || item.template === template) && (!query || `${item.code}${item.name}`.toLowerCase().includes(query.toLowerCase()))
  ), [group, watcher, template, query])
  const toggle = (code) => { setExpanded(expanded === code ? '' : code); setSelectedCode(code) }
  return <section className="page-body">
    <div className="toolbar">
      <div className="market-tabs">{data.markets.map((item) => <button key={item.market} className={market === item.market ? 'active' : ''} onClick={() => { setMarket(item.market); setExpanded('') }}>{MARKET_LABEL[item.market] || item.market}<span>{item.items.length}</span></button>)}</div>
      <div className="readonly-actions"><button onClick={() => setPanel(panel === 'diagnosis' ? '' : 'diagnosis')}><ShieldCheck size={15} />体检</button><button onClick={() => setPanel(panel === 'optimization' ? '' : 'optimization')}><Sparkles size={15} />优化</button></div>
    </div>
    {panel && <div className="analysis-strip"><b>{panel === 'diagnosis' ? '批次体检' : '研究优先级'}</b>{(panel === 'diagnosis' ? data.diagnosis : data.optimization).map((line) => <span key={line}>{line}</span>)}</div>}
    <div className="filters"><Filter size={15} /><label><Search size={14} /><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="代码或名称" /></label><select value={watcher} onChange={(event) => setWatcher(event.target.value)}><option value="">全部关注人</option>{watchers.map((item) => <option key={item}>{item}</option>)}</select><select value={template} onChange={(event) => setTemplate(event.target.value)}><option value="">全部模板</option>{templates.map((item) => <option key={item}>{item}</option>)}</select><span>{items.length} 只</span></div>
    <div className="table-wrap"><table className="universe-table"><thead><tr><th>标的</th><th>关注人</th><th>模板</th><th>分数</th><th>关注等级</th><th>打分方式</th><th>现价</th><th></th></tr></thead><tbody>{items.map((item) => <UniverseRows key={item.code} item={item} expanded={expanded === item.code} onToggle={() => toggle(item.code)} />)}</tbody></table></div>
  </section>
}

function UniverseRows({ item, expanded, onToggle }) {
  return <>
    <tr className={item.p1_triggers.length ? 'p1-row' : ''} onClick={onToggle}>
      <td><b>{item.code}</b><small>{item.name}</small></td><td>{item.watchers.join(' / ')}</td><td><span className="template">{item.template || '待补'}</span></td><td><Score value={item.score} /></td><td><span className={`rating ${item.attention_level === 'Avoid' ? 'avoid' : ''}`}>{item.attention_level}</span></td><td>{item.scoring_method}</td><td><ValueText value={item.price} /></td><td>{expanded ? <ChevronDown size={16} /> : <ChevronRight size={16} />}</td>
    </tr>
    {expanded && <tr className="expanded-row"><td colSpan="8"><ResearchLedger code={item.code} compact /></td></tr>}
  </>
}

function ResearchPage({ universe, code, setCode }) {
  const all = universe.markets.flatMap((group) => group.items)
  return <section className="page-body research-page"><div className="research-selector"><label>标的<select value={code} onChange={(event) => setCode(event.target.value)}>{all.map((item) => <option value={item.code} key={item.code}>{item.code} · {item.name}</option>)}</select></label><span>总分 → 类别 → 因子 → 公式输入 → 来源</span></div>{code && <ResearchLedger code={code} />}</section>
}

function ResearchLedger({ code, compact = false }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  useEffect(() => { setData(null); getJson(`/api/symbol/${encodeURIComponent(code)}`).then(setData).catch((reason) => setError(reason.message)) }, [code])
  if (error) return <div className="error">{error}</div>
  if (!data) return <Loading inline />
  return <div className={`ledger ${compact ? 'compact' : ''}`}>
    <div className="ledger-head"><div><p>{data.item.market} · {data.item.template || '未路由模板'}</p><h2>{data.item.name} <span>{data.item.code}</span></h2></div><div className="score-summary"><Score value={data.score || data.item.score} /><span>{data.item.attention_level}</span></div></div>
    {data.redistribution_notes?.length > 0 && <div className="redistribution"><AlertTriangle size={16} /><div><b>权重重分配</b>{data.redistribution_notes.map((note) => <span key={note}>{note}</span>)}</div></div>}
    {data.categories?.length ? <div className="category-list">{data.categories.map((category) => <Category key={category.category} category={category} />)}</div> : <div className="empty"><Database size={22} /><b>评分明细账待补</b><span>{data.reason}</span></div>}
  </div>
}

function Category({ category }) {
  const [open, setOpen] = useState(true)
  return <section className="category"><button className="category-head" onClick={() => setOpen(!open)}><span>{open ? <ChevronDown size={16} /> : <ChevronRight size={16} />}<b>{CATEGORY_LABEL[category.category] || category.category}</b></span><ValueText value={category.contribution} /></button>{open && <div className="factor-list">{category.factors.map((factor) => <Factor key={factor.factor_id} factor={factor} />)}</div>}</section>
}

function Factor({ factor }) {
  const [open, setOpen] = useState(false)
  return <div className="factor"><button className="factor-row" onClick={() => setOpen(!open)}><span>{open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}<b>{factor.factor_id}</b><small>{factor.scoring_method}</small></span><ValueText value={factor.raw_value} /><ValueText value={factor.percentile} /><ValueText value={factor.factor_score} /><ValueText value={factor.contribution} /></button>{open && <div className="derivation"><div><b>计算口径</b><code>{factor.derivation.formula}</code><span>{factor.note || factor.status}</span></div>{factor.derivation.inputs.map((input) => <details key={input.field}><summary><span>{input.field}</span><ValueText value={input.value} /></summary><ValueMetadata value={input.value} /></details>)}</div>}</div>
}

function ValueMetadata({ value }) {
  return <dl className="metadata"><div><dt>来源</dt><dd>{value.source}</dd></div><div><dt>等级</dt><dd>{value.tier}</dd></div><div><dt>时点</dt><dd>{value.as_of}</dd></div><div><dt>抓取</dt><dd>{value.fetched}</dd></div><div><dt>口径</dt><dd>{value.method}</dd></div>{value.reason && <div><dt>状态</dt><dd>{value.reason}</dd></div>}</dl>
}

function PortfolioPage({ data }) {
  if (!data) return <Loading />
  return <section className="page-body">
    <div className="portfolio-summary"><div><small>组合总市值 · {data.base_currency}</small><h2><ValueText value={data.total_value} /></h2><span>{data.total_value.reason || `汇率日 ${data.total_value.as_of}`}</span></div><div><small>持仓数</small><h2>{data.holdings.length}</h2><span>风险与缺口置顶</span></div></div>
    <div className="table-wrap"><table><thead><tr><th>持仓</th><th>账户</th><th>数量</th><th>成本</th><th>本币市值</th><th>统一币种市值</th><th>当前评分</th><th>研究状态</th></tr></thead><tbody>{data.holdings.map((item) => <tr key={item.code} className={item.linkage_status !== '正常' ? 'warning-row' : ''}><td><b>{item.code}</b><small>{item.name}</small></td><td>{item.account}</td><td><ValueText value={item.shares} /></td><td><ValueText value={item.average_cost} /></td><td><ValueText value={item.market_value_local} /></td><td><ValueText value={item.market_value_base} /></td><td><Score value={item.current_score} /></td><td><span className="linkage">{item.linkage_status}</span><small>{item.research_status}</small></td></tr>)}</tbody></table></div>
    <section className="attention"><h2>高分未持仓</h2><div>{data.suggested_attention.map((item) => <span key={item.code}><b>{item.code}</b><Score value={item.score} /></span>)}</div></section>
  </section>
}

function EarningsPage({ calendar, quadrant }) {
  if (!calendar || !quadrant) return <Loading />
  const future = calendar.items.filter((item) => item.stage === 'future_7d')
  const released = calendar.items.filter((item) => item.stage === 'released')
  return <section className="page-body earnings-page">
    <div className="earnings-grid"><CalendarColumn title="未来 7 天" items={future} /><CalendarColumn title="最近已发布" items={released} /></div>
    <section className="quadrants"><div className="section-head"><div><p className="eyebrow">EARNINGS REACTION</p><h2>预期差四象限</h2></div><span>{quadrant.as_of}</span></div>{quadrant.full.length ? <div className="quadrant-grid">{quadrant.full.map((item) => <div key={item.symbol}>{item.symbol}</div>)}</div> : <div className="empty"><LineChart size={24} /><b>完整四象限快照待补</b><span>{quadrant.reason}</span></div>}
      <div className="degraded"><b>A股 · 降级版</b><span>仅展示同比 / 环比 / 指引方向，不使用 beat / miss 结论。</span>{quadrant.degraded_cn.map((item) => <span key={item.symbol}>{item.symbol}</span>)}</div>
    </section>
    {calendar.ai_drafts.map((draft) => <article key={draft.id} className="ai-draft"><span>AI 草稿 · 未确认</span>{draft.text}</article>)}
  </section>
}

function CalendarColumn({ title, items }) {
  return <section className="calendar-column"><h2>{title}<span>{items.length}</span></h2>{items.length ? items.map((item) => <article key={`${item.symbol}-${item.event_date}`}><div className="date-block"><b>{item.event_date.slice(8)}</b><span>{item.event_date.slice(5, 7)}月</span></div><div><b>{item.symbol}</b><span>{item.date_type === 'ACTUAL' ? '已确认日期' : '估算日期'} · {item.source} · {item.tier}</span><small>{item.beat_history.reason}</small></div><Score value={item.score} /></article>) : <div className="empty small"><CalendarDays size={20} /><span>暂无事件</span></div>}</section>
}

function MobileNav({ page, setPage }) {
  return <nav className="mobile-nav">{NAV.map(([key, label, Icon]) => <button key={key} className={page === key ? 'active' : ''} onClick={() => setPage(key)}><Icon size={18} /><span>{label}</span></button>)}</nav>
}

function Loading({ inline = false }) {
  return <div className={`loading ${inline ? 'inline' : ''}`}><LoaderCircle size={20} className="spin" /><span>读取已落盘结果</span></div>
}

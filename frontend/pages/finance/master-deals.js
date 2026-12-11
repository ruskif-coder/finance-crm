/**
 * Реестр мастер-сделок (Финансы, 19.10.2026) — по хендоффу «мастер и шапка» (docs/мастер и шапка.zip, макет «реестр»).
 * Пакеты закрытия месяца: статус, что нужно сейчас, действие прямо из строки (шаги-отметки), договор, ДС, суммы, прибыль.
 * Право `master_deals` (нет / просмотр / редактирование); прибыль — только с `master_deals_finance` (сервер без него не отдаёт).
 * Правила шагов — на сервере (`master_deal/status.py`, `issue.py`); строка лишь зовёт ту же ручку, что кнопка в карточке.
 */
import { Fragment, useCallback, useEffect, useMemo, useState } from 'react'
import Head from 'next/head'
import Link from 'next/link'
import { useRouter } from 'next/router'
import Navbar from '@/components/Navbar'
import { pageAccess } from '@/lib/pageGuard'
import { can, getPermissions } from '@/lib/auth'
import api, { auth } from '@/lib/api'
import useRefreshOnReturn from '@/lib/useRefreshOnReturn'
import { fmtDate, fmtDateTimeShort } from '@/lib/dates'
import { shortAnnexNumber } from '@/lib/annexNumber'
import { monthLabel, pctComma, rub0 } from '@/lib/salesFormat'
import { plural } from '@/components/master/kit'
import { MasterStatusPill, TODO_DOT } from '@/lib/masterStatus'
import { NoAccessScreen, PortalPopover, MONO, UI } from '@/components/salesTableKit'
import ActionCell from '@/components/master/registry/ActionCell'
import Chips from '@/components/master/registry/Chips'
import ChannelChip from '@/components/master/registry/ChannelChip'
import CopyCode from '@/components/CopyCode'
import ExpandedRow, { navyZone } from '@/components/master/registry/ExpandedRow'
import { useThemeKey } from '@/lib/theme'
import StatusBar from '@/components/master/registry/StatusBar'
import EdoBulkModal from '@/components/master/registry/EdoBulkModal'
import AnnulChoiceModal from '@/components/master/registry/AnnulChoiceModal'
import { CAPS, KEEP } from '@/components/master/registry/kit'
import { detailText } from '@/lib/loadError'
import { ST } from '@/lib/statusModel'

// 15 колонок хендоффа v2 (21.10.2026): ширины фиксированных — как в макете; текстовые — без жёсткого минимума (`minmax(0,…)`, доли — из
// макета): делят свободное место и обрезаются многоточием, полный текст в title. Окно владельца ≈ 2000 px — минимумы макета (200 px)
// туда не влезали (урок 19.10); прокрутка — лишь на окне уже 1800 px.
const COLS = '84px 76px 150px minmax(200px,1.6fr) 150px 96px minmax(140px,1.2fr) minmax(60px,0.6fr) minmax(80px,1fr) minmax(80px,1fr) 136px 52px 104px 104px 142px'
// Порядок вкладок — как в конвейере, но «ждём закрытия» перед «черновиком» (владелец 23.11.2026). На уровне модуля: это
// константа, и внутри компонента она давала предупреждение хуков (`ord` в зависимостях useMemo) — а гейт сборки считает их штукой.
const TAB_ORDER = [ST.WAIT_CLOSE, ST.DRAFT, ST.AGREE, ST.WAIT_1C, ST.ISSUE, ST.WAIT_CONTRACTOR, ST.WAIT_REDO, ST.WAIT_PAY, ST.WAIT_SCANS, ST.ARCHIVE]
const ord = (k) => { const i = TAB_ORDER.indexOf(k); return i === -1 ? TAB_ORDER.length : i }

function SortHeader({ k, children, align, sort, onToggle }) {
  const active = sort?.key === k
  return (
    <button type="button" onClick={() => onToggle(k)} title={active ? (sort.dir === 'asc' ? 'Сортировка по возрастанию' : 'Сортировка по убыванию') : 'Сортировать'}
      style={{ display: 'inline-flex', alignItems: 'center', justifyContent: align === 'right' ? 'flex-end' : 'flex-start', gap: 4,
        padding: 0, border: 0, background: 'none', color: active ? 'var(--accent-fg)' : 'inherit', font: 'inherit', letterSpacing: 'inherit',
        textTransform: 'inherit', cursor: 'pointer', textAlign: align || 'left', whiteSpace: 'nowrap' }}>
      {children}<span aria-hidden style={{ fontSize: 9, opacity: active ? 1 : 0.45 }}>{active ? (sort.dir === 'asc' ? '▲' : '▼') : '↕'}</span>
    </button>
  )
}
export default function MasterDealsRegistry() {
  const router = useRouter()
  // NAVY: оформление как у «Моих сделок» (navy.css, .navy-scr) — фон, мягкие кнопки, расхлоп пакета продолжением строки (18.11.2026)
  const zone = navyZone(useThemeKey())
  const [mounted, setMounted] = useState(false)
  const [data, setData] = useState(null)
  const [err, setErr] = useState('')
  const [q, setQ] = useState('')
  const [month, setMonth] = useState('')
  const [monthOpen, setMonthOpen] = useState(false)
  const [tab, setTab] = useState(KEEP)
  const [sort, setSort] = useState(null)          // {key, dir} — клик по заголовку
  const [asking, setAsking] = useState(null)
  const [bulkOpen, setBulkOpen] = useState(false)
  const [annulCode, setAnnulCode] = useState(null)
  const [expanded, setExpanded] = useState(null)       // один расхлоп одновременно
  const [moved, setMoved] = useState({})            // код → статус, в который строка только что ушла (держим 3 с)
  const [rights, setRights] = useState({ edit: false, fin: false, signList: false, signEdit: false })
  useEffect(() => {
    setMounted(true)
    const p = getPermissions()
    setRights({ edit: can(p, 'master_deals', 'edit'), fin: can(p, 'master_deals_finance', 'view'),
      signList: can(p, 'edo_requests', 'view'), signEdit: can(p, 'edo_requests', 'edit'),
      revert: can(p, 'master_deals_revert', 'edit'),
      edoBulk: can(p, 'master_deals_sign', 'edit') })
  }, [])
  const signView = router.query.view === 'sign'
  const access = pageAccess(router.pathname, mounted)

  const load = useCallback(async () => {
    setErr('')
    try { setData((await api.get('/master-deals/registry/list', auth())).data) }
    catch (e) { setErr(detailText(e, 'Не удалось загрузить мастер-сделки')); setData({ rows: [], statuses: [], hidden: [] }) }
  }, [])
  const cancelRequest = useCallback(async (id) => {
    setErr('')
    try { await api.post(`/edo/requests/${id}/cancel`, {}, auth()); await load() }
    catch (e) { setErr(detailText(e, 'Заявка не отменена')) }
  }, [load])
  const syncEdo = useCallback(async () => {
    setErr('')
    try { await api.post('/edo/sync', {}, auth()); await load() }
    catch (e) { setErr(detailText(e, 'Проверка статусов не прошла')) }
  }, [load])
  useEffect(() => { if (access === 'ok') load() }, [access, load])
  useRefreshOnReturn(load, { enabled: access === 'ok' && !asking })
  useEffect(() => {
    if (!monthOpen) return undefined
    const off = (e) => { if (!e.target.closest('[data-pop-root]')) setMonthOpen(false) }
    document.addEventListener('mousedown', off)
    return () => document.removeEventListener('mousedown', off)
  }, [monthOpen])
  useEffect(() => {
    if (!asking) return undefined
    const off = (e) => { if (!e.target.closest('[data-pop-root]')) setAsking(null) }
    document.addEventListener('mousedown', off)
    return () => document.removeEventListener('mousedown', off)
  }, [asking])

  const rows = useMemo(() => data?.rows || [], [data])
  const hidden = useMemo(() => new Set(data?.hidden || []), [data])
  const byMonth = useMemo(() => rows.filter(r => !month || r.period === month), [rows, month])
  const bySearch = useMemo(() => {
    const s = q.trim().toLowerCase()
    // и по коду исходной сделки (владелец 12.11.2026): «T6WY56» находит пакет, в котором она
    return byMonth.filter(r => !s || [r.code, r.contract?.number, r.counterparty, r.payer, ...r.advertisers, ...r.brands, ...(r.deal_codes || [])].join(' ').toLowerCase().includes(s))
  }, [byMonth, q])
  // Порядок вкладок и «ждём сканы» — см. TAB_ORDER выше.
  const inTab = useCallback((r) => {
    if (tab === KEEP) return !hidden.has(r.status)
    if (r.status === tab) return true
    // «Ждём сканы»: бумажный пакет дублируется сюда из «ждём оплату», пока нет подписанных документов (владелец 23.11.2026)
    return tab === ST.WAIT_SCANS && !!r.scans
  }, [tab, hidden])
  const shown = useMemo(() => (signView
    ? bySearch.filter(r => (r.requests || []).length)
    : bySearch.filter(r => inTab(r) || moved[r.code])), [bySearch, inTab, moved, signView])
  const sortValue = (r, key) => ({
    code: r.code,
    channel: r.channel || '',
    status: ord(r.status),
    todo: r.todo?.text || '',
    month: r.period || '',
    contract: `${r.contract?.number || ''} ${r.counterparty || ''}`.trim(),
    ds: (r.ds || []).join(' '),
    advertisers: (r.advertisers || []).join(' '),
    brands: (r.brands || []).join(' '),
    built_by: r.built_by || '',
    deals: r.deals ?? (r.deal_codes || []).length,
    net: r.net,
    gross: r.gross,
    profit: r.efficiency?.profit,
  }[key])
  const sorted = useMemo(() => {
    if (!sort) return shown
    const dir = sort.dir === 'asc' ? 1 : -1
    return [...shown].sort((a, b) => {
      const av = sortValue(a, sort.key)
      const bv = sortValue(b, sort.key)
      if (av === null || av === undefined || av === '') return 1
      if (bv === null || bv === undefined || bv === '') return -1
      if (typeof av === 'number' && typeof bv === 'number') return (av - bv) * dir
      return String(av).localeCompare(String(bv), 'ru') * dir
    })
  }, [shown, sort])
  const toggleSort = (key) => setSort(s => s?.key === key ? { key, dir: s.dir === 'asc' ? 'desc' : 'asc' } : { key, dir: 'asc' })
  const sortHead = (k, children, align) => <SortHeader k={k} align={align} sort={sort} onToggle={toggleSort}>{children}</SortHeader>
  const requestCount = useMemo(() => rows.filter(r => (r.requests || []).length).length, [rows])
  const tabs = useMemo(() => [KEEP, ...(data?.statuses || []).slice().sort((a, b) => ord(a) - ord(b))].map(key => ({
    key, count: bySearch.filter(r => (key === KEEP ? !hidden.has(r.status)
      : r.status === key || (key === ST.WAIT_SCANS && !!r.scans))).length })), [data, bySearch, hidden])
  const months = useMemo(() => [...new Set(rows.map(r => r.period))].sort().reverse(), [rows])

  const done = useCallback(async (r) => {
    setAsking(null)
    const before = r.status
    const fresh = (await api.get('/master-deals/registry/list', auth())).data
    setData(fresh)
    const now = fresh.rows.find(x => x.code === r.code)
    if (now && now.status !== before) {
      setMoved(m => ({ ...m, [r.code]: now.status_label || now.status }))
      setTimeout(() => setMoved(m => { const n = { ...m }; delete n[r.code]; return n }), 3000)
    }
  }, [])

  const withSum = shown.filter(r => r.net != null)
  const tNet = withSum.reduce((a, r) => a + r.net, 0)
  const tGross = withSum.reduce((a, r) => a + (r.gross || 0), 0)
  const withProfit = withSum.filter(r => r.efficiency && r.efficiency.profit != null)
  const tProfit = withProfit.reduce((a, r) => a + r.efficiency.profit, 0)
  // маржа — от суммы ДС до СК, как у строк и карточки (`efficiency.gross`, владелец 27.10.2026), а не от выручки после скидки
  const tRev = withProfit.reduce((a, r) => a + (r.efficiency.gross ?? r.efficiency.revenue), 0)
  const noSum = shown.length - withSum.length
  const filtered = !!q || !!month || tab !== KEEP
  const cols = rights.fin ? COLS : COLS.replace(/ 142px$/, '')

  const head = <><Head><title>Мастер-сделки · Финансы | SIMB-AD ERP</title></Head><Navbar active="master_deals" /></>
  if (access === 'denied') return <NoAccessScreen title="Мастер-сделки: нет доступа" what="Мастер-сделки" nav={head} />

  return (
    <div className="navy-scr" style={{ minHeight: '100vh', background: 'var(--page-bg) fixed', fontFamily: UI, color: 'var(--text-primary)' }}>
      {head}
      <div style={{ maxWidth: 2500, margin: '0 auto', padding: '22px 28px 40px', display: 'flex', flexDirection: 'column', gap: 14 }}>
        <div style={{ position: 'relative', zIndex: 20, display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div style={{ display: 'flex', alignItems: 'flex-start', gap: 16, flexWrap: 'wrap' }}>
            <span style={{ display: 'flex', flexDirection: 'column', gap: 4, marginRight: 8 }}>
              <span style={{ fontSize: 24, fontWeight: 800, letterSpacing: '-0.025em' }}>Мастер-сделки</span>
              <span style={{ fontSize: 12.5, color: 'var(--text-muted)' }}>пакеты закрытия месяца: договор, сделки, ДС и УПД</span>
            </span>
            <div style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 8, flex: '0 0 auto' }}>
              {rights.signList && (
                <span style={{ display: 'inline-flex', alignItems: 'center', height: 36, padding: 3, background: 'var(--bg-card)', border: '1px solid var(--border-card)', borderRadius: 10, gap: 2 }}>
                  <span onClick={() => router.push('/finance/master-deals', undefined, { shallow: true })}
                    style={{ display: 'inline-flex', alignItems: 'center', height: 28, padding: '0 10px', borderRadius: 7, fontSize: 12, fontWeight: 700, cursor: 'pointer',
                      background: signView ? 'transparent' : 'var(--accent-tint)', color: signView ? 'var(--text-muted)' : 'var(--accent-fg)' }}>Реестр</span>
                  <span onClick={() => router.push('/finance/master-deals?view=sign', undefined, { shallow: true })}
                    style={{ display: 'inline-flex', alignItems: 'center', gap: 6, height: 28, padding: '0 10px', borderRadius: 7, fontSize: 12, fontWeight: 700, cursor: 'pointer',
                      background: signView ? 'var(--warning-tint)' : 'transparent', color: signView ? 'var(--warning-fg)' : 'var(--text-muted)' }}>
                    Требует подписи
                    {!!requestCount && <span style={{ fontFamily: MONO, fontSize: 10 }}>{requestCount}</span>}
                  </span>
                </span>
              )}
              {rights.edoBulk && (
                <button type="button" onClick={() => setBulkOpen(true)}
                  style={{ display: 'inline-flex', alignItems: 'center', height: 36, padding: '0 13px', background: 'var(--accent)', border: 'none', borderRadius: 10, fontSize: 12.5, fontWeight: 700, color: 'var(--on-accent)', cursor: 'pointer', whiteSpace: 'nowrap' }}>
                  Выгрузить в ЭДО
                </button>
              )}
              <Link href="/finance/edo-log"
                style={{ display: 'inline-flex', alignItems: 'center', height: 36, padding: '0 13px', background: 'var(--bg-card)', border: '1px solid var(--border-card)', borderRadius: 10, fontSize: 12.5, fontWeight: 700, color: 'var(--text-secondary)', textDecoration: 'none', whiteSpace: 'nowrap' }}>
                Лог Диадок
              </Link>
            </div>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: '10px 16px', flexWrap: 'wrap' }}>
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8, height: 36, padding: '0 12px', background: 'var(--bg-card)', border: '1px solid var(--border-card)', borderRadius: 10, flex: '0 0 320px', minWidth: 220, boxSizing: 'border-box' }}>
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="var(--text-faint)" strokeWidth="1.9" strokeLinecap="round" aria-hidden><circle cx="11" cy="11" r="7" /><path d="M20 20l-3.2-3.2" /></svg>
              <input value={q} onChange={e => setQ(e.target.value)} placeholder="код пакета или сделки, договор, контрагент, бренд…"
                style={{ flex: '1 1 auto', minWidth: 0, border: 0, outline: 'none', background: 'transparent', fontSize: 13, fontFamily: UI, color: 'var(--text-primary)' }} />
            </span>
            <span data-pop-root style={{ position: 'relative', display: 'inline-flex' }}>
              <span onClick={() => setMonthOpen(o => !o)}
                style={{ display: 'inline-flex', alignItems: 'center', gap: 10, height: 36, padding: '0 12px', background: 'var(--bg-card)', border: `1px solid ${monthOpen ? 'var(--accent)' : 'var(--border-card)'}`, borderRadius: 10, fontSize: 13, fontWeight: 600, whiteSpace: 'nowrap', cursor: 'pointer' }}>
                {month ? monthLabel(month) : 'все месяцы'}<span style={{ color: 'var(--text-faint)', fontSize: 10 }}>{monthOpen ? '▴' : '▾'}</span>
              </span>
              <PortalPopover open={monthOpen} minWidth={200} offset={6} style={{ boxShadow: 'var(--shadow-float)' }}>
                {[['', 'все месяцы', rows.length], ...months.map(k => [k, monthLabel(k), rows.filter(r => r.period === k).length])].map(([k, label, n]) => {
                  const on = month === k
                  return (
                    <span key={k || 'all'} onClick={() => { setMonth(k); setMonthOpen(false) }}
                      style={{ display: 'flex', alignItems: 'center', gap: 8, height: 32, padding: '0 10px', borderRadius: 8, background: on ? 'var(--accent-tint)' : 'transparent', color: on ? 'var(--accent-fg)' : 'var(--text-primary)', fontSize: 12.5, fontWeight: on ? 700 : 600, whiteSpace: 'nowrap', cursor: 'pointer' }}>
                      {label}<span style={{ marginLeft: 'auto', fontFamily: MONO, fontSize: 10.5, color: 'var(--text-faint)' }}>{n}</span>
                    </span>
                  )
                })}
              </PortalPopover>
            </span>
            {!signView && <span style={{ flex: '0 0 auto' }}><StatusBar tabs={tabs} value={tab} onPick={setTab} /></span>}
          </div>
        </div>
        {!!err && <div style={{ fontSize: 13, color: 'var(--danger-fg)' }}>{err}</div>}

        {signView && sorted.some(r => (r.requests || []).length) && (
          <div style={{ background: 'var(--warning-tint)', border: '1px solid var(--warning-border)', borderRadius: 14, padding: '12px 16px', display: 'flex', flexDirection: 'column', gap: 8 }}>
            {sorted.flatMap(r => (r.requests || []).map(x => (
              <div key={`${r.code}-${x.id}`} style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', fontSize: 12.5 }}>
                <Link href={`/accounts/master/${r.code}?from=registry`} style={{ fontFamily: MONO, fontWeight: 700, color: 'var(--accent)' }}>{r.code}</Link>
                <span style={{ color: 'var(--text-secondary)' }}>{r.status}</span>
                <span style={{ fontWeight: 700 }}>{x.document_kind || (x.kind === 'аннулировать' ? 'ДС/УПД' : 'конверт')}{x.number ? ` №${x.number}` : ''}</span>
                <span style={{ fontFamily: MONO, fontSize: 10.5, color: 'var(--warning-fg)' }}>{x.state}</span>
                <span style={{ marginLeft: 'auto', display: 'inline-flex', gap: 8, flexWrap: 'wrap' }}>
                  <a href={x.web_link || 'https://diadok.kontur.ru/'} target="_blank" rel="noreferrer" style={{ color: 'var(--accent-fg)', fontWeight: 700 }}>Открыть в Диадоке</a>
                  <button type="button" onClick={syncEdo} style={{ border: 0, background: 'transparent', color: 'var(--accent-fg)', cursor: 'pointer', fontWeight: 700 }}>Проверить статусы</button>
                  {rights.signEdit && (
                    <button type="button" onClick={() => cancelRequest(x.id)} style={{ border: 0, background: 'transparent', color: 'var(--danger-fg)', cursor: 'pointer', fontWeight: 700 }}>Отменить</button>
                  )}
                </span>
              </div>
            )))}
          </div>
        )}

        <div style={{ background: 'var(--bg-card)', border: '1px solid var(--border-card)', boxShadow: 'var(--shadow-card)', borderRadius: 18, padding: '6px 0 0' }}>
          <div style={{ overflowX: 'auto' }}>
            <div style={{ minWidth: 1800, display: 'flex', flexDirection: 'column' }}>
              <div style={{ display: 'grid', gridTemplateColumns: cols, gap: 14, alignItems: 'end', padding: '10px 20px', borderBottom: '1px solid var(--border-card)', ...CAPS }}>
                {sortHead('code', 'Код')}{sortHead('channel', 'Канал')}{sortHead('status', 'Статус')}{sortHead('todo', 'Что нужно сейчас')}<span>Действие</span>{sortHead('month', 'Месяц')}{sortHead('contract', 'Договор · контрагент')}{sortHead('ds', 'ДС')}
                {sortHead('advertisers', 'Рекламодатели')}{sortHead('brands', 'Бренды')}{sortHead('built_by', 'Кто собирает')}{sortHead('deals', 'Сделок', 'right')}
                {sortHead('net', 'До НДС', 'right')}{sortHead('gross', 'С НДС', 'right')}
                {rights.fin && sortHead('profit', 'Прибыль · маржа', 'right')}
              </div>

              {data === null && <div style={{ padding: '40px 20px', textAlign: 'center', fontSize: 13, color: 'var(--text-faint)' }}>Загрузка…</div>}
              {data && !sorted.length && (
                <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 6, padding: '56px 20px' }}>
                  <span style={{ fontSize: 14, fontWeight: 700, color: 'var(--text-secondary)' }}>{signView ? 'Заявок на подпись нет' : rows.length ? 'Под фильтр ничего не попало' : 'Мастер-сделок пока нет'}</span>
                  <span style={{ fontSize: 12, color: 'var(--text-faint)' }}>{signView ? 'заявки появятся, когда пакет выгрузят в ЭДО' : filtered ? 'сбросьте поиск, месяц или статус' : 'пакет создаётся из карточки сделки — «В мастер-сделку»'}</span>
                </div>
              )}

              {sorted.map(r => {
                const t = r.todo
                const arch = r.status === ST.ARCHIVE
                const e = r.efficiency
                const leaving = !!moved[r.code] && !inTab(r)
                const party = r.payer && r.payer !== r.counterparty ? `${r.counterparty || '—'} · плательщик ${r.payer}` : (r.counterparty || '—')
                const isOpen = expanded === r.code
                const toggle = (ev) => { if (ev.target.closest('a,button,input,label,[data-noexp],[data-pop-root]')) return; setExpanded(isOpen ? null : r.code) }
                return (
                  <Fragment key={r.code}>
                  <div onClick={toggle} style={{ display: 'grid', gridTemplateColumns: cols, gap: 14, alignItems: 'center', padding: '12px 20px', borderBottom: '1px solid var(--border-row)', minWidth: 0, cursor: 'pointer',
                    background: moved[r.code] ? 'var(--income-tint)' : isOpen ? 'var(--bg-subtle)' : 'transparent', opacity: leaving ? 0.7 : 1, transition: 'background-color var(--dur-slow) ease, opacity var(--dur-slow) ease' }}>
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, minWidth: 0, overflow: 'hidden' }}>
                      <span aria-hidden style={{ fontSize: 9, color: 'var(--text-faint)', transform: isOpen ? 'rotate(90deg)' : 'none', transition: 'transform var(--dur-base) ease' }}>▸</span>
                      <Link href={`/accounts/master/${r.code}?from=registry`} style={{ fontFamily: MONO, fontSize: 12.5, fontWeight: 700, whiteSpace: 'nowrap', color: 'var(--accent)' }}>{r.code}</Link>
                    </span>
                    <span style={{ display: 'inline-flex', flexDirection: 'column', alignItems: 'flex-start', gap: 4, minWidth: 0 }}>
                      <ChannelChip way={r.channel} />
                      {!!(r.requests || []).length && (
                        <span title={(r.requests || []).map(x => `${x.kind}: ${x.state}`).join('\n')}
                          style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontFamily: MONO, fontSize: 9, fontWeight: 700, color: 'var(--warning-fg)', whiteSpace: 'nowrap' }}>
                          {r.requests.length} заявк{r.requests.length === 1 ? 'а' : 'и'}
                          {signView && rights.signEdit && r.requests.map(x => (
                            <button key={x.id} type="button" data-noexp title={`Отменить заявку: ${x.kind}`}
                              onClick={(ev) => { ev.stopPropagation(); cancelRequest(x.id) }}
                              style={{ border: 0, background: 'transparent', color: 'var(--danger-fg)', cursor: 'pointer', padding: '0 2px', fontSize: 12, lineHeight: 1 }}>×</button>
                          ))}
                        </span>
                      )}
                    </span>
                    <span style={{ display: 'flex', flexDirection: 'column', gap: 3, minWidth: 0 }}>
                      <MasterStatusPill status={r.status} label={r.status} />
                      {r.docs_total != null && (
                        <span title="Подписано документов · оплачено комплектов" style={{ fontFamily: MONO, fontSize: 9, color: 'var(--text-faint)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                          подписано {r.signed}/{r.docs_total}
                          {r.kits_total ? ` · оплачено ${r.paid_kits}/${r.kits_total}` : ''}
                        </span>
                      )}
                    </span>
                    <span title={t ? `${t.text} — очередь: ${t.who}` : 'пакет закрыт'} style={{ display: 'flex', alignItems: 'flex-start', gap: 9, minWidth: 0 }}>
                      <span aria-hidden style={{ width: 8, height: 8, borderRadius: 2, background: t && !arch ? TODO_DOT[t.tone] : 'transparent', flex: '0 0 8px', marginTop: 5 }} />
                      <span style={{ display: 'flex', flexDirection: 'column', gap: 2, minWidth: 0 }}>
                        <span style={{ fontSize: 12.5, fontWeight: 600, lineHeight: 1.35, color: !t || arch ? 'var(--text-faint)' : t.tone === 'bad' ? 'var(--danger-fg)' : 'var(--text-primary)' }}>{t ? t.text : '—'}</span>
                        {!!t && <span style={{ ...CAPS, letterSpacing: '.06em', color: 'var(--text-faint)' }}>очередь: {t.who}</span>}
                      </span>
                    </span>
                    <ActionCell r={{ ...r, moved: moved[r.code] }} canEdit={rights.edit} open={asking === r.code}
                      onAsk={() => setAsking(a => (a === r.code ? null : r.code))} onClose={() => setAsking(null)} onDone={() => done(r)}
                      onExpand={() => setExpanded(r.code)} onAnnul={rights.revert ? () => setAnnulCode(r.code) : undefined}
                      onReturn={rights.revert ? () => { const reason = window.prompt('Вернуть в 1С — с причиной: что переделываем'); if (!reason?.trim()) return
                        api.post(`/master-deals/${r.code}/back`, { to: ST.WAIT_1C, reason: reason.trim() }, auth()).then(load).catch(e => setErr(detailText(e, 'Не удалось вернуть в 1С')))
                      } : undefined}
                      onRedraft={rights.revert ? () => api.post(`/master-deals/${r.code}/edo/send`, {}, auth()).then(load).catch(e => setErr(detailText(e, 'Повторная выгрузка не создана'))) : undefined}
                      onDsReissue={rights.revert ? () => { const reason = window.prompt('Пересобрать ДС — с причиной: что не так в документе'); if (!reason?.trim()) return
                        api.post(`/master-deals/${r.code}/edo/reissue-ds`, { reason: reason.trim() }, auth()).then(load).catch(e => setErr(detailText(e, 'ДС не отправлен на пересборку')))
                      } : undefined}
                      onRecall={rights.revert ? () => { const reason = window.prompt('Вернуть бухгалтеру в 1С — с причиной: что не так с документами'); if (!reason?.trim()) return
                        api.post(`/master-deals/${r.code}/back`, { to: ST.WAIT_1C, reason: reason.trim() }, auth()).then(load).catch(e => setErr(detailText(e, 'Не удалось вернуть бухгалтеру')))
                      } : undefined} />
                    <span style={{ fontSize: 12.5, color: 'var(--text-secondary)', whiteSpace: 'nowrap' }}>{monthLabel(r.period)}</span>
                    <span style={{ display: 'flex', flexDirection: 'column', gap: 2, minWidth: 0 }}>
                      {/* Три строки — номер, дата, контрагент (владелец 07.11.2026: дата договора обрезалась многоточием) */}
                      {/* номер и дата договора копируются по клику, строка при этом не раскрывается (владелец 12.11.2026) */}
                      <CopyCode text={r.contract?.number} swap
                        style={{ fontFamily: MONO, fontSize: 11.5, fontWeight: 700, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                        № {r.contract?.number || '—'}</CopyCode>
                      {!!r.contract?.date && (
                        <CopyCode text={fmtDate(r.contract.date)} swap style={{ fontFamily: MONO, fontSize: 11, color: 'var(--text-secondary)', whiteSpace: 'nowrap' }}>
                          от {fmtDate(r.contract.date)}</CopyCode>)}
                      <span title={r.payer ? `Контрагент: ${r.counterparty || '—'}\nПлательщик: ${r.payer}` : (r.counterparty || '')}
                        style={{ fontSize: 11.5, color: 'var(--text-muted)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{party}</span>
                    </span>
                    <span title={r.ds.join(', ')} style={{ fontFamily: MONO, fontSize: 11.5, color: r.ds.length ? 'var(--text-primary)' : 'var(--text-disabled)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {r.ds.length ? r.ds.map(shortAnnexNumber).join(', ') : '—'}</span>
                    <Chips list={r.advertisers} keep={2} max={120} />
                    <Chips list={r.brands} keep={3} max={96} />
                    <span style={{ display: 'flex', flexDirection: 'column', gap: 2, minWidth: 0 }}>
                      <span style={{ fontSize: 12, fontWeight: 600, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{r.built_by || '—'}</span>
                      <span style={{ fontFamily: MONO, fontSize: 9.5, color: 'var(--text-faint)' }}>{r.created_at ? fmtDateTimeShort(r.created_at) : ''}</span>
                    </span>
                    <span style={{ fontFamily: MONO, fontSize: 12.5, fontWeight: 700, textAlign: 'right' }}>{r.deals}</span>
                    <span title={r.net == null ? 'суммы появятся после раскладки на УПД' : 'сумма по комплектам УПД'}
                      style={{ fontFamily: MONO, fontSize: 12.5, fontWeight: 700, textAlign: 'right', whiteSpace: 'nowrap', color: r.net == null ? 'var(--text-disabled)' : 'var(--text-primary)' }}>{r.net == null ? '—' : rub0(r.net)}</span>
                    <span style={{ fontFamily: MONO, fontSize: 12.5, textAlign: 'right', whiteSpace: 'nowrap', color: r.gross == null ? 'var(--text-disabled)' : 'var(--text-secondary)' }}>{r.gross == null ? '—' : rub0(r.gross)}</span>
                    {rights.fin && (e && e.profit != null ? (
                      <span title={`Выручка ${rub0(e.revenue)} − СК ${rub0(e.sk_cost)} − себестоимость ${rub0(e.cost)}${e.estimated.length ? ' (оценка по CPM площадок)' : ''} · до НДС`}
                        style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: 1, whiteSpace: 'nowrap' }}>
                        <span style={{ fontFamily: MONO, fontSize: 12.5, fontWeight: 700, color: e.margin_pct >= 60 ? 'var(--income-fg)' : e.margin_pct >= 45 ? 'var(--text-primary)' : 'var(--warning-fg)' }}>{rub0(e.profit)}</span>
                        <span style={{ fontFamily: MONO, fontSize: 9.5, color: 'var(--text-muted)' }}>маржа {e.margin_pct == null ? '—' : pctComma(e.margin_pct)}</span>
                      </span>
                    ) : (
                      <span title={r.net == null ? 'рентабельность появится после раскладки на УПД' : `нет себестоимости: ${(e?.missing_cost || []).join(', ')}`}
                        style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: 1, whiteSpace: 'nowrap' }}>
                        <span style={{ fontFamily: MONO, fontSize: 12.5, fontWeight: 700, color: 'var(--text-disabled)' }}>—</span>
                        <span style={{ fontFamily: MONO, fontSize: 9.5, color: 'var(--text-disabled)' }}>{r.net == null ? 'после раскладки' : 'нет себестоимости'}</span>
                      </span>
                    ))}
                  </div>
                  {isOpen && <ExpandedRow code={r.code} channel={r.channel} canEdit={rights.edit} onChanged={load} zone={zone} />}
                  </Fragment>
                )
              })}

              {shown.length > 1 && (
                <div style={{ display: 'grid', gridTemplateColumns: cols, gap: 14, alignItems: 'center', padding: '13px 20px', background: 'var(--bg-subtle)', borderRadius: '0 0 18px 18px' }}>
                  <span style={{ gridColumn: 'span 11', fontFamily: MONO, fontSize: 10, fontWeight: 700, letterSpacing: '.08em', textTransform: 'uppercase', color: 'var(--text-muted)' }}>
                    Итого · {shown.length} {plural(shown.length, ['пакет', 'пакета', 'пакетов'])}
                    {!!noSum && <span style={{ marginLeft: 12, fontWeight: 400, textTransform: 'none', letterSpacing: 0, color: 'var(--text-faint)' }}>без {noSum} {plural(noSum, ['пакета', 'пакетов', 'пакетов'])} до раскладки</span>}
                  </span>
                  <span style={{ fontFamily: MONO, fontSize: 12.5, fontWeight: 700, textAlign: 'right' }}>{shown.reduce((a, r) => a + r.deals, 0)}</span>
                  <span title="по пакетам с раскладкой на УПД" style={{ fontFamily: MONO, fontSize: 13, fontWeight: 700, textAlign: 'right', whiteSpace: 'nowrap' }}>{rub0(tNet)}</span>
                  <span style={{ fontFamily: MONO, fontSize: 12.5, color: 'var(--text-secondary)', textAlign: 'right', whiteSpace: 'nowrap' }}>{rub0(tGross)}</span>
                  {rights.fin && (
                    <span title="Итоговая рентабельность по пакетам с раскладкой и себестоимостью" style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: 1, whiteSpace: 'nowrap' }}>
                      <span style={{ fontFamily: MONO, fontSize: 13, fontWeight: 700, color: 'var(--income-fg)' }}>{withProfit.length ? rub0(tProfit) : '—'}</span>
                      <span style={{ fontFamily: MONO, fontSize: 9.5, color: 'var(--text-muted)' }}>{tRev ? `маржа ${pctComma(tProfit / tRev * 100)}` : ''}</span>
                    </span>
                  )}
                </div>
              )}
            </div>
          </div>
        </div>

        <span style={{ display: 'flex', gap: 18, flexWrap: 'wrap', padding: '0 4px', fontSize: 11, color: 'var(--text-muted)' }}>
          {[['info', 'обычный шаг'], ['warn', 'что-то держит пакет'], ['bad', 'без правки данных дальше не пройдёт']].map(([k, l]) => (
            <span key={k} style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}><span aria-hidden style={{ width: 8, height: 8, borderRadius: 2, background: TODO_DOT[k] }} />{l}</span>
          ))}
        </span>
      </div>
      {bulkOpen && <EdoBulkModal rows={rows} onClose={() => setBulkOpen(false)} onDone={load} />}
      {annulCode && <AnnulChoiceModal code={annulCode} onClose={() => setAnnulCode(null)} onDone={load} />}
    </div>
  )
}

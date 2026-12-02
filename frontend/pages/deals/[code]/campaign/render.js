/**
 * Макет снимка «Отчёт по рекламной кампании» — формат 1600 px, NAVY день.
 *
 * Дизайн финальный (архив `docs/campaign-report-navy-dev.zip`, 02.12.2026): шапка с
 * логотипом и типом отчёта, тёмная KPI-панель, карточка графика на всю ширину, полоса
 * итогов и служебный подвал. Дневной таблицы в этом макете НАМЕРЕННО нет.
 *
 * Страница только рисует: данные кладёт сайдкар в `window.__RK_SHOT__` перед снимком
 * (см. `/api/sales/deals/{id}/campaign.png`), готовность — `window.__RK_SHOT_READY__`.
 */
import Head from 'next/head'
import { useEffect, useState } from 'react'

const C = {
  reportBg: '#F2F6FA', card: '#FFFFFF', subtle: '#EDF2F6',
  borderCard: '#D8E1EA', borderInner: '#E3E9EF',
  ink: '#101820', sec: '#2D3E50', muted: '#5E6F82', faint: '#7C8EA3',
  money: '#2F8C74', moneyFg: '#1F6653', bar: '#344B5E', grid: '#E3E9EF',
  sumBg: '#293A47', sumInner: '#314452', sumLine: '#435563', sumText: '#F7FAFC',
  sumMuted: '#B7C6D2', sumFaint: '#93A6B8', sumAccent: '#7FD3B6',
}
const UI = "'Manrope', system-ui, sans-serif"
const MONO = "'JetBrains Mono', ui-monospace, monospace"

const groupNum = (v) => String(Math.round(Number(v) || 0)).replace(/\B(?=(\d{3})+(?!\d))/g, '\u00a0')
const num = (v) => (v == null || v === '' ? '—'
  : String(Math.round(Number(v) || 0)).replace(/\B(?=(\d{3})+(?!\d))/g, '\u00a0'))
const pct = (v, digits = 1) => (v == null ? '—' : String(Number(v).toFixed(digits)).replace('.', ',') + ' %')
const rub = (v) => (v == null ? '—' : groupNum(v) + ' \u20bd')
const iso = (d) => {
  const s = String(d || '')
  if (/^\d{4}-\d{2}-\d{2}/.test(s)) { const [y, m, dd] = s.slice(0, 10).split('-'); return `${dd}.${m}.${y}` }
  return s
}
const shortDate = (d) => iso(d).slice(0, 5)
const MONTHS_GEN = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня',
  'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря']

/** Шаг шкалы: 1 · 1,25 · 2 · 2,5 · 5 · 10 в нужном разряде — так на графике
 *  выходит 0/10 000/…/40 000 слева и 0/125/…/500 справа, как в макете. */
function niceStep(raw) {
  const v = Math.max(Number(raw) || 0, 1e-9)
  const pow = Math.pow(10, Math.floor(Math.log10(v)))
  for (const m of [1, 1.25, 2, 2.5, 5, 10]) {
    const s = m * pow
    if (s >= v - 1e-9) return s
  }
  return 10 * pow
}

const tickText = (v) => (Number.isInteger(v) ? num(v) : String(v).replace('.', ','))

/** Столбики показов (левая шкала) и линия кликов (правая) на всю ширину карточки. */
function Chart({ rows }) {
  if (!rows.length) {
    return <div style={{ fontSize: 12, color: C.muted, padding: '24px 0' }}>Динамики по дням ещё нет.</div>
  }
  const W = 1472, H = 295, left = 54, right = 50, top = 16, bottom = 43
  const plotW = W - left - right, base = top + (H - top - bottom)
  const maxShowsRaw = Math.max(...rows.map(r => r.shows || 0), 1)
  const maxClicksRaw = Math.max(...rows.map(r => r.clicks || 0), 1)
  const stepShows = niceStep(maxShowsRaw / 4)
  const stepClicks = niceStep(maxClicksRaw / 4)
  const maxShows = stepShows * 4, maxClicks = stepClicks * 4
  const step = plotW / rows.length
  const x = (i) => left + step * (i + 0.5)
  const yS = (v) => base - (v / maxShows) * (H - top - bottom)
  const yC = (v) => base - (v / maxClicks) * (H - top - bottom)
  const pts = rows.map((r, i) => [x(i), yC(r.clicks || 0)])
  const line = pts.map((p, i) => `${i ? 'L' : 'M'}${p[0].toFixed(2)},${p[1].toFixed(2)}`).join(' ')
  const area = `${line} L${pts[pts.length - 1][0].toFixed(2)},${base} L${pts[0][0].toFixed(2)},${base} Z`
  const ticks = [0, 1, 2, 3, 4]

  return (
    <svg viewBox={`0 0 ${W} ${H}`} role="img" style={{ display: 'block', width: '100%', height: 'auto',
      marginTop: 10, overflow: 'visible' }}>
      {ticks.map((i) => {
        const y = yS(stepShows * i)
        return (
          <g key={`t${i}`}>
            <line x1={left} y1={y} x2={W - right} y2={y} stroke={C.grid} strokeWidth="1" />
            <text x={left - 12} y={y + 3.5} fill={C.faint} fontFamily={MONO} fontSize="10"
              textAnchor="end">{i === 0 ? '0' : tickText(stepShows * i)}</text>
            <text x={W - right + 12} y={y + 3.5} fill={C.moneyFg} fontFamily={MONO} fontSize="10"
              textAnchor="start">{tickText(stepClicks * i)}</text>
          </g>
        )
      })}
      {rows.map((r, i) => {
        const y = yS(r.shows || 0)
        const h = base - y
        if (h <= 0) return null
        return <rect key={`b${i}`} x={(x(i) - 10.5).toFixed(2)} y={y.toFixed(2)} width="21"
          height={h.toFixed(2)} rx="2" fill={C.bar} />
      })}
      <path d={area} fill={C.money} opacity="0.055" />
      <path d={line} fill="none" stroke={C.money} strokeWidth="2.2" strokeLinecap="round"
        strokeLinejoin="round" />
      {pts.map((p, i) => (
        <circle key={`d${i}`} cx={p[0].toFixed(2)} cy={p[1].toFixed(2)} r="2.4" fill={C.card}
          stroke={C.money} strokeWidth="1.6" />
      ))}
      {rows.map((r, i) => (
        <text key={`x${i}`} x={x(i)} y={H - 14} fill={C.muted} fontFamily={MONO} fontSize="9"
          textAnchor="middle">{shortDate(r.date)}</text>
      ))}
    </svg>
  )
}

function Metric({ label, children, primary }) {
  return (
    <div style={{ position: 'relative', minWidth: 0, minHeight: 132, padding: '17px 20px 15px',
      borderRight: `1px solid ${C.sumLine}`, background: primary ? C.sumInner : 'transparent' }}>
      <div style={{ fontFamily: MONO, fontSize: 9, fontWeight: 500, letterSpacing: '.11em',
        textTransform: 'uppercase', color: C.sumFaint, whiteSpace: 'nowrap' }}>{label}</div>
      {children}
    </div>
  )
}

const val = (big) => ({ marginTop: big ? 9 : 11, fontFamily: MONO, fontSize: big ? 33 : 25,
  lineHeight: 1.1, fontWeight: 700, letterSpacing: '-.035em', whiteSpace: 'nowrap', color: C.sumText })
const hint = { marginTop: 10, fontSize: 10.5, lineHeight: 1.35, color: C.sumMuted, whiteSpace: 'nowrap' }

export default function CampaignRender() {
  const [data, setData] = useState(null)
  const [bad, setBad] = useState(false)

  useEffect(() => {
    const d = typeof window !== 'undefined' ? window.__RK_SHOT__ : null
    if (!d) { setBad(true); return }
    setData(d)
    const t = requestAnimationFrame(() => {
      if (typeof window !== 'undefined') window.__RK_SHOT_READY__ = true
    })
    return () => cancelAnimationFrame(t)
  }, [])

  if (bad) {
    return (
      <div style={{ padding: 40, fontFamily: UI, color: C.muted }}>
        Эта страница существует только для выгрузки снимка. Откройте карточку сделки
        и нажмите «PNG» в блоке «Отчёт по РК».
      </div>
    )
  }
  if (!data) return <div style={{ padding: 40, color: C.muted, fontFamily: UI }}>Готовлю снимок…</div>

  const s = data.summary || {}
  const h = data.head || {}
  const stat = data.stat || {}
  const rows = (stat.buckets || stat.points || stat.rows || stat.days || []).map(p => ({
    date: p.date_from || p.date || p.d,
    shows: p.shows ?? p.fact ?? 0,
    clicks: p.clicks ?? 0,
  }))
  const status = String(h.status || s.status || '')
  const codeLine = [h.code, h.advertiser, h.brand].filter(Boolean)
  const subLine = [h.kind || h.agency, h.place, h.month].filter(Boolean)
  const from = h.from || s.date_start
  const to = h.to || s.date_end
  const periodText = from && to
    ? `${iso(from)} — ${iso(to)}`
    : ''
  const daysWord = from && to ? (() => {
    const a = new Date(String(from).slice(0, 10)).getDate()
    const b = new Date(String(to).slice(0, 10)).getDate()
    const mo = MONTHS_GEN[new Date(String(from).slice(0, 10)).getMonth()]
    return `${String(a).padStart(2, '0')}—${String(b).padStart(2, '0')} ${mo} ${String(from).slice(0, 4)}`
  })() : ''
  const over = Math.round(s.fact_shows || 0) - Math.round(s.plan_show || 0)
  const donePct = s.done_pct == null ? null : Number(s.done_pct)

  return (
    <>
      <Head><title>Отчёт по рекламной кампании</title></Head>
      <div id="shot" style={{ width: 1600, boxSizing: 'border-box', padding: '25px 40px 19px',
        background: C.reportBg, color: C.ink, fontFamily: UI, fontSize: 13 }}>

        {/* Шапка: логотип, тип отчёта, код · рекламодатель · бренд и вторая строка. */}
        <header style={{ height: 44, display: 'flex', alignItems: 'center', gap: 18 }}>
          <img src="/logo.png" alt="SIMB-AD"
            style={{ width: 190, height: 30, objectFit: 'contain', objectPosition: 'left center',
              display: 'block' }} />
          <span style={{ width: 1, height: 26, background: C.borderCard }} />
          <div style={{ fontSize: 13, lineHeight: 1.35, fontWeight: 800, letterSpacing: '.025em',
            textTransform: 'uppercase' }}>
            Отчёт по рекламной кампании
            <div style={{ marginTop: 3, fontSize: 11, fontWeight: 500, color: C.muted,
              textTransform: 'none', letterSpacing: 0 }}>Итоги размещения и динамика по дням</div>
          </div>
          <div style={{ marginLeft: 'auto', textAlign: 'right', minWidth: 0 }}>
            <div style={{ fontFamily: MONO, fontSize: 13, fontWeight: 700, color: C.sec,
              whiteSpace: 'nowrap' }}>
              {codeLine.map((t, i) => (
                <span key={i}>{i ? <span style={{ color: C.faint, fontWeight: 400 }}> · </span> : null}{t}</span>
              ))}
            </div>
            <div style={{ marginTop: 5, fontSize: 11, color: C.muted }}>{subLine.join(' · ')}</div>
          </div>
        </header>

        {/* KPI-панель: период, план, факт (ведущая), клики, охват, недокрут. */}
        <section style={{ marginTop: 16, display: 'grid',
          gridTemplateColumns: '1.15fr 1.12fr 1.5fr 1.05fr 1fr .9fr', overflow: 'hidden',
          border: `1px solid ${C.sumLine}`, borderRadius: 18, background: C.sumBg, color: C.sumText }}>

          <Metric label="Период">
            <div style={{ marginTop: 10, display: 'flex', alignItems: 'center', gap: 8 }}>
              <div style={{ fontFamily: MONO, fontSize: 14, lineHeight: 1.55, fontWeight: 600,
                letterSpacing: '-.025em' }}>
                {iso(from)}<br />{iso(to)}
              </div>
              {status ? (
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, height: 23,
                  padding: '0 8px', border: `1px solid ${C.sumLine}`, borderRadius: 7,
                  color: C.sumAccent, background: C.sumInner, fontFamily: MONO, fontSize: 9,
                  fontWeight: 700, letterSpacing: '.08em', textTransform: 'uppercase',
                  whiteSpace: 'nowrap' }}>
                  <span style={{ width: 5, height: 5, borderRadius: 1, background: C.sumAccent }} />
                  {status}
                </span>
              ) : null}
            </div>
          </Metric>

          <Metric label="План показов">
            <div style={val(false)}>{num(s.plan_show)}</div>
            {s.plan_budget != null ? (
              <div style={hint}>Бюджет · <span style={{ color: C.sumAccent, fontFamily: MONO,
                fontWeight: 600 }}>{rub(s.plan_budget)}</span></div>
            ) : null}
          </Metric>

          <Metric label="Факт показов" primary>
            <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
              <div style={val(true)}>{num(s.fact_shows)}</div>
              {donePct != null ? (
                <span style={{ flex: '0 0 auto', padding: '4px 7px', border: `1px solid ${C.sumLine}`,
                  borderRadius: 7, color: C.sumAccent, background: C.sumBg, fontFamily: MONO,
                  fontSize: 10, fontWeight: 700, letterSpacing: '-.02em' }}>{pct(donePct)}</span>
              ) : null}
            </div>
            <div style={{ height: 4, marginTop: 11, overflow: 'hidden', borderRadius: 2,
              background: C.sumLine }}>
              <span style={{ display: 'block', width: `${Math.min(100, Math.max(0, donePct || 0))}%`,
                height: '100%', borderRadius: 'inherit', background: C.sumAccent }} />
            </div>
            <div style={hint}>
              {over > 0 ? `+${num(over)} показов сверх плана`
                : over < 0 ? `минус ${num(Math.abs(over))} показов до плана` : 'ровно по плану'}
            </div>
          </Metric>

          <Metric label="Клики">
            <div style={val(false)}>{num(s.fact_clicks)}</div>
            <span style={{ display: 'inline-flex', marginTop: 9, padding: '3px 7px', borderRadius: 6,
              color: C.sumAccent, background: C.sumInner, fontFamily: MONO, fontSize: 10,
              fontWeight: 600 }}>CTR {pct(s.ctr, 2)}</span>
          </Metric>

          <Metric label="Охват">
            <div style={val(false)}>{num(h.reach)}</div>
            <div style={hint}>Расчётный, по системе</div>
          </Metric>

          <Metric label="Недокрут">
            <div style={val(false)}>{num(s.under || 0)}</div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginTop: 10,
              color: C.sumMuted, fontSize: 10.5 }}>
              <span style={{ color: C.sumAccent, fontFamily: MONO, fontWeight: 700 }}>✓</span>
              {Number(s.under || 0) > 0 ? 'План не выполнен' : 'План выполнен'}
            </div>
          </Metric>
        </section>

        {/* Динамика: заголовок, легенда справа, SVG на всю ширину карточки. */}
        <section style={{ marginTop: 16, border: `1px solid ${C.borderCard}`, borderRadius: 16,
          background: C.card, overflow: 'hidden', padding: '16px 22px 12px' }}>
          <div style={{ display: 'flex', alignItems: 'flex-start', gap: 20 }}>
            <div>
              <div style={{ fontSize: 15, lineHeight: 1.3, fontWeight: 800,
                letterSpacing: '-.015em' }}>Динамика показов и кликов</div>
              <div style={{ marginTop: 4, fontSize: 11, color: C.muted }}>
                Ежедневные значения{daysWord ? ` · ${daysWord}` : ''}
              </div>
            </div>
            <div style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 18,
              paddingTop: 3, fontSize: 10.5, color: C.muted, whiteSpace: 'nowrap' }}>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 7 }}>
                <span style={{ width: 10, height: 10, borderRadius: 2, background: C.bar }} />
                Показы · слева
              </span>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 7 }}>
                <span style={{ position: 'relative', width: 17, height: 2, borderRadius: 1,
                  background: C.money }}>
                  <span style={{ position: 'absolute', width: 5, height: 5, left: 6, top: -1.5,
                    borderRadius: '50%', background: C.money }} />
                </span>
                Клики · справа
              </span>
            </div>
          </div>
          <Chart rows={rows} />
        </section>

        {/* Итоги периода и подвал: дата, код с периодом, автор выгрузки. */}
        <section style={{ minHeight: 46, marginTop: 10, padding: '10px 16px', display: 'flex',
          alignItems: 'center', gap: 28, border: `1px solid ${C.borderCard}`, borderRadius: 12,
          background: C.subtle }}>
          <div style={{ fontSize: 12, fontWeight: 800 }}>
            Итого за период
            <small style={{ display: 'block', marginTop: 3, fontSize: 9.5, fontWeight: 500,
              color: C.muted }}>Сумма дневных значений</small>
          </div>
          <div style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 34 }}>
            {[['Показы', num(s.fact_shows), false], ['Клики', num(s.fact_clicks), false],
              ['CTR', pct(s.ctr, 2), true]].map(([name, value, accent]) => (
              <div key={name} style={{ display: 'flex', alignItems: 'baseline', gap: 9,
                whiteSpace: 'nowrap' }}>
                <span style={{ fontSize: 10, color: C.muted }}>{name}</span>
                <span style={{ fontFamily: MONO, fontSize: 14, fontWeight: 700,
                  color: accent ? C.moneyFg : C.ink }}>{value}</span>
              </div>
            ))}
          </div>
        </section>

        <footer style={{ marginTop: 14, display: 'flex', alignItems: 'center', gap: 16,
          color: C.faint, fontSize: 10 }}>
          <div>Сформировано в SIMB-AD · {iso(data.today)}</div>
          <div style={{ margin: 'auto', fontFamily: MONO, fontSize: 9, letterSpacing: '.04em' }}>
            {[h.code, periodText].filter(Boolean).join(' · ')}
          </div>
          <div style={{ marginLeft: 'auto' }}>{data.who ? `Выгрузил: ${data.who}` : ''}</div>
        </footer>
      </div>
    </>
  )
}

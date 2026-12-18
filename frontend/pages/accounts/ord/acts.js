/**
 * «ОРД → Подача актов и статистики» — дизайн-хендофф от 18.12.2026
 * (docs/design_handoff_ord_acts_navy.zip, ПЕРЕДАЧА.md).
 *
 * Экран встроен в структуру CRM: сверху общий Navbar, ниже — одна шапка раздела
 * (заголовок, подзаголовок, штатный MonthPicker со стрелками ±1 месяц и сеткой
 * месяцев + «Сбросить», мета месяца), а под ней — макет хендоффа в
 * iframe srcdoc. Свой `.hero` и самодельный сегмент месяца внутри макета скрыты
 * (in-crm-режим); переключение идёт через window.ORD_ACTS.setMonth.
 * srcdoc выбран потому, что CSP Caddy (frame-src только песочница) не пускает
 * обычный iframe на свой же URL, а ослаблять CSP ради макета не стали.
 *
 * Данные — чистый расчёт ОРД на боевой копии базы (октябрь–ноябрь 2026). HTML не везёт
 * DATA месяцев: список — /api/ord/reports/months, выбранный месяц — JSON
 * /ord-acts/months/<YYYY-MM>.json по требованию (loadMonth). Статусы, Id актов,
 * демо-ошибки и правки ЕРИД живут только в браузере
 * (см. ПЕРЕДАЧА.md, «Что потребуется в бою»).
 * Вход — кнопка «Подача актов ↗» в шапке вкладок /accounts/ord.
 */
import { useEffect, useRef, useState } from 'react'
import Head from 'next/head'
import Navbar from '@/components/Navbar'
import MonthPicker from '@/components/MonthPicker'
import OrdContractsModal from '@/components/ord/OrdContractsModal'
import { UI, btnSm, MONO, IconBtn } from '@/components/salesTableKit'
import { useThemeKey } from '@/lib/theme'
import { isAdmin } from '@/lib/auth'
import apiFetch, { auth } from '@/lib/http'

// Запасной список, пока /ord/reports/months не ответил; основной — из API.
const FALLBACK_MONTHS = ['2026-10', '2026-11']
const DARK_THEMES = new Set(['navy-dark', 'dark', 'graphite'])

// Токены макета, которые берём из текущей темы приложения для не-Navy тем
// (для Navy день/ночь макет использует свой точный блок из navy.css).
const HANDOFF_TOKENS = [
  '--accent', '--accent-border', '--accent-tint', '--attn', '--attn-border', '--attn-fg', '--attn-tint',
  '--bad', '--bad-border', '--bad-fg', '--bad-tint', '--bg-canvas', '--bg-card', '--bg-subtle', '--bg-tint',
  '--border-card', '--border-hover', '--border-inner', '--border-row', '--dur-base', '--dur-fast', '--ease-out',
  '--money', '--money-border', '--money-fg', '--money-tint', '--ok', '--ok-border', '--ok-fg', '--ok-tint',
  '--page-bg', '--scrim', '--shadow-card', '--shadow-modal', '--signal', '--signal-border', '--signal-text',
  '--signal-tint', '--text-cap', '--text-disabled', '--text-faint', '--text-muted', '--text-primary', '--text-secondary',
]
const CUSTOM_TOKENS = ['--hot', '--hot-hover', '--hot-fg', '--on-solid', '--sw-knob', '--prob-hover-bg', '--warn-row-bg']

export default function OrdActsPage() {
  const [doc, setDoc] = useState('')
  const [err, setErr] = useState('')
  const [months, setMonths] = useState(FALLBACK_MONTHS)
  const [month, setMonth] = useState(FALLBACK_MONTHS[FALLBACK_MONTHS.length - 1])
  const [monthLoading, setMonthLoading] = useState(false)
  const [monthErr, setMonthErr] = useState('')
  const [heroText, setHeroText] = useState('')
  const [contractsOpen, setContractsOpen] = useState(false)
  const [admin, setAdmin] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [screenRev, setScreenRev] = useState(0)
  const frameRef = useRef(null)
  const frameReadyRef = useRef(false)
  const monthCache = useRef(new Map())       // загруженные месяцы: YYYY-MM -> DATA месяца
  const monthReqRef = useRef(0)             // чтобы ответ старого месяца не перебил новый
  const monthRef = useRef(month)
  const themeKey = useThemeKey()
  const isDark = DARK_THEMES.has(themeKey)

  useEffect(() => {
    let alive = true
    fetch('/ord-acts/index.html', { cache: 'no-store' })
      .then((r) => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.text() })
      .then((t) => { if (alive) setDoc(t) })
      .catch((e) => { if (alive) setErr(String(e.message || e)) })
    return () => { alive = false }
  }, [])

  const api = () => frameRef.current?.contentWindow?.ORD_ACTS
  const syncHero = () => setHeroText(api()?.heroText?.() || '')

  useEffect(() => { setAdmin(isAdmin()) }, [])
  useEffect(() => { monthRef.current = month }, [month])

  // Один месяц = один JSON. HTML больше не везёт DATA всех месяцев: грузим выбранный
  // по требованию и держим в памяти, поэтому 2 месяца или 40 — старт одинаковый.
  const loadMonth = async (m) => {
    if (!m) return false
    const req = ++monthReqRef.current
    setMonthErr('')
    const cached = monthCache.current.get(m)
    if (cached) {
      const ok = api()?.loadMonth(m, cached)
      if (ok) syncHero()
      return !!ok
    }
    setMonthLoading(true)
    try {
      const r = await fetch(`/ord-acts/months/${encodeURIComponent(m)}.json`, { cache: 'no-store' })
      if (!r.ok) throw new Error(r.status === 404 ? 'данных за этот месяц нет' : `HTTP ${r.status}`)
      const d = await r.json()
      if (req !== monthReqRef.current) return false
      monthCache.current.set(m, d)
      const ok = api()?.loadMonth(m, d)
      if (!ok) throw new Error('экран ещё не готов')
      syncHero()
      return true
    } catch (e) {
      if (req === monthReqRef.current) setMonthErr(`Не удалось загрузить ${m}: ${String(e.message || e)}`)
      return false
    } finally {
      if (req === monthReqRef.current) setMonthLoading(false)
    }
  }

  // Список месяцев — из того же API, что и старый ОРД. При 40 месяцах MonthPicker
  // сам листает годы; данные каждого месяца догружаются только при выборе.
  useEffect(() => {
    let alive = true
    apiFetch.get('/ord/reports/months', auth()).then((r) => {
      if (!alive) return
      const list = (r.data || []).map(x => x.month).filter(Boolean).sort()
      if (!list.length) return
      setMonths(list)
      const latest = list[list.length - 1]
      if (!list.includes(monthRef.current)) {
        monthRef.current = latest
        setMonth(latest)
        if (frameReadyRef.current) loadMonth(latest)
      }
    }).catch(() => { /* остаёмся на запасном списке — сам месяц всё равно грузится по требованию */ })
    return () => { alive = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // Тема приложения → макет. Navy день/ночь остаются на точных токенах хендоффа;
  // остальные темы получают реальные computed-токены приложения (а primary-кнопки —
  // accent/on-accent, как в ките), чтобы экран не оставался Navy-островом.
  const applyFrameTheme = () => {
    const docEl = frameRef.current?.contentDocument?.documentElement
    if (!docEl) return
    const navy = themeKey === 'navy' || themeKey === 'navy-dark'
    docEl.setAttribute('data-theme', isDark ? 'navy-dark' : 'navy')
    if (navy) {
      for (const t of [...HANDOFF_TOKENS, ...CUSTOM_TOKENS]) docEl.style.removeProperty(t)
      return
    }
    const cs = getComputedStyle(document.documentElement)
    for (const t of HANDOFF_TOKENS) {
      const v = cs.getPropertyValue(t).trim()
      if (v) docEl.style.setProperty(t, v)
      else docEl.style.removeProperty(t)
    }
    const accent = cs.getPropertyValue('--accent').trim()
    const accentHover = cs.getPropertyValue('--accent-hover').trim()
    const onAccent = cs.getPropertyValue('--on-accent').trim()
    if (accent) docEl.style.setProperty('--hot', accent)
    if (accentHover) docEl.style.setProperty('--hot-hover', accentHover)
    if (onAccent) docEl.style.setProperty('--hot-fg', onAccent)
    docEl.style.setProperty('--on-solid', isDark ? '#101820' : '#fff')
    docEl.style.setProperty('--sw-knob', isDark ? '#101820' : '#fff')
    docEl.style.setProperty('--prob-hover-bg', 'var(--bad-border)')
    docEl.style.setProperty('--warn-row-bg', 'var(--attn-tint)')
  }

  useEffect(() => {
    applyFrameTheme()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [themeKey, doc])

  // Ctrl+K работает и когда фокус вне iframe (шапка/фон страницы): делегируем в макет.
  useEffect(() => {
    const onKey = (e) => {
      if ((e.ctrlKey || e.metaKey) && String(e.key).toLowerCase() === 'k') {
        e.preventDefault()
        api()?.focusSearch?.()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const changeMonth = async (m) => {
    if (!m || m === monthRef.current) return
    if (!months.includes(m)) {
      setMonthErr(`За ${m} данных нет — доступны отмеченные месяцы.`)
      return
    }
    const ok = await loadMonth(m)
    if (ok) { monthRef.current = m; setMonth(m) }
  }

  const onFrameLoad = () => {
    frameReadyRef.current = true
    applyFrameTheme()
    loadMonth(monthRef.current)
  }

  const resetDemo = () => {
    api()?.resetDemo()
    syncHero()
  }


  // Админское «Обновить»: перечитать экран с сервера (как F5, но без ухода со страницы
  // и с сохранением выбранного месяца). iframe перемонтируется — состояние демо сбрасывается.
  const refreshScreen = async () => {
    if (refreshing) return
    setRefreshing(true); setErr('')
    try {
      const r = await fetch('/ord-acts/index.html', { cache: 'no-store' })
      if (!r.ok) throw new Error(`HTTP ${r.status}`)
      const t = await r.text()
      setContractsOpen(false)
      setHeroText('')
      setMonthErr('')
      monthReqRef.current += 1
      monthCache.current.clear()
      frameReadyRef.current = false
      setDoc(t)
      setScreenRev(v => v + 1)
    } catch (e) {
      setErr(`Не удалось обновить экран: ${String(e.message || e)}`)
    } finally {
      setRefreshing(false)
    }
  }

  return (
    <>
      <Head><title>Подача актов и статистики · ОРД | SIMB-AD ERP</title></Head>
      {/* Снег _app рисует canvas поверх всего — под экраном макета он не нужен. */}
      <style jsx global>{`[data-snow]{display:none!important}`}</style>
      <div style={{ display: 'flex', flexDirection: 'column', height: '100vh', overflow: 'hidden', background: 'var(--page-bg)' }}>
        <div style={{ flex: '0 0 auto' }}><Navbar /></div>

        <div style={{ flex: '0 0 auto', width: '100%', maxWidth: 2560, margin: '0 auto', boxSizing: 'border-box',
          padding: '20px 28px 16px', fontFamily: UI }}>
          <div style={{ display: 'flex', alignItems: 'flex-end', gap: 20 }}>
            <div style={{ minWidth: 0 }}>
              <h1 style={{ margin: 0, fontSize: 26, fontWeight: 800, letterSpacing: '-.015em',
                color: 'var(--text-primary)', lineHeight: 1.2 }}>
                Подача актов и статистики в ОРД
              </h1>
              <div style={{ marginTop: 5, fontSize: 12.5, color: 'var(--text-muted)', maxWidth: 900 }}>
                Один УПД — один акт услуг (<span style={{ fontFamily: MONO, fontSize: 11.5 }}>type: Invoice</span>);
                статистика — только по РК не из списка «только акт». МедиаСкаут{' '}
                <span style={{ fontFamily: MONO, fontSize: 11.5 }}>v3.1</span>.
              </div>
            </div>
            <div style={{ marginLeft: 'auto', display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: 6 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                {admin && (
                  <IconBtn title={refreshing ? 'Обновляю…' : 'Обновить'} onClick={refreshScreen}>
                    <span style={{ display: 'inline-flex', animation: refreshing ? 'm-spin .8s linear infinite' : 'none' }}>
                      <svg width="15" height="15" viewBox="0 0 24 24" style={{ fill: 'none', stroke: 'currentColor', strokeWidth: 1.8, strokeLinecap: 'round', strokeLinejoin: 'round' }}>
                        <path d="M20 12a8 8 0 1 1-2.34-5.66" /><path d="M20 4v4h-4" />
                      </svg>
                    </span>
                  </IconBtn>
                )}
                <button type="button" onClick={() => setContractsOpen(true)} title="Доходные, изначальные и разбор договоров ОРД"
                  style={{ ...btnSm(false), height: 34, padding: '0 12px', borderRadius: 9, fontWeight: 700,
                    borderColor: 'var(--accent-border)', color: 'var(--text-primary)' }}>
                  Договоры ОРД
                </button>
                <MonthPicker value={month} onChange={changeMonth} marked={months} min={months[0]} max={months[months.length - 1]} />
                <span style={{ width: 1, height: 24, background: 'var(--border-card)' }} />
                <button type="button" onClick={resetDemo} title="Вернуть отчёт в исходное состояние"
                  style={{ ...btnSm(false), height: 34, padding: '0 12px', borderRadius: 9 }}>
                  Сбросить
                </button>
              </div>
              <div style={{ minHeight: 13, fontFamily: MONO, fontSize: 11, color: 'var(--text-faint)',
                textTransform: 'uppercase', letterSpacing: '.07em' }}>
                {err ? <span style={{ color: 'var(--danger)' }}>{err}</span> : monthErr ? <span style={{ color: 'var(--danger)' }}>{monthErr}</span> : monthLoading ? 'Загружаю месяц…' : (heroText || '\u00A0')}
              </div>
            </div>
          </div>
        </div>

        <div style={{ flex: '1 1 auto', minHeight: 0 }}>
          {doc ? (
            <iframe
              key={screenRev}
              ref={frameRef}
              title="Подача актов и статистики в ОРД"
              sandbox="allow-scripts allow-same-origin allow-top-navigation-by-user-activation"
              srcDoc={doc}
              onLoad={onFrameLoad}
              style={{ width: '100%', height: '100%', border: 0, display: 'block', background: 'transparent' }}
            />
          ) : (
            <div style={{ padding: '18px 28px', color: 'var(--text-muted)', font: '13px Manrope, system-ui, sans-serif' }}>
              {err ? `Не удалось загрузить экран: ${err}` : 'Загрузка экрана…'}
            </div>
          )}
        </div>
      </div>
      {contractsOpen && <OrdContractsModal onClose={() => setContractsOpen(false)} />}
    </>
  )
}

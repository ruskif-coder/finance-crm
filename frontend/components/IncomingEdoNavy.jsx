import { useEffect, useMemo, useState } from 'react'
import { card, btn, btnSm, inp, CAP, MONO, UI } from '@/components/salesTableKit'
import { detailText } from '@/lib/loadError'
import { makeApi } from '@/lib/http'
import { fmtFull } from '@/lib/salesFormat'
import { fmtDateTime } from '@/lib/dates'

const STATUS = {
  review: { label: 'На утверждении', cls: 'warn' },
  wait_invoice: { label: 'Ждём счёт', cls: 'attn' },
  group: { label: 'Требует связки', cls: 'merge' },
  approved: { label: 'Утверждён', cls: 'money' },
  error: { label: 'Ошибка', cls: 'bad' },
}
const MONTHS = ['2026-01', '2026-02', '2026-03', '2026-04', '2026-05', '2026-06', '2026-07', '2026-08', '2026-09', '2026-10', '2026-11', '2026-12']
const MONTH_LABEL = { '01': 'январь', '02': 'февраль', '03': 'март', '04': 'апрель', '05': 'май', '06': 'июнь', '07': 'июль', '08': 'август', '09': 'сентябрь', '10': 'октябрь', '11': 'ноябрь', '12': 'декабрь' }
const monthLabel = (m) => m ? `${MONTH_LABEL[m.slice(5, 7)]} ${m.slice(0, 4)}` : 'не определён'
const money = (v) => v == null ? '—' : fmtFull(Number(v))

function mapStatus(s) {
  return { 'на утверждении': 'review', 'ждём счёт': 'wait_invoice', 'требует связки': 'group', 'утверждён': 'approved', 'отклонён': 'error', 'ошибка': 'error', 'получен': 'review', 'разбирается': 'review' }[s] || 'review'
}

function mapPackage(p) {
  const docs = p.documents || []
  const inv = docs.find(d => d.kind === 'счёт')
  return {
    id: `#${p.id}`, rawId: p.id,
    supplier: p.supplier?.name || 'Поставщик не определён',
    inn: p.supplier?.inn || '', kpp: p.supplier?.kpp || '',
    invoice: inv?.number || null, invoiceDate: inv?.date || null,
    month: p.service_month || null, total: Number(p.total || 0), vat: Number(p.vat || 0),
    status: mapStatus(p.status),
    docs: docs.map(d => ({ kind: d.kind === 'счёт' ? 'СЧ' : d.kind === 'УПД' ? 'УПД' : 'ДОК', title: `${d.kind} № ${d.number || '—'} от ${d.date || '—'}`, source: `${p.source === 'diadoc' ? 'Диадок' : 'Загрузка'} · ${(d.file_name || '').split('.').pop()?.toUpperCase() || '—'}` })),
    items: docs.flatMap(d => (d.items || []).map(x => ({ no: x.no, name: x.description, qty: x.qty, unit: x.unit, price: x.price, sum: x.sum, vat: x.vat, total: x.total }))),
    note: p.comment || (p.status === 'ждём счёт' ? 'Есть УПД, счёта нет — операция не создаётся' : p.status === 'утверждён' ? 'Утверждён владельцем · в плане оплат' : 'Пакет получен из Диадока'),
    comparison: p.group_evidence?.comparison || null,
  }
}

function Chip({ status }) {
  const s = STATUS[status] || STATUS.review
  return <span style={{ display: 'inline-flex', alignItems: 'center', height: 24, padding: '0 8px', borderRadius: 7, background: `var(--${s.cls}-tint)`, color: `var(--${s.cls}-fg)`, fontFamily: MONO, fontSize: 9.5, fontWeight: 700, whiteSpace: 'nowrap' }}>{s.label}</span>
}

function Panel({ children, style }) {
  return <div style={{ ...card, borderRadius: 16, padding: 12, ...style }}>{children}</div>
}

function QueueItem({ p, active, onClick }) {
  return (
    <button type="button" onClick={onClick} style={{ width: '100%', textAlign: 'left', border: active ? '1px solid var(--text-primary)' : '1px solid transparent', boxShadow: active ? '0 0 0 1px var(--text-primary)' : 'none', background: 'transparent', borderRadius: 11, padding: '9px 12px', cursor: 'pointer', fontFamily: UI }}>
      <span style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        <span style={{ fontFamily: MONO, fontSize: 11, fontWeight: 700 }}>{p.id}</span>
        <span style={{ marginLeft: 'auto' }}><Chip status={p.status} /></span>
      </span>
      <span style={{ display: 'flex', alignItems: 'baseline', gap: 8, marginTop: 4 }}>
        <span style={{ fontSize: 12.5, fontWeight: 800 }}>{p.supplier}</span>
        <span style={{ marginLeft: 'auto', fontFamily: MONO, fontSize: 14, fontWeight: 800, whiteSpace: 'nowrap' }}>{money(p.total)}</span>
      </span>
      <span style={{ display: 'block', marginTop: 3, color: 'var(--text-muted)', fontSize: 11, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{p.note}</span>
    </button>
  )
}

export default function IncomingEdoNavy({ onCount }) {
  const [data, setData] = useState([])
  const [q, setQ] = useState('')
  const [tab, setTab] = useState('all')
  const [selectedId, setSelectedId] = useState(null)
  const [month, setMonth] = useState('')
  const [reason, setReason] = useState('')
  const [loading, setLoading] = useState(true)
  const [apiError, setApiError] = useState('')
  const [busy, setBusy] = useState(false)
  const [toast, setToast] = useState('')
  const [syncInfo, setSyncInfo] = useState(null)

  const selected = data.find(x => x.id === selectedId) || null
  const token = () => localStorage.getItem('token')

  async function hydrate(p) {
    if (!p.rawId) return
    try {
      const res = await makeApi(token()).get(`/incoming/${p.rawId}`)
      const full = mapPackage(res.data)
      setData(ds => ds.map(x => x.id === p.id ? full : x))
    } catch (e) {
      flash('Не удалось открыть пакет: ' + detailText(e, 'сервер не ответил'))
    }
  }

  async function load(selectFirst = false) {
    setLoading(true)
    try {
      const res = await makeApi(token()).get('/incoming?limit=200')
      const rows = (res.data?.items || []).map(mapPackage)
      setData(rows)
      setApiError('')
      if (selectFirst && rows[0]) {
        setSelectedId(rows[0].id)
        void hydrate(rows[0])
      }
      onCount?.(rows.filter(x => x.status === 'review').length)
    } catch (e) {
      setApiError('Не удалось загрузить входящие: ' + detailText(e, 'сервер не ответил'))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { load(true) }, []) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    setMonth(selected?.month || '')
    setReason('')
  }, [selectedId, selected])

  useEffect(() => {
    makeApi(token()).get('/incoming/sync-state').then(r => setSyncInfo(r.data)).catch(() => {})
  }, []) // eslint-disable-line react-hooks/exhaustive-deps

  const filtered = useMemo(() => {
    const s = q.trim().toLowerCase()
    return data.filter(x => (tab === 'all' || x.status === tab) && (!s || [x.id, x.supplier, x.inn, x.invoice].filter(Boolean).join(' ').toLowerCase().includes(s)))
  }, [data, q, tab])

  function flash(text) {
    setToast(text)
    window.setTimeout(() => setToast(''), 2800)
  }

  async function open(p) {
    setSelectedId(p.id)
    await hydrate(p)
  }

  async function approve() {
    if (!selected || !month) return flash('Сначала выберите месяц услуги')
    setBusy(true)
    try {
      await makeApi(token()).post(`/incoming/${selected.rawId}/approve`, { service_month: month, pay_plan: true })
      await load()
      flash('Утверждено: операция создана и поставлена в план оплат')
    } catch (e) {
      flash('Не удалось утвердить: ' + detailText(e, 'сервер не ответил'))
    } finally { setBusy(false) }
  }

  async function reject() {
    if (!reason.trim()) return flash('Причина отказа обязательна')
    setBusy(true)
    try {
      await makeApi(token()).post(`/incoming/${selected.rawId}/reject`, { reason: reason.trim() })
      await load()
      flash('Пакет отклонён')
    } catch (e) {
      flash('Не удалось отклонить: ' + detailText(e, 'сервер не ответил'))
    } finally { setBusy(false) }
  }

  async function sync() {
    setBusy(true)
    setSyncInfo(prev => ({ ...(prev || {}), running: true }))
    try {
      const res = await makeApi(token()).post('/incoming/sync')
      const info = { ...(res.data || {}), at: new Date().toISOString(), running: false }
      setSyncInfo(info)
      await load(true)
      flash(`Диадок: импортировано ${info.imported || 0}, пропущено ${info.skipped || 0}`)
    } catch (e) {
      setSyncInfo(prev => ({ ...(prev || {}), running: false, last_error: detailText(e, 'Сервер не ответил') }))
      flash('Синхронизация не прошла: ' + detailText(e, 'сервер не ответил'))
    } finally { setBusy(false) }
  }

  const groups = [
    { key: 'review', title: 'На утверждение', items: filtered.filter(x => x.status === 'review') },
    { key: 'attention', title: 'Требует внимания', items: filtered.filter(x => ['wait_invoice', 'group', 'error'].includes(x.status)) },
    { key: 'approved', title: 'Утверждённые', items: filtered.filter(x => x.status === 'approved') },
  ]
  const counts = { all: data.length, review: data.filter(x => x.status === 'review').length, wait_invoice: data.filter(x => x.status === 'wait_invoice').length, group: data.filter(x => x.status === 'group').length, error: data.filter(x => x.status === 'error').length, approved: data.filter(x => x.status === 'approved').length }

  return (
    <div>
      <div style={{ display: 'flex', alignItems: 'flex-start', gap: 20, flexWrap: 'wrap', marginBottom: 16 }}>
        <div>
          <div style={{ fontSize: 24, fontWeight: 800, letterSpacing: '-.02em' }}>Входящие ЭДО</div>
          <div style={{ marginTop: 5, fontFamily: MONO, fontSize: 10, letterSpacing: '.04em', textTransform: 'uppercase', color: 'var(--text-muted)' }}>счёт и УПД одним пакетом · месяц услуги · утверждение владельцем</div>
        </div>
        <div style={{ marginLeft: 'auto', display: 'flex', flexDirection: 'column', gap: 8, alignItems: 'flex-end', maxWidth: '100%' }}>
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', justifyContent: 'flex-end' }}>
            {[['all', 'Все'], ['review', 'На утверждении'], ['wait_invoice', 'Ждём счёт'], ['group', 'Требует связки'], ['error', 'Ошибки'], ['approved', 'В плане оплат']].map(([k, label]) => (
              <button key={k} onClick={() => setTab(k)} style={{ ...btnSm(tab === k), height: 32, borderRadius: 10, padding: '0 10px' }}>{label} <span style={{ opacity: .55, fontFamily: MONO }}>{counts[k]}</span></button>
            ))}
          </div>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            <input value={q} onChange={e => setQ(e.target.value)} placeholder="Поиск по поставщику, ИНН, счёту, пакету…" style={{ ...inp, width: 420, maxWidth: '100%' }} />
            <span style={{ fontFamily: MONO, fontSize: 10, color: 'var(--text-faint)', whiteSpace: 'nowrap' }}>показано {filtered.length} из {data.length}</span>
            <button onClick={sync} disabled={busy} style={{ ...btn(true), height: 36, padding: '0 14px', whiteSpace: 'nowrap' }}>{busy ? 'Синхронизация…' : 'Проверить Диадок'}</button>
          </div>
        </div>
      </div>

      {apiError && <div style={{ padding: '9px 12px', marginBottom: 12, borderRadius: 10, background: 'var(--danger-tint)', color: 'var(--danger-fg)', fontSize: 12 }}>{apiError}</div>}
      {syncInfo && <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', padding: '8px 11px', marginBottom: 12, borderRadius: 9, background: syncInfo.last_error ? 'var(--danger-tint)' : 'var(--attn-tint)', color: syncInfo.last_error ? 'var(--danger-fg)' : 'var(--attn-fg)', fontSize: 11.5 }}>
        {syncInfo.running
          ? <><b>Синхронизация идёт…</b><span>Читаем события Диадока, это может занять несколько минут.</span></>
          : syncInfo.last_error
            ? <><b>Последняя синхронизация с ошибкой:</b><span>{syncInfo.last_error}</span></>
            : <>
              <b>Последняя синхронизация:</b>
              <span>{fmtDateTime(syncInfo.at || syncInfo.last_run_at)}</span>
              <span>· импортировано {syncInfo.imported ?? 0}, пропущено {syncInfo.skipped ?? 0}</span>
              <span>· страниц {syncInfo.pages ?? 0}</span>
              {syncInfo.has_more && <b>· прочитан лимит, нажмите «Проверить Диадок» ещё раз</b>}
            </>}
      </div>}
      {loading && <div style={{ padding: 24, color: 'var(--text-muted)', fontSize: 13 }}>Загружаем входящие из Диадока…</div>}

      <div style={{ display: 'grid', gridTemplateColumns: '520px minmax(0,1fr) 460px', gap: 20, alignItems: 'start' }}>
        <Panel style={{ position: 'sticky', top: 10, maxHeight: 'calc(100vh - 140px)', overflow: 'auto' }}>
          {!data.length && !loading ? <div style={{ padding: 26, border: '1px dashed var(--border-card)', borderRadius: 12, textAlign: 'center', color: 'var(--text-muted)', fontSize: 12 }}><b style={{ display: 'block', color: 'var(--text-primary)', marginBottom: 4 }}>Пока нет входящих</b>Нажмите «Проверить Диадок».</div> : groups.map(g => g.items.length ? (
            <div key={g.key} style={{ marginBottom: 16, padding: g.key === 'attention' ? 10 : 0, border: g.key === 'attention' ? '1px solid var(--danger-border)' : 'none', borderRadius: 12, background: g.key === 'attention' ? 'var(--danger-tint)' : 'transparent' }}>
              <div style={{ display: 'flex', alignItems: 'baseline', gap: 8, padding: '2px 4px 8px', fontSize: 14, fontWeight: 800 }}>{g.title}<span style={{ fontFamily: MONO, fontSize: 10, color: 'var(--text-faint)' }}>{g.items.length}</span></div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>{g.items.map(p => <QueueItem key={p.id} p={p} active={p.id === selectedId} onClick={() => open(p)} />)}</div>
            </div>
          ) : null)}
          {!!data.length && !filtered.length && <div style={{ padding: 20, textAlign: 'center', color: 'var(--text-muted)', fontSize: 12 }}>Ничего не найдено</div>}
        </Panel>

        <main style={{ minWidth: 0 }}>
          {!selected ? <Panel style={{ padding: 30, color: 'var(--text-muted)', fontSize: 13 }}>Выберите пакет в очереди.</Panel> : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <Panel style={{ padding: '14px 16px' }}>
                <div style={{ display: 'flex', alignItems: 'flex-start', gap: 10 }}>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ fontFamily: MONO, fontSize: 10, color: 'var(--text-muted)', letterSpacing: '.04em' }}>ПАКЕТ · {selected.id}</div>
                    <div style={{ fontSize: 20, fontWeight: 800, letterSpacing: '-.02em', marginTop: 2 }}>{selected.supplier}</div>
                    <div style={{ fontFamily: MONO, fontSize: 11, color: 'var(--text-muted)', marginTop: 4 }}>ИНН {selected.inn || '—'} · КПП {selected.kpp || '—'} · {selected.docs.map(d => d.kind).join(' + ')}</div>
                  </div>
                  <Chip status={selected.status} />
                </div>
                <div style={{ marginTop: 10, padding: '8px 10px', borderRadius: 9, background: 'var(--bg-subtle)', fontSize: 11.5, color: 'var(--text-muted)' }}>{selected.note}</div>
              </Panel>

              <Panel>
                <div style={{ display: 'flex', alignItems: 'baseline', gap: 8, marginBottom: 10 }}><span style={{ width: 20, height: 20, borderRadius: 6, background: 'var(--accent-tint)', display: 'grid', placeItems: 'center', fontFamily: MONO, fontSize: 10, fontWeight: 700 }}>1</span><b style={{ fontSize: 14 }}>Документы пакета</b><span style={{ fontSize: 11, color: 'var(--text-faint)' }}>{selected.docs.length} файла из Диадока</span></div>
                <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0,1.25fr) minmax(260px,.8fr)', gap: 10 }}>
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                    {selected.docs.map(d => <div key={d.title} style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '7px 8px', border: '1px solid var(--border-card)', borderRadius: 9 }}><span style={{ width: 30, height: 22, borderRadius: 5, display: 'grid', placeItems: 'center', background: d.kind === 'УПД' ? 'var(--income-tint)' : 'var(--bg-subtle)', color: d.kind === 'УПД' ? 'var(--income-fg)' : 'var(--text-secondary)', fontFamily: MONO, fontSize: 9, fontWeight: 700 }}>{d.kind}</span><span style={{ flex: 1, minWidth: 0 }}><span style={{ display: 'block', fontSize: 12, fontWeight: 700 }}>{d.title}</span><span style={{ display: 'block', fontSize: 10, color: 'var(--text-muted)' }}>{d.source}</span></span></div>)}
                  </div>
                  <div style={{ border: '1px solid var(--border-card)', borderRadius: 9, padding: '9px 10px', background: 'var(--bg-subtle)' }}>
                    <div style={{ ...CAP, marginBottom: 5 }}>Месяц услуги</div>
                    <select value={month} onChange={e => setMonth(e.target.value)} style={{ ...inp, width: '100%' }}>
                      <option value="">— не определён —</option>
                      {MONTHS.map(m => <option key={m} value={m}>{monthLabel(m)}</option>)}
                    </select>
                    <div style={{ fontSize: 10.5, color: month ? 'var(--text-muted)' : 'var(--danger-fg)', marginTop: 5 }}>{month ? 'можно изменить вручную' : 'без месяца утверждение запрещено'}</div>
                  </div>
                </div>
              </Panel>

              {selected.comparison?.length ? (
                <Panel>
                  <div style={{ display: 'flex', alignItems: 'baseline', gap: 8, marginBottom: 9 }}><span style={{ width: 20, height: 20, borderRadius: 6, background: 'var(--violet-tint)', color: 'var(--violet-fg)', display: 'grid', placeItems: 'center', fontFamily: MONO, fontSize: 10, fontWeight: 700 }}>2</span><b style={{ fontSize: 14 }}>Похоже на один пакет</b><span style={{ fontSize: 11, color: 'var(--text-faint)' }}>предложение, не автоматическая склейка</span></div>
                  <div style={{ padding: '8px 10px', borderRadius: 8, background: 'var(--violet-tint)', color: 'var(--violet-fg)', fontSize: 11.5 }}>Совпало {selected.comparison.filter(c => c.ok).length} из {selected.comparison.length}. Ничего не склеиваем без подтверждения.</div>
                  <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 11.5, marginTop: 8 }}>
                    <thead><tr>{['Поле', 'Счёт', 'УПД', 'Совпало'].map(h => <th key={h} style={{ textAlign: 'left', padding: '6px 8px', fontSize: 9, color: 'var(--text-faint)', fontFamily: MONO }}>{h}</th>)}</tr></thead>
                    <tbody>{selected.comparison.map(c => <tr key={c.label} style={{ borderTop: '1px solid var(--border-card)' }}><td style={{ padding: '7px 8px', color: 'var(--text-muted)' }}>{c.label}</td><td style={{ padding: '7px 8px', fontFamily: MONO }}>{c.a}</td><td style={{ padding: '7px 8px', fontFamily: MONO }}>{c.b}</td><td style={{ padding: '7px 8px', textAlign: 'center', color: c.ok ? 'var(--income-fg)' : 'var(--danger-fg)', fontWeight: 700 }}>{c.ok ? '✓' : '≠'}</td></tr>)}</tbody>
                  </table>
                  <div style={{ display: 'flex', gap: 8, marginTop: 10 }}><button style={{ ...btn(true), height: 34 }} onClick={() => flash('Склейка подтверждена — пакет уйдёт на утверждение')}>Объединить</button><button style={{ ...btn(false), height: 34 }} onClick={() => flash('Оставлено отдельными пакетами')}>Оставить отдельно</button></div>
                </Panel>
              ) : null}

              <Panel>
                <div style={{ display: 'flex', alignItems: 'baseline', gap: 8, marginBottom: 9 }}><span style={{ width: 20, height: 20, borderRadius: 6, background: 'var(--bg-subtle)', display: 'grid', placeItems: 'center', fontFamily: MONO, fontSize: 10, fontWeight: 700 }}>3</span><b style={{ fontSize: 14 }}>Позиции счёта</b><span style={{ fontSize: 11, color: 'var(--text-faint)' }}>{selected.items.length}</span></div>
                {selected.items.length ? <div style={{ maxHeight: 300, overflow: 'auto', border: '1px solid var(--border-card)', borderRadius: 9 }}><table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 11.5 }}><thead><tr style={{ background: 'var(--bg-subtle)' }}>{['№', 'Товар / услуга', 'Кол-во', 'Цена', 'Сумма'].map(h => <th key={h} style={{ textAlign: 'left', padding: '7px 8px', fontSize: 9, color: 'var(--text-faint)', fontFamily: MONO }}>{h}</th>)}</tr></thead><tbody>{selected.items.map(it => <tr key={it.no} style={{ borderTop: '1px solid var(--border-card)' }}><td style={{ padding: '7px 8px', fontFamily: MONO }}>{it.no}</td><td style={{ padding: '7px 8px', minWidth: 240 }}>{it.name}</td><td style={{ padding: '7px 8px', whiteSpace: 'nowrap' }}>{it.qty} {it.unit || ''}</td><td style={{ padding: '7px 8px', fontFamily: MONO, textAlign: 'right' }}>{money(it.price)}</td><td style={{ padding: '7px 8px', fontFamily: MONO, textAlign: 'right' }}>{money(it.total)}</td></tr>)}</tbody></table></div> : <div style={{ padding: 10, borderRadius: 8, background: 'var(--danger-tint)', color: 'var(--danger-fg)', fontSize: 11.5 }}>Позиции не разобраны — нужен ручной разбор PDF.</div>}
              </Panel>
            </div>
          )}
        </main>

        <aside style={{ display: 'flex', flexDirection: 'column', gap: 12, minWidth: 0 }}>
          <Panel>
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
              <div><div style={{ ...CAP, marginBottom: 3 }}>Счёт</div><div style={{ fontFamily: MONO, fontWeight: 700 }}>{selected?.invoice || '—'}</div><div style={{ fontFamily: MONO, fontSize: 10.5, color: 'var(--text-muted)' }}>{selected?.invoiceDate || ''}</div></div>
              <div><div style={{ ...CAP, marginBottom: 3 }}>Сумма с НДС</div><div style={{ fontFamily: MONO, fontWeight: 700 }}>{money(selected?.total)}</div><div style={{ fontSize: 10.5, color: 'var(--text-muted)' }}>НДС {money(selected?.vat)}</div></div>
            </div>
          </Panel>
          <Panel>
            <div style={{ ...CAP, marginBottom: 7 }}>Решение</div>
            {!selected ? <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>Выберите пакет.</div>
              : selected.status === 'approved' ? <div style={{ padding: 10, borderRadius: 9, background: 'var(--income-tint)', color: 'var(--income-fg)', fontSize: 12 }}>Утверждён владельцем. Операция создана, пакет привязан, стоит в плане оплат.</div>
                : selected.status === 'wait_invoice' ? <div style={{ padding: 10, borderRadius: 9, background: 'var(--attn-tint)', color: 'var(--attn-fg)', fontSize: 12 }}>Ждём счёт. Операция появится после счёта и утверждения.</div>
                  : selected.status === 'group' ? <div style={{ padding: 10, borderRadius: 9, background: 'var(--violet-tint)', color: 'var(--violet-fg)', fontSize: 12 }}>Сначала подтвердите склейку в блоке «Похоже на один пакет».</div>
                    : selected.status === 'error' ? <div style={{ padding: 10, borderRadius: 9, background: 'var(--danger-tint)', color: 'var(--danger-fg)', fontSize: 12 }}>Нужен ручной разбор документа.</div>
                      : <>
                        <textarea value={reason} onChange={e => setReason(e.target.value)} placeholder="Причина отказа (обязательна для отклонения)" style={{ ...inp, width: '100%', minHeight: 54, resize: 'vertical' }} />
                        <button disabled={busy || !month} onClick={approve} style={{ ...btn(true), width: '100%', marginTop: 8, opacity: (busy || !month) ? .45 : 1 }}>Утвердить (владелец) и в план оплат</button>
                        <button disabled={busy} onClick={reject} style={{ ...btn(false), width: '100%', marginTop: 6 }}>Отклонить</button>
                      </>}
          </Panel>
          <Panel>
            <div style={{ ...CAP, marginBottom: 7 }}>История пакета</div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8, fontSize: 11.5, color: 'var(--text-muted)' }}>
              <div><span style={{ fontFamily: MONO, color: 'var(--text-faint)', marginRight: 7 }}>—</span>Получен из Диадока</div>
              {selected?.invoice ? <div><span style={{ fontFamily: MONO, color: 'var(--text-faint)', marginRight: 7 }}>—</span>Счёт добавлен в пакет</div> : null}
              {selected?.docs.some(d => d.kind === 'УПД') ? <div><span style={{ fontFamily: MONO, color: 'var(--text-faint)', marginRight: 7 }}>—</span>УПД добавлен в пакет</div> : null}
              {selected?.status === 'approved' ? <div style={{ color: 'var(--income-fg)' }}><span style={{ fontFamily: MONO, marginRight: 7 }}>—</span>Утверждён владельцем</div> : null}
            </div>
          </Panel>
        </aside>
      </div>
      {toast && <div style={{ position: 'fixed', bottom: 24, left: '50%', transform: 'translateX(-50%)', zIndex: 100, background: 'var(--text-primary)', color: 'var(--bg-card)', borderRadius: 10, padding: '10px 16px', fontSize: 12.5 }}>{toast}</div>}
    </div>
  )
}

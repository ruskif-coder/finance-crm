import { useEffect, useMemo, useState } from 'react'
import { card, btn, btnSm, inp, CAP, MONO, UI } from '@/components/salesTableKit'
import { fmtFull } from '@/lib/salesFormat'
import { overlayClose } from '@/lib/overlay'
import { detailText } from '@/lib/loadError'
import { makeApi } from '@/lib/http'

// Демо-реестр входящих ЭДО. Данные и действия локальные: ничего не пишется в БД.
const INITIAL = [
  {
    id: 'DEMO-01/09.12', supplier: 'ООО «Тест-Альфа»', inn: '7700000001', kpp: '770101001',
    invoice: '1001', invoiceDate: '30.09.2026', month: '2026-09', total: 10000.00, vat: 0,
    status: 'review', docs: ['счёт', 'УПД'], items: 1, confidence: 0.98,
    docsList: [
      { kind: 'счёт', name: 'Счёт № 1001 от 30.09.2026', source: 'Диадок · PDF' },
      { kind: 'УПД', name: 'УПД № 1001 от 30.09.2026', source: 'Диадок · XML' },
    ],
    itemRows: [
      { no: 1, name: 'Тестовая услуга A', qty: '1', unit: 'усл.', price: 10000.00, sum: 10000.00, vat: 0, total: 10000.00 },
    ],
    note: 'Счёт и УПД пришли одним сообщением',
  },
  {
    id: 'DEMO-02/09.12', supplier: 'АО «Тест-Бета»', inn: '7700000002', kpp: '770101001',
    invoice: null, invoiceDate: null, month: '2026-09', total: 12000.00, vat: 2000.00,
    status: 'wait_invoice', docs: ['УПД'], items: 1, confidence: 0.94,
    docsList: [{ kind: 'УПД', name: 'УПД № 2002 от 30.09.2026', source: 'Диадок · XML' }],
    itemRows: [{ no: 1, name: 'Тестовая услуга B', qty: '1', unit: 'усл.', price: 12000.00, sum: 10000.00, vat: 2000.00, total: 12000.00 }],
    note: 'Есть УПД, счёта нет — операция не создаётся',
  },
  {
    id: 'DEMO-03/09.12', supplier: 'ООО «Тест-Гамма»', inn: '7700000003', kpp: '770101001',
    invoice: '1003', invoiceDate: '30.09.2026', month: '2026-09', total: 30000.00, vat: 5000.00,
    status: 'review', docs: ['счёт'], items: 1, confidence: 0.97,
    docsList: [{ kind: 'счёт', name: 'Счёт № 1003 от 30.09.2026', source: 'Диадок · XML' }],
    itemRows: [{ no: 1, name: 'Тестовая услуга C', qty: '1', unit: 'усл.', price: 30000.00, sum: 25000.00, vat: 5000.00, total: 30000.00 }],
    note: 'УПД ещё нет — можно утвердить с меткой «УПД нет»',
  },
  {
    id: 'DEMO-04/09.12', supplier: 'ООО «Тест-Дельта»', inn: '7700000004', kpp: '770101001',
    invoice: '1004', invoiceDate: '30.09.2026', month: '2026-09', total: 40000.00, vat: 8000.00,
    status: 'group', docs: ['счёт', 'УПД'], items: 1, confidence: 0.91,
    docsList: [
      { kind: 'счёт', name: 'Счёт № 1004 от 30.09.2026', source: 'Диадок · PDF' },
      { kind: 'УПД', name: 'УПД № 1004 от 30.09.2026', source: 'Диадок · XML' },
    ],
    comparison: [
      { label: 'ИНН поставщика', a: '7700000004', b: '7700000004', ok: true },
      { label: 'Поставщик', a: 'ООО «Тест-Дельта»', b: 'ООО «Тест-Дельта»', ok: true },
      { label: 'Номер', a: '1004', b: '1004', ok: true },
      { label: 'Дата', a: '30.09.2026', b: '30.09.2026', ok: true },
      { label: 'Сумма с НДС', a: '40 000,00', b: '40 000,00', ok: true },
      { label: 'Месяц услуги', a: 'сентябрь 2026', b: 'сентябрь 2026', ok: true },
      { label: 'Основание', a: 'РА № ТЕСТ-01', b: 'РА № ТЕСТ-01', ok: true },
    ],
    itemRows: [{ no: 1, name: 'Тестовая услуга D', qty: '1', unit: 'усл.', price: 40000.00, sum: 32000.00, vat: 8000.00, total: 40000.00 }],
    note: 'Счёт и УПД пришли разными сообщениями',
  },
  {
    id: 'DEMO-05/09.12', supplier: 'ООО «Тест-Эпсилон»', inn: '7700000005', kpp: '770101001',
    invoice: '1005', invoiceDate: '30.09.2026', month: '2026-09', total: 50000.00, vat: 10000.00,
    status: 'approved', docs: ['счёт', 'УПД'], items: 1, confidence: 0.96, operation: 'OP-0000',
    docsList: [
      { kind: 'счёт', name: 'Счёт № 1005 от 30.09.2026', source: 'Диадок · PDF' },
      { kind: 'УПД', name: 'УПД № 1005 от 30.09.2026', source: 'Диадок · XML' },
    ],
    itemRows: [{ no: 1, name: 'Тестовая услуга E', qty: '1', unit: 'усл.', price: 50000.00, sum: 40000.00, vat: 10000.00, total: 50000.00 }],
    note: 'Утверждён владельцем · в плане оплат',
  },
  {
    id: 'DEMO-06/10.12', supplier: 'ООО «Тест-Дзета»', inn: '7700000006', kpp: '770101001',
    invoice: '1006', invoiceDate: '07.12.2026', month: null, total: 60000.00, vat: 10000.00,
    status: 'review', docs: ['счёт'], items: 1, confidence: 0.88,
    docsList: [{ kind: 'счёт', name: 'Счёт № 1006 от 07.12.2026', source: 'Диадок · PDF' }],
    itemRows: [{ no: 1, name: 'Тестовая услуга F', qty: '1', unit: 'усл.', price: 60000.00, sum: 50000.00, vat: 10000.00, total: 60000.00 }],
    note: 'Месяц услуги не определён — утверждение заблокировано',
  },
  {
    id: 'DEMO-07/10.12', supplier: 'ООО «Тест-Эта»', inn: '7700000007', kpp: '770101001',
    invoice: '1007', invoiceDate: '30.06.2026', month: '2026-06', total: 7000.00, vat: 0,
    status: 'error', docs: ['счёт'], items: 0, confidence: 0.42,
    docsList: [{ kind: 'счёт', name: 'Счёт № 1007 от 30.06.2026', source: 'Диадок · PDF' }],
    itemRows: [],
    note: 'PDF без текстового слоя — нужен ручной разбор',
  },
]

const STATUS = {
  review: { label: 'На утверждении', bg: 'var(--warning-tint, #fef3c7)', color: 'var(--warning, #b45309)' },
  wait_invoice: { label: 'Ждём счёт', bg: '#e0f2fe', color: '#0369a1' },
  group: { label: 'Требует связки', bg: '#ede9fe', color: '#6d28d9' },
  approved: { label: 'Утверждён', bg: 'var(--income-tint, #dcfce7)', color: 'var(--income, #15803d)' },
  error: { label: 'Ошибка', bg: 'var(--danger-tint, #fee2e2)', color: 'var(--danger, #b91c1c)' },
}

const MONTHS = {
  '2026-06': 'июнь 2026', '2026-07': 'июль 2026', '2026-08': 'август 2026',
  '2026-09': 'сентябрь 2026', '2026-10': 'октябрь 2026', '2026-11': 'ноябрь 2026', '2026-12': 'декабрь 2026',
}

const TABS = [
  ['all', 'Все'],
  ['review', 'На утверждении'],
  ['wait_invoice', 'Ждём счёт'],
  ['group', 'Требует связки'],
  ['error', 'Ошибки'],
  ['approved', 'Утверждённые'],
]

const API_STATUS = {
  'на утверждении': 'review', 'ждём счёт': 'wait_invoice', 'требует связки': 'group',
  'утверждён': 'approved', 'отклонён': 'error', 'ошибка': 'error',
  'получен': 'review', 'разбирается': 'review',
}

function mapApiPackage(p) {
  const docs = p.documents || []
  const inv = docs.find(d => d.kind === 'счёт')
  return {
    id: `#${p.id}`, rawId: p.id,
    supplier: p.supplier?.name || '—', inn: p.supplier?.inn || '', kpp: p.supplier?.kpp || '',
    invoice: inv?.number || null, invoiceDate: inv?.date || null,
    month: p.service_month || null, total: Number(p.total || 0), vat: Number(p.vat || 0),
    status: API_STATUS[p.status] || 'review',
    docs: [...new Set(docs.map(d => d.kind).filter(k => k === 'счёт' || k === 'УПД'))],
    items: docs.reduce((n, d) => n + (d.items?.length || 0), 0),
    confidence: 0.8,
    docsList: docs.map(d => ({ kind: d.kind, name: `${d.kind} № ${d.number || '—'} от ${d.date || '—'}`,
      source: `${p.source === 'diadoc' ? 'Диадок' : 'Загрузка'} · ${d.file_name?.split('.').pop()?.toUpperCase() || ''}` })),
    itemRows: docs.flatMap(d => (d.items || []).map(x => ({
      no: x.no, name: x.description, qty: x.qty, unit: x.unit, price: x.price,
      sum: x.sum, vat: x.vat, total: x.total,
    }))),
    note: p.comment || (p.status === 'ждём счёт' ? 'Есть УПД, счёта нет — операция не создаётся'
      : p.status === 'утверждён' ? 'Утверждён владельцем · в плане оплат'
      : p.status === 'требует связки' ? 'Похожие документы из разных сообщений'
      : inv ? 'Счёт в пакете' : 'Документ получен'),
    comparison: null,
  }
}

function Chip({ status }) {
  const s = STATUS[status] || { label: status, bg: 'var(--bg-subtle)', color: 'var(--text-muted)' }
  return <span style={{ display: 'inline-block', padding: '3px 7px', borderRadius: 6, background: s.bg, color: s.color, fontFamily: MONO, fontSize: 9.5, fontWeight: 700, letterSpacing: '.02em', whiteSpace: 'nowrap' }}>{s.label}</span>
}

function money(v) {
  return v === null || v === undefined ? '—' : fmtFull(v)
}

function Summary({ data }) {
  const count = (s) => data.filter(x => x.status === s).length
  const cells = [
    ['На утверждении', count('review'), 'var(--warning, #b45309)'],
    ['Ждём счёт', count('wait_invoice'), '#0369a1'],
    ['Требует связки', count('group'), '#6d28d9'],
    ['Ошибки', count('error'), 'var(--danger, #b91c1c)'],
    ['Без месяца', data.filter(x => !x.month && x.status !== 'approved').length, 'var(--text-muted)'],
    ['В плане оплат', data.filter(x => x.operation).length, 'var(--income, #15803d)'],
  ]
  return (
    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(6, minmax(110px, 1fr))', gap: 8, marginBottom: 14 }}>
      {cells.map(([label, n, color]) => (
        <div key={label} style={{ ...card, borderRadius: 12, padding: '10px 12px' }}>
          <div style={{ ...CAP, marginBottom: 4 }}>{label}</div>
          <div style={{ fontFamily: MONO, fontSize: 22, fontWeight: 700, color }}>{n}</div>
        </div>
      ))}
    </div>
  )
}

export default function IncomingEdoDemo({ live = false }) {
  const [data, setData] = useState(live ? [] : INITIAL)
  const [tab, setTab] = useState('all')
  const [q, setQ] = useState('')
  const [selectedId, setSelectedId] = useState(null)
  const [month, setMonth] = useState('')
  const [reason, setReason] = useState('')
  const [toast, setToast] = useState('')
  const [loading, setLoading] = useState(live)
  const [syncBusy, setSyncBusy] = useState(false)
  const [apiError, setApiError] = useState('')

  const selected = data.find(x => x.id === selectedId) || null

  useEffect(() => {
    const cur = data.find(x => x.id === selectedId)
    setMonth(cur?.month || '')
    setReason('')
  }, [selectedId, data])

  useEffect(() => {
    if (!live) return undefined
    let alive = true
    ;(async () => {
      setLoading(true)
      try {
        const res = await makeApi(localStorage.getItem('token')).get('/incoming?limit=200')
        if (!alive) return
        setData((res.data?.items || []).map(mapApiPackage))
        setApiError('')
      } catch (e) {
        if (alive) setApiError('Не удалось загрузить входящие: ' + detailText(e, 'сервер не ответил'))
      } finally {
        if (alive) setLoading(false)
      }
    })()
    return () => { alive = false }
  }, [live])

  async function reload() {
    if (!live) return
    try {
      const res = await makeApi(localStorage.getItem('token')).get('/incoming?limit=200')
      setData((res.data?.items || []).map(mapApiPackage))
      setApiError('')
    } catch (e) {
      setApiError('Не удалось обновить входящие: ' + detailText(e, 'сервер не ответил'))
    }
  }

  async function openPackage(row) {
    setSelectedId(row.id)
    if (!live || !row.rawId) return
    try {
      const res = await makeApi(localStorage.getItem('token')).get(`/incoming/${row.rawId}`)
      const full = mapApiPackage(res.data)
      setData(ds => ds.map(x => x.id === row.id ? full : x))
    } catch (e) {
      flash('Не удалось открыть пакет: ' + detailText(e, 'сервер не ответил'))
    }
  }

  const filtered = useMemo(() => {
    const s = q.trim().toLowerCase()
    return data.filter(x => (tab === 'all' || x.status === tab) && (!s ||
      [x.id, x.supplier, x.inn, x.invoice, x.note].filter(Boolean).join(' ').toLowerCase().includes(s)))
  }, [data, tab, q])

  function flash(text) {
    setToast(text)
    window.setTimeout(() => setToast(''), 2800)
  }

  async function approve() {
    if (!selected || selected.status !== 'review') return
    if (!selected.invoice) return flash('Нельзя утвердить без счёта')
    if (!month) return flash('Сначала выберите месяц услуги')
    if (live) {
      try {
        await makeApi(localStorage.getItem('token')).post(`/incoming/${selected.rawId}/approve`,
          { service_month: month, pay_plan: true })
        await reload()
        flash('Пакет утверждён, операция создана и поставлена в план оплат')
        setSelectedId(null)
      } catch (e) {
        flash('Не удалось утвердить: ' + detailText(e, 'сервер не ответил'))
      }
      return
    }
    setData(ds => ds.map(x => x.id === selected.id
      ? { ...x, status: 'approved', month, operation: x.operation || `OP-${Math.floor(8400 + Math.random() * 500)}`, note: 'Утверждён владельцем · в плане оплат' }
      : x))
    flash('Пакет утверждён, операция создана и поставлена в план оплат')
    setSelectedId(null)
  }

  async function reject() {
    if (!selected || !reason.trim()) return flash('Причина отказа обязательна')
    if (live) {
      try {
        await makeApi(localStorage.getItem('token')).post(`/incoming/${selected.rawId}/reject`, { reason: reason.trim() })
        await reload()
        flash('Пакет отклонён')
        setSelectedId(null)
      } catch (e) {
        flash('Не удалось отклонить: ' + detailText(e, 'сервер не ответил'))
      }
      return
    }
    setData(ds => ds.map(x => x.id === selected.id ? { ...x, status: 'error', note: `Отклонён: ${reason.trim()}` } : x))
    flash('Пакет отклонён')
    setSelectedId(null)
  }

  async function sync() {
    if (!live) return flash('Синхронизация Диадока — в демо не запускается')
    setSyncBusy(true)
    try {
      const res = await makeApi(localStorage.getItem('token')).post('/incoming/sync')
      await reload()
      flash(`Диадок: импортировано ${res.data?.imported || 0}, пропущено ${res.data?.skipped || 0}`)
    } catch (e) {
      flash('Синхронизация не прошла: ' + detailText(e, 'сервер не ответил'))
    } finally {
      setSyncBusy(false)
    }
  }

  function merge() {
    if (!selected) return
    if (live) return flash('Склейка пакетов в API пока не подключена')
    setData(ds => ds.map(x => x.id === selected.id ? { ...x, status: 'review', note: 'Счёт и УПД объединены вручную после сравнения' } : x))
    flash('Пакет объединён: счёт и УПД теперь одна связка')
  }

  return (
    <div>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap', marginBottom: 10 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          {!live && <span style={{ display: 'inline-block', padding: '3px 7px', borderRadius: 5, background: 'var(--accent-tint, #e0e7ff)', color: 'var(--accent)', fontFamily: MONO, fontSize: 9, fontWeight: 700 }}>ДЕМО</span>}
          <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>{live ? 'Данные из Диадока. Загрузка — по кнопке, без крона.' : 'Данные тестовые. Кнопки только показывают сценарий — в базу ничего не пишется.'}</span>
        </div>
        <button onClick={sync} disabled={syncBusy} style={{ ...btnSm(false), opacity: syncBusy ? .55 : 1 }}>{syncBusy ? 'Синхронизация…' : 'Проверить Диадок'}</button>
      </div>

      {apiError && <div style={{ padding: '9px 12px', marginBottom: 10, borderRadius: 10, background: 'var(--danger-tint, #fee2e2)', color: 'var(--danger, #b91c1c)', fontSize: 12 }}>{apiError}</div>}
      {loading && <div style={{ padding: 24, color: 'var(--text-muted)', fontSize: 13 }}>Загружаем входящие из Диадока…</div>}

      <div style={{ ...card, borderRadius: 12, padding: '10px 13px', marginBottom: 10, display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', borderColor: 'var(--accent-border)' }}>
        <span style={{ fontFamily: MONO, fontSize: 9, fontWeight: 700, color: 'var(--accent)', background: 'var(--accent-tint)', borderRadius: 5, padding: '3px 6px' }}>УВЕДОМЛЕНИЕ</span>
        <span style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>
          Новые входящие: <b>{data.filter(x => x.status === 'review').length}</b> ждут утверждения ·{' '}
          <b>{data.filter(x => x.status === 'wait_invoice').length}</b> ждём счёт ·{' '}
          <b>{data.filter(x => x.status === 'group').length}</b> требует связки
        </span>
        <button onClick={() => setTab('review')} style={{ ...btnSm(false), marginLeft: 'auto' }}>Показать на утверждении</button>
      </div>

      <Summary data={data} />

      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 10 }}>
        {TABS.map(([key, label]) => {
          const n = key === 'all' ? data.length : data.filter(x => x.status === key).length
          return (
            <button key={key} onClick={() => setTab(key)}
              style={{ ...btnSm(tab === key), borderRadius: 20, padding: '6px 11px' }}>
              {label} <span style={{ opacity: .65, fontFamily: MONO }}>{n}</span>
            </button>
          )
        })}
      </div>

      <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 10 }}>
        <input value={q} onChange={e => setQ(e.target.value)} placeholder="Поиск: ИНН, поставщик, номер счёта, пакет…"
          style={{ ...inp, width: 360, maxWidth: '100%' }} />
        <span style={{ marginLeft: 'auto', fontSize: 11, color: 'var(--text-muted)', fontFamily: MONO }}>показано {filtered.length} из {data.length}</span>
      </div>

      <div style={{ ...card, borderRadius: 14, overflow: 'hidden' }}>
        <div style={{ overflowX: 'auto' }}>
          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12.5 }}>
            <thead>
              <tr style={{ background: 'var(--bg-subtle)' }}>
                {['Пакет', 'Поставщик', 'Документы', 'Счёт', 'Месяц услуги', 'Сумма', 'Статус', ''].map((h, i) => (
                  <th key={i} style={{ textAlign: 'left', padding: '9px 10px', borderBottom: '1px solid var(--border-card)', fontFamily: MONO, fontSize: 9, letterSpacing: '.06em', textTransform: 'uppercase', color: 'var(--text-faint)', fontWeight: 600, whiteSpace: 'nowrap' }}>{h}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {filtered.map(x => (
                <tr key={x.id} onClick={() => openPackage(x)} style={{ cursor: 'pointer', borderBottom: '1px solid var(--border-card)' }}>
                  <td style={{ padding: '10px 10px', fontFamily: MONO, fontSize: 11, fontWeight: 700, color: 'var(--accent)', whiteSpace: 'nowrap' }}>{x.id}<div style={{ fontFamily: UI, fontSize: 10, fontWeight: 500, color: 'var(--text-faint)', marginTop: 3 }}>{x.note}</div></td>
                  <td style={{ padding: '10px 10px', minWidth: 190 }}><b>{x.supplier}</b><div style={{ fontSize: 10, color: 'var(--text-muted)', marginTop: 2 }}>ИНН {x.inn} · КПП {x.kpp || '—'}</div></td>
                  <td style={{ padding: '10px 10px', whiteSpace: 'nowrap' }}>{x.docs.map(d => <span key={d} style={{ display: 'inline-block', marginRight: 4, padding: '2px 6px', borderRadius: 5, background: d === 'УПД' ? 'var(--income-tint, #dcfce7)' : 'var(--bg-subtle)', color: d === 'УПД' ? 'var(--income, #15803d)' : 'var(--text-secondary)', fontSize: 10 }}>{d}</span>)}</td>
                  <td style={{ padding: '10px 10px', whiteSpace: 'nowrap' }}>{x.invoice || <span style={{ color: 'var(--danger, #b91c1c)', fontSize: 11 }}>нет счёта</span>}<div style={{ fontSize: 10, color: 'var(--text-muted)' }}>{x.invoiceDate || '—'}</div></td>
                  <td style={{ padding: '10px 10px', whiteSpace: 'nowrap' }}>{x.month ? MONTHS[x.month] : <span style={{ color: 'var(--danger, #b91c1c)' }}>не определён</span>}</td>
                  <td style={{ padding: '10px 10px', fontFamily: MONO, whiteSpace: 'nowrap', fontWeight: 700 }}>{money(x.total)}</td>
                  <td style={{ padding: '10px 10px' }}><Chip status={x.status} /></td>
                  <td style={{ padding: '10px 10px', textAlign: 'right' }}><button style={btnSm(false)} onClick={e => { e.stopPropagation(); openPackage(x) }}>Открыть</button></td>
                </tr>
              ))}
              {!filtered.length && <tr><td colSpan={8} style={{ padding: 30, textAlign: 'center', color: 'var(--text-muted)' }}>{live ? 'Пока нет входящих документов. Нажмите «Проверить Диадок».' : 'Ничего не найдено'}</td></tr>}
            </tbody>
          </table>
        </div>
      </div>

      {selected && (
        <div {...overlayClose(() => setSelectedId(null))} style={{ position: 'fixed', inset: 0, background: 'rgba(15,23,42,.35)', zIndex: 80, display: 'flex', justifyContent: 'flex-end' }}>
          <aside onClick={e => e.stopPropagation()} style={{ width: 760, maxWidth: '96vw', height: '100%', background: 'var(--bg-card)', overflowY: 'auto', boxShadow: 'var(--shadow-modal)', padding: '20px 22px 26px' }}>
            <div style={{ display: 'flex', alignItems: 'flex-start', gap: 12 }}>
              <div style={{ flex: 1 }}>
                <div style={{ ...CAP, marginBottom: 4 }}>Пакет · {selected.id}</div>
                <div style={{ fontSize: 20, fontWeight: 800, letterSpacing: '-.02em' }}>{selected.supplier}</div>
                <div style={{ fontSize: 11, color: 'var(--text-muted)', marginTop: 4 }}>ИНН {selected.inn} · КПП {selected.kpp || '—'} · {selected.docs.join(' + ')}</div>
              </div>
              <Chip status={selected.status} />
              <button onClick={() => setSelectedId(null)} style={{ ...btnSm(false), fontSize: 16, lineHeight: 1 }}>×</button>
            </div>

            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8, margin: '16px 0' }}>
              <div style={{ background: 'var(--bg-subtle)', borderRadius: 10, padding: '10px 12px' }}>
                <div style={{ ...CAP, marginBottom: 3 }}>Счёт</div>
                <div style={{ fontWeight: 700 }}>{selected.invoice || '—'}</div>
                <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>{selected.invoiceDate || 'нет даты'}</div>
              </div>
              <div style={{ background: 'var(--bg-subtle)', borderRadius: 10, padding: '10px 12px' }}>
                <div style={{ ...CAP, marginBottom: 3 }}>Сумма с НДС</div>
                <div style={{ fontFamily: MONO, fontWeight: 700 }}>{money(selected.total)}</div>
                <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>НДС {money(selected.vat)}</div>
              </div>
            </div>

            <div style={{ ...CAP, margin: '16px 0 6px' }}>Документы пакета</div>
            {selected.docsList.map(d => (
              <div key={d.name} style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '9px 10px', border: '1px solid var(--border-card)', borderRadius: 10, marginBottom: 6 }}>
                <span style={{ width: 40, height: 26, borderRadius: 6, display: 'grid', placeItems: 'center', background: d.kind === 'УПД' ? 'var(--income-tint, #dcfce7)' : 'var(--bg-subtle)', color: d.kind === 'УПД' ? 'var(--income, #15803d)' : 'var(--text-secondary)', fontFamily: MONO, fontSize: 9, fontWeight: 700 }}>{d.kind === 'УПД' ? 'УПД' : 'СЧ'}</span>
                <div style={{ flex: 1, minWidth: 0 }}><div style={{ fontSize: 12.5, fontWeight: 600 }}>{d.name}</div><div style={{ fontSize: 10, color: 'var(--text-muted)' }}>{d.source}</div></div>
                <button style={btnSm(false)} onClick={() => flash('Открытие оригинала — в демо отключено')}>Открыть</button>
              </div>
            ))}

            {selected.comparison && (
              <div style={{ marginTop: 16, border: '1px solid var(--border-card)', borderRadius: 12, overflow: 'hidden' }}>
                <div style={{ padding: '10px 12px', background: 'var(--accent-tint, #e0e7ff)' }}>
                  <div style={{ fontWeight: 700, fontSize: 12.5 }}>Похоже на один пакет</div>
                  <div style={{ fontSize: 10.5, color: 'var(--text-muted)', marginTop: 2 }}>Совпало {selected.comparison.filter(c => c.ok).length} из {selected.comparison.length}. Ничего не склеиваем без подтверждения.</div>
                </div>
                <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 11.5 }}>
                  <thead><tr style={{ background: 'var(--bg-subtle)' }}><th style={{ textAlign: 'left', padding: '7px 10px', fontSize: 9, color: 'var(--text-faint)' }}>Поле</th><th style={{ textAlign: 'left', padding: '7px 10px', fontSize: 9, color: 'var(--text-faint)' }}>Счёт</th><th style={{ textAlign: 'left', padding: '7px 10px', fontSize: 9, color: 'var(--text-faint)' }}>УПД</th><th style={{ textAlign: 'center', padding: '7px 10px', fontSize: 9, color: 'var(--text-faint)' }}>Совпало</th></tr></thead>
                  <tbody>{selected.comparison.map(c => <tr key={c.label} style={{ borderTop: '1px solid var(--border-card)' }}><td style={{ padding: '7px 10px', color: 'var(--text-muted)' }}>{c.label}</td><td style={{ padding: '7px 10px' }}>{c.a}</td><td style={{ padding: '7px 10px' }}>{c.b}</td><td style={{ padding: '7px 10px', textAlign: 'center', color: c.ok ? 'var(--income, #15803d)' : 'var(--danger, #b91c1c)', fontWeight: 700 }}>{c.ok ? '✓' : '≠'}</td></tr>)}</tbody>
                </table>
                <div style={{ display: 'flex', gap: 8, padding: 10 }}><button style={btnSm(true)} onClick={merge}>Объединить</button><button style={btnSm(false)} onClick={() => flash('Оставлено отдельными пакетами')}>Оставить отдельно</button></div>
              </div>
            )}

            <div style={{ ...CAP, margin: '18px 0 6px' }}>Месяц услуги</div>
            <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
              <select value={month} onChange={e => setMonth(e.target.value)} style={{ ...inp, minWidth: 190 }}>
                <option value="">— не определён —</option>
                {Object.entries(MONTHS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
              </select>
              {!selected.month && <span style={{ fontSize: 11, color: 'var(--danger, #b91c1c)' }}>без месяца утверждение запрещено</span>}
            </div>

            <div style={{ ...CAP, margin: '18px 0 6px' }}>Позиции счёта <span style={{ color: 'var(--text-faint)', fontWeight: 500 }}>· {selected.items}</span></div>
            {selected.itemRows.length ? (
              <div style={{ border: '1px solid var(--border-card)', borderRadius: 10, overflow: 'auto', maxHeight: 260 }}>
                <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 11.5 }}>
                  <thead><tr style={{ background: 'var(--bg-subtle)' }}><th style={{ textAlign: 'left', padding: 7, fontSize: 9, color: 'var(--text-faint)' }}>№</th><th style={{ textAlign: 'left', padding: 7, fontSize: 9, color: 'var(--text-faint)' }}>Товар / услуга</th><th style={{ textAlign: 'right', padding: 7, fontSize: 9, color: 'var(--text-faint)' }}>Кол-во</th><th style={{ textAlign: 'right', padding: 7, fontSize: 9, color: 'var(--text-faint)' }}>Цена</th><th style={{ textAlign: 'right', padding: 7, fontSize: 9, color: 'var(--text-faint)' }}>Сумма</th></tr></thead>
                  <tbody>{selected.itemRows.map(it => <tr key={it.no} style={{ borderTop: '1px solid var(--border-card)' }}><td style={{ padding: 7, fontFamily: MONO }}>{it.no}</td><td style={{ padding: 7, minWidth: 260 }}>{it.name}</td><td style={{ padding: 7, textAlign: 'right', whiteSpace: 'nowrap' }}>{it.qty} {it.unit || ''}</td><td style={{ padding: 7, textAlign: 'right', fontFamily: MONO, whiteSpace: 'nowrap' }}>{money(it.price)}</td><td style={{ padding: 7, textAlign: 'right', fontFamily: MONO, whiteSpace: 'nowrap' }}>{money(it.total)}</td></tr>)}</tbody>
                </table>
              </div>
            ) : <div style={{ fontSize: 11.5, color: 'var(--danger, #b91c1c)', padding: '8px 0' }}>Таблица не разобрана: нужен ручной разбор PDF.</div>}

            <div style={{ margin: '18px 0 6px', ...CAP }}>Решение</div>
            {selected.status === 'approved' ? (
              <div style={{ padding: '10px 12px', borderRadius: 10, background: 'var(--income-tint, #dcfce7)', color: 'var(--income, #15803d)', fontSize: 12.5 }}>
                Утверждён владельцем. Создана операция <b>{selected.operation}</b>, пакет привязан, стоит в плане оплат.
              </div>
            ) : selected.status === 'wait_invoice' ? (
              <div style={{ padding: '10px 12px', borderRadius: 10, background: '#e0f2fe', color: '#0369a1', fontSize: 12.5 }}>Ждём счёт. Операция появится после счёта и утверждения владельцем.</div>
            ) : selected.status === 'group' ? (
              <div style={{ padding: '10px 12px', borderRadius: 10, background: '#ede9fe', color: '#6d28d9', fontSize: 12.5 }}>Сначала подтвердите склейку в блоке сравнения — после этого пакет станет «На утверждении».</div>
            ) : selected.status === 'error' ? (
              <div style={{ padding: '10px 12px', borderRadius: 10, background: 'var(--danger-tint, #fee2e2)', color: 'var(--danger, #b91c1c)', fontSize: 12.5 }}>Документ не разобран: нужен ручной разбор PDF/скана. Операция не создаётся.</div>
            ) : (
              <>
                <textarea value={reason} onChange={e => setReason(e.target.value)} placeholder="Причина отказа (обязательна для отклонения)" style={{ ...inp, width: '100%', minHeight: 58, resize: 'vertical' }} />
                <div style={{ display: 'flex', gap: 8, marginTop: 8, flexWrap: 'wrap' }}>
                  <button onClick={approve} disabled={!selected.invoice || !month} style={{ ...btn(true), opacity: (!selected.invoice || !month) ? .45 : 1 }}>Утвердить (владелец) и в план оплат</button>
                  <button onClick={reject} style={btnSm(false)}>Отклонить</button>
                  <span style={{ fontSize: 10.5, color: 'var(--text-muted)', alignSelf: 'center' }}>только владелец · запись в аудит</span>
                </div>
              </>
            )}
          </aside>
        </div>
      )}

      {toast && <div style={{ position: 'fixed', bottom: 24, left: '50%', transform: 'translateX(-50%)', zIndex: 100, background: 'var(--text-primary)', color: 'var(--bg-card)', borderRadius: 10, padding: '10px 16px', fontSize: 12.5, boxShadow: 'var(--shadow-modal)' }}>{toast}</div>}
    </div>
  )
}

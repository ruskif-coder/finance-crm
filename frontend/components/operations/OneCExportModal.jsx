import { useEffect, useMemo, useState } from 'react'
import { card, btn, btnSm, inp, CAP, MONO, UI } from '@/components/salesTableKit'
import { overlayClose } from '@/lib/overlay'
import { detailText } from '@/lib/loadError'
import { makeApi } from '@/lib/http'
import { todayMsk } from '@/lib/dates'
import { fmtFull } from '@/lib/salesFormat'

export default function OneCExportModal({ ids, accounts, onClose, onOpenOp }) {
  const [preview, setPreview] = useState(null)
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const [accountId, setAccountId] = useState('')
  const [date, setDate] = useState(todayMsk())
  const [checked, setChecked] = useState({})

  const usable = useMemo(() => (accounts || []).filter(a => a.is_active && a.export_payments && (a.currency || 'RUB') === 'RUB' && a.rs && a.bik), [accounts])
  useEffect(() => {
    if (usable.length && !accountId) setAccountId(String((usable.find(a => a.is_primary) || usable[0]).id))
  }, [usable, accountId])

  useEffect(() => {
    let alive = true
    setPreview(null); setErr('')
    makeApi(localStorage.getItem('token')).post('/operations/export/1c/preview', { ids })
      .then(r => {
        if (!alive) return
        setPreview(r.data)
        setChecked(Object.fromEntries((r.data.items || []).filter(x => x.ready).map(x => [x.id, true])))
      })
      .catch(e => { if (alive) setErr(detailText(e, 'Не удалось проверить операции')) })
    return () => { alive = false }
  }, [ids])

  const ready = (preview?.items || []).filter(x => x.ready)
  const manual = (preview?.items || []).filter(x => !x.ready)
  const chosen = ready.filter(x => checked[x.id])

  async function submit() {
    if (!chosen.length || !accountId) return
    setBusy(true)
    try {
      const res = await makeApi(localStorage.getItem('token')).post('/operations/export/1c',
        { ids: chosen.map(x => x.id), bank_account_id: Number(accountId), payment_date: date },
        { responseType: 'blob' })
      const url = URL.createObjectURL(new Blob([res.data], { type: 'text/plain;charset=windows-1251' }))
      const a = document.createElement('a')
      a.href = url; a.download = `1c_payments_${date}.txt`; a.click()
      URL.revokeObjectURL(url)
      onClose()
    } catch (e) {
      setErr(detailText(e, 'Не удалось сформировать файл'))
    } finally { setBusy(false) }
  }

  return (
    <div {...overlayClose(onClose)} style={{ position: 'fixed', inset: 0, zIndex: 90, background: 'rgba(15,23,42,.42)', display: 'grid', placeItems: 'center', padding: 20 }}>
      <div onClick={e => e.stopPropagation()} style={{ ...card, borderRadius: 16, width: 920, maxWidth: '96vw', maxHeight: '92vh', overflow: 'auto', padding: 18 }}>
        <div style={{ display: 'flex', alignItems: 'flex-start', gap: 10 }}>
          <div>
            <div style={{ ...CAP, marginBottom: 3 }}>Выгрузка · 1С</div>
            <div style={{ fontSize: 20, fontWeight: 800, letterSpacing: '-.02em' }}>Платёжный реестр 1CClientBankExchange</div>
            <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 3 }}>Выбрано операций: {ids.length}. Файл — cp1251, для импорта в 1С/банк.</div>
          </div>
          <button onClick={onClose} style={{ ...btnSm(false), marginLeft: 'auto', fontSize: 16 }}>×</button>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: '1fr 170px', gap: 10, marginTop: 14 }}>
          <label style={{ ...CAP, display: 'flex', flexDirection: 'column', gap: 5 }}>Счёт списания
            <select value={accountId} onChange={e => setAccountId(e.target.value)} style={{ ...inp, width: '100%', fontFamily: UI }}>
              <option value="">— выберите счёт —</option>
              {usable.map(a => <option key={a.id} value={a.id}>{a.label} · …{String(a.rs).slice(-4)}</option>)}
            </select>
          </label>
          <label style={{ ...CAP, display: 'flex', flexDirection: 'column', gap: 5 }}>Дата платежа
            <input type="date" value={date} onChange={e => setDate(e.target.value)} style={{ ...inp, width: '100%' }} />
          </label>
        </div>
        {!usable.length && <div style={{ marginTop: 8, fontSize: 12, color: 'var(--danger-fg)' }}>Нет активного рублёвого счёта с р/с и БИК.</div>}
        {err && <div style={{ marginTop: 10, padding: '9px 11px', borderRadius: 8, background: 'var(--danger-tint)', color: 'var(--danger-fg)', fontSize: 12 }}>{err}</div>}
        {!preview && !err && <div style={{ padding: 24, color: 'var(--text-muted)', fontSize: 13 }}>Проверяем документы и реквизиты…</div>}

        {preview && <>
          <div style={{ display: 'flex', gap: 8, marginTop: 12 }}>
            <span style={{ ...btnSm(false), cursor: 'default', background: 'var(--income-tint)', color: 'var(--income-fg)' }}>Готовы: {ready.length}</span>
            <span style={{ ...btnSm(false), cursor: 'default', background: 'var(--warning-tint)', color: 'var(--warning-fg)' }}>Вручную: {manual.length}</span>
            <span style={{ marginLeft: 'auto', fontFamily: MONO, fontSize: 12, alignSelf: 'center' }}>{fmtFull(preview.ready_amount || 0)}</span>
          </div>

          {!!ready.length && <div style={{ marginTop: 12 }}>
            <div style={{ fontWeight: 800, fontSize: 13, marginBottom: 6 }}>Можно выгрузить</div>
            <div style={{ border: '1px solid var(--border-card)', borderRadius: 10, overflow: 'hidden' }}>
              <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12 }}>
                <thead><tr style={{ background: 'var(--bg-subtle)' }}>{['', 'Операция', 'Контрагент', 'Сумма', 'Счёт', 'Документы'].map(h => <th key={h} style={{ textAlign: 'left', padding: '7px 8px', fontFamily: MONO, fontSize: 9, color: 'var(--text-faint)' }}>{h}</th>)}</tr></thead>
                <tbody>{ready.map(x => <tr key={x.id} style={{ borderTop: '1px solid var(--border-card)' }}><td style={{ padding: '7px 8px' }}><input type="checkbox" checked={!!checked[x.id]} onChange={() => setChecked(s => ({ ...s, [x.id]: !s[x.id] }))} /></td><td style={{ padding: '7px 8px', fontFamily: MONO }}>#{x.id}</td><td style={{ padding: '7px 8px' }}>{x.counterparty || '—'}</td><td style={{ padding: '7px 8px', fontFamily: MONO }}>{fmtFull(x.amount)}</td><td style={{ padding: '7px 8px', fontFamily: MONO }}>{x.invoice || '—'}</td><td style={{ padding: '7px 8px' }}><span style={{ padding: '2px 6px', borderRadius: 5, background: 'var(--income-tint)', color: 'var(--income-fg)', fontSize: 10 }}>счёт разобран</span></td></tr>)}</tbody>
              </table>
            </div>
          </div>}

          {!!manual.length && <div style={{ marginTop: 14 }}>
            <div style={{ fontWeight: 800, fontSize: 13, marginBottom: 6, color: 'var(--warning-fg)' }}>Нужно загрузить вручную</div>
            <div style={{ border: '1px solid var(--warning-border)', borderRadius: 10, overflow: 'hidden' }}>
              {manual.map(x => <div key={x.id} style={{ display: 'flex', alignItems: 'flex-start', gap: 8, padding: '8px 10px', borderTop: '1px solid var(--warning-border)', background: 'var(--warning-bg)' }}>
                <span style={{ fontFamily: MONO, fontSize: 11, paddingTop: 2 }}>#{x.id}</span>
                <div style={{ flex: 1, minWidth: 0 }}><div style={{ fontSize: 12.5, fontWeight: 700 }}>{x.counterparty || 'Контрагент не указан'} · {fmtFull(x.amount)}</div><div style={{ fontSize: 11, color: 'var(--warning-fg)', marginTop: 2 }}>{x.missing.join(' · ')}</div></div>
                {onOpenOp && <button style={btnSm(false)} onClick={() => { onClose(); onOpenOp(x.id) }}>Открыть</button>}
              </div>)}
            </div>
          </div>}

          <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginTop: 16 }}>
            <span style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>В файл попадут только отмеченные готовые операции.</span>
            <button onClick={submit} disabled={busy || !chosen.length || !accountId} style={{ ...btn(true), marginLeft: 'auto', opacity: (busy || !chosen.length || !accountId) ? .45 : 1 }}>{busy ? 'Формируем…' : `Сформировать ${chosen.length}`}</button>
            <button onClick={onClose} style={btn(false)}>Отмена</button>
          </div>
        </>}
      </div>
    </div>
  )
}

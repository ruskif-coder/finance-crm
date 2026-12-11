/**
 * Выбор документов для аннулирования в ЭДО (09.12.2026).
 * Две кнопки: только отозвать или отозвать и вернуть в работу.
 */
import { useEffect, useState } from 'react'
import { Modal, btn, btnSm, MONO } from '@/components/salesTableKit'
import api, { auth } from '@/lib/api'
import { detailText } from '@/lib/loadError'

export default function AnnulChoiceModal({ code, onClose, onDone }) {
  const [data, setData] = useState(null)
  const [picked, setPicked] = useState({})
  const [reason, setReason] = useState('')
  const [agreement, setAgreement] = useState(false)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const [done, setDone] = useState('')

  useEffect(() => {
    api.get(`/master-deals/${code}/edo/annul/options`, auth())
      .then(r => {
        setData(r.data)
        setPicked(Object.fromEntries((r.data.documents || []).filter(d => d.can_annul).map(d => [d.id, true])))
      })
      .catch(e => setErr(detailText(e, 'Не удалось получить документы пакета')))
  }, [code])

  const docs = data?.documents || []
  const ids = Object.keys(picked).filter(k => picked[k]).map(Number)
  const selected = docs.filter(d => ids.includes(d.id))
  const signed = selected.some(d => d.signed)
  const pending = data?.pending
  const cancelPending = async () => {
    if (!pending || !window.confirm('Отменить заявку на аннулирование? Документы снова можно будет выбрать.')) return
    setBusy(true); setErr('')
    try {
      await api.post(`/master-deals/${code}/edo/annul/${pending.id}/cancel`, {}, auth())
      setDone('Заявка отменена — выберите документы заново')
      await Promise.resolve(onDone?.())
      onClose?.()
    } catch (e) { setErr(detailText(e, 'Заявка не отменена')) } finally { setBusy(false) }
  }
  const send = async (mode) => {
    if (!ids.length) { setErr('Выберите хотя бы один документ'); return }
    if (!reason.trim()) { setErr('Нужна причина аннулирования'); return }
    if (signed && !agreement) { setErr('Документ уже подписан контрагентом — подтвердите «по соглашению»'); return }
    setBusy(true); setErr('')
    try {
      await api.post(`/master-deals/${code}/edo/annul`, {
        reason: reason.trim(), documents: ids, mode, agreement,
      }, auth())
      setDone(mode === 'return_agree'
        ? 'Заявка создана: после подтверждения аннулирования пакет вернётся в «Согласование»'
        : mode === 'return_1c'
          ? 'Заявка создана: после подтверждения документы вернутся в 1С'
          : 'Заявка на аннулирование создана')
      await Promise.resolve(onDone?.())
      onClose?.()
    } catch (e) { setErr(detailText(e, 'Аннулирование не создано')) } finally { setBusy(false) }
  }

  return (
    <Modal title={`Аннулировать · ${code}`} width={620} onClose={onClose}
      footer={<>
        <span style={{ marginRight: 'auto', fontSize: 11.5, color: 'var(--text-muted)' }}>
          {done || 'Действие — в Диадоке. Вернитесь и нажмите «Проверить статусы»; подписанные файлы в систему не загружаются'}
        </span>
        <button style={btn(false)} disabled={busy} onClick={onClose}>Закрыть</button>
        <button style={{ ...btn(true), opacity: busy || pending ? 0.6 : 1 }} disabled={busy || !!pending} onClick={() => send('return_agree')}>Аннулировать и вернуть в согласование</button>
        <button style={{ ...btn(false), borderColor: 'var(--warning-border)', color: 'var(--warning-fg)' }} disabled={busy || !!pending} onClick={() => send('return_1c')}>В 1С</button>
      </>}>
      {!!err && <div style={{ marginBottom: 10, fontSize: 12, color: 'var(--danger-fg)' }}>⚠ {err}</div>}
      {!data && !err && <div style={{ padding: 18, color: 'var(--text-faint)' }}>Загрузка документов…</div>}
      {!!data && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          {!!data.preflight?.reason && !pending && (
            <div style={{ padding: '8px 10px', borderRadius: 8, background: 'var(--bg-card)', border: '1px solid var(--border-card)', fontSize: 11.5, color: 'var(--text-muted)' }}>
              Возврат в согласование: {data.preflight.reason}
            </div>
          )}
          {!!pending && (
            <div style={{ padding: '9px 10px', borderRadius: 8, background: 'var(--warning-tint)', color: 'var(--warning-fg)', fontSize: 12, lineHeight: 1.45 }}>
              <b>Заявка на аннулирование №{pending.id} уже создана</b> и ждёт действия в Диадоке. Пока она активна, повторно выбрать документы нельзя.
              <button style={{ ...btnSm(false), marginTop: 7 }} disabled={busy} onClick={cancelPending}>Отменить заявку и выбрать заново</button>
            </div>
          )}
          {data.draft && <div style={{ fontSize: 12.5, color: 'var(--warning-fg)' }}>В пакете есть черновик — его нельзя аннулировать, только удалить.</div>}
          {!docs.length && <div style={{ fontSize: 12.5, color: 'var(--text-faint)' }}>В пакете нет ДС/УПД для аннулирования.</div>}
          {!!docs.length && <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12.5, fontWeight: 700 }}>
            <input type="checkbox" checked={ids.length === docs.filter(d => d.can_annul).length && !!ids.length}
              onChange={e => setPicked(Object.fromEntries(docs.filter(d => d.can_annul).map(d => [d.id, e.target.checked])))} />
            Выбрать всё
          </label>}
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            {docs.map(d => (
              <label key={d.id} style={{ display: 'grid', gridTemplateColumns: '24px minmax(0,1fr) auto', gap: 8, alignItems: 'center',
                padding: '7px 9px', borderRadius: 8, border: '1px solid var(--border-card)', background: 'var(--bg-card)', opacity: d.can_annul ? 1 : 0.55 }}>
                <input type="checkbox" disabled={!d.can_annul} checked={!!picked[d.id]}
                  onChange={e => setPicked(s => ({ ...s, [d.id]: e.target.checked }))} />
                <span style={{ minWidth: 0 }}>
                  <span style={{ display: 'block', fontSize: 12.5, fontWeight: 700 }}>{d.kind} · {d.label}</span>
                  <span style={{ display: 'block', fontSize: 11.5, color: 'var(--text-muted)' }}>{d.state}{d.why ? ` · ${d.why}` : ''}</span>
                </span>
                <span style={{ fontFamily: MONO, fontSize: 10.5, color: d.signed ? 'var(--warning-fg)' : 'var(--text-muted)' }}>{d.signed ? 'подписан' : ''}</span>
              </label>
            ))}
          </div>
          {signed && (
            <label style={{ display: 'flex', gap: 8, alignItems: 'flex-start', fontSize: 12, color: 'var(--warning-fg)', lineHeight: 1.45 }}>
              <input type="checkbox" checked={agreement} onChange={e => setAgreement(e.target.checked)} />
              Контрагент уже подписал выбранные документы — аннулирование только по соглашению.
            </label>
          )}
          <label style={{ display: 'flex', flexDirection: 'column', gap: 5, fontSize: 12 }}>
            <span style={{ fontWeight: 600, color: 'var(--text-secondary)' }}>Причина</span>
            <input value={reason} onChange={e => setReason(e.target.value)} maxLength={500}
              placeholder="Что не так с документами" style={{ ...btnSm(false), padding: '8px 10px', fontWeight: 400 }} />
          </label>
        </div>
      )}
    </Modal>
  )
}

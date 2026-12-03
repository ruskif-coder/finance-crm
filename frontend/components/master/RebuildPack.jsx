/**
 * «Пересобрать пакет» — админская правка состава мастер-сделки (03.12.2026, Д3 плана «пустые мастер-сделки»).
 * Состав меняется на месте, ДС пересобираются с ТЕМИ ЖЕ номерами и датами (`annexes.rebuild_frozen`): текст документа
 * обновляется, клиенту нужен новый экземпляр. Поэтому только админ, с причиной и с предупреждением на экране.
 */
import { useState } from 'react'
import { Modal, btn, inp, MONO } from '@/components/salesTableKit'
import { rub2 } from '@/lib/salesFormat'

export default function RebuildPack({ m, busy, onClose, onSave }) {
  const cur = m.deals || []
  const cand = m.candidates || []
  const [keep, setKeep] = useState(() => new Set(cur.map(d => d.id)))
  const [add, setAdd] = useState(() => new Set())
  const [reason, setReason] = useState('')
  const ids = [...keep, ...add]
  const changed = ids.length !== cur.length || [...add].length > 0
  const ok = reason.trim() && ids.length && changed && !busy
  const toggle = (set, setter, id) => { const n = new Set(set); n.has(id) ? n.delete(id) : n.add(id); setter(n) }
  const row = (d, on, onPick, sub) => (
    <label key={d.id} style={{ display: 'flex', gap: 8, alignItems: 'baseline', padding: '7px 9px', borderRadius: 8, cursor: 'pointer',
      background: on ? 'var(--accent-tint)' : 'transparent', border: '1px solid ' + (on ? 'var(--accent-border)' : 'transparent') }}>
      <input type="checkbox" checked={on} onChange={onPick} style={{ marginTop: 3 }} />
      <b style={{ fontFamily: MONO, fontSize: 12, color: 'var(--accent)' }}>{d.code}</b>
      <span style={{ fontSize: 12.5, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{d.title}</span>
      <span style={{ marginLeft: 'auto', fontSize: 11.5, color: 'var(--text-muted)', whiteSpace: 'nowrap' }}>{sub}</span>
    </label>
  )
  return (
    <Modal title={`Пересобрать ${m.code}`} width={720} onClose={onClose}>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 12, fontSize: 13 }}>
        <div style={{ padding: '10px 12px', borderRadius: 10, background: 'var(--warning-tint)', border: '1px solid var(--warning-border)',
          color: 'var(--warning-text)', fontSize: 12.5, lineHeight: 1.45 }}>
          Состав пакета изменится, а ДС пересоберутся с теми же номерами и датами — текст и суммы обновятся. Тот, у кого
          документ уже на руках, увидит другую редакцию: нужен новый экземпляр.
        </div>
        <div>
          <span style={{ fontSize: 11, letterSpacing: '.06em', textTransform: 'uppercase', fontWeight: 700, color: 'var(--text-faint)' }}>Сейчас в пакете</span>
          {cur.length ? cur.map(d => row(d, keep.has(d.id), () => toggle(keep, setKeep, d.id), rub2(d.total_net))) : <span style={{ fontSize: 12.5, color: 'var(--text-muted)' }}>пусто</span>}
        </div>
        <div>
          <span style={{ fontSize: 11, letterSpacing: '.06em', textTransform: 'uppercase', fontWeight: 700, color: 'var(--text-faint)' }}>Добавить из этого договора и месяца</span>
          {cand.length ? cand.map(c => row(c, add.has(c.id), () => toggle(add, setAdd, c.id), c.stage || ''))
            : <span style={{ fontSize: 12.5, color: 'var(--text-muted)' }}>других сделок по договору за {m.period} нет</span>}
        </div>
        <label>
          <span style={{ fontSize: 11, letterSpacing: '.06em', textTransform: 'uppercase', fontWeight: 700, color: 'var(--text-faint)' }}>Причина</span>
          <input value={reason} onChange={e => setReason(e.target.value)} autoFocus
            placeholder="что не так в составе: лишняя/недостающая сделка, ошибка выбора" style={{ ...inp, width: '100%', marginTop: 4 }} />
        </label>
        <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
          <button type="button" style={btn(false)} onClick={onClose}>Отмена</button>
          <button type="button" disabled={!ok} onClick={() => onSave(ids, reason.trim())}
            style={{ ...btn(true), opacity: ok ? 1 : 0.5, cursor: ok ? 'pointer' : 'not-allowed' }}>
            {busy ? 'Пересобираю…' : 'Пересобрать'}</button>
        </div>
      </div>
    </Modal>
  )
}

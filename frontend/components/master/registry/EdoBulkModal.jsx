/**
 * Массовая выгрузка в ЭДО (08.12.2026): список пакетов в «выставлении» с каналом ЭДО,
 * выбор всех/нескольких и поштучный прогресс. Каждый пакет идёт своим запросом к
 * `/master-deals/{код}/edo/send`; модалка не ждёт всю пачку — статус меняется по мере ответов.
 */
import { useEffect, useMemo, useState } from 'react'
import { Modal, btn, MONO } from '@/components/salesTableKit'
import { Cube } from '@/components/LogoLoader'
import { ST } from '@/lib/statusModel'
import api, { auth } from '@/lib/api'
import { detailText } from '@/lib/loadError'

const CONCURRENCY = 3

export default function EdoBulkModal({ rows, onClose, onDone }) {
  const ready = useMemo(() => (rows || []).filter(r =>
    r.status === ST.ISSUE && r.channel === 'ЭДО' && r.edo_stage === 'new'), [rows])
  const [picked, setPicked] = useState(() => new Set(ready.map(r => r.code)))
  const [progress, setProgress] = useState({})   // код → {state, text}
  const [running, setRunning] = useState(false)
  const [done, setDone] = useState(false)

  useEffect(() => { if (!running) setPicked(new Set(ready.map(r => r.code))) }, [ready, running])

  const selected = ready.filter(r => picked.has(r.code))
  const allOn = ready.length > 0 && selected.length === ready.length
  const toggle = (code) => setPicked(prev => {
    const next = new Set(prev)
    if (next.has(code)) next.delete(code); else next.add(code)
    return next
  })
  const mark = (code, state, text) => setProgress(p => ({ ...p, [code]: { state, text } }))

  const run = async () => {
    if (running || !selected.length) return
    setRunning(true); setDone(false)
    const queue = selected.map(r => r.code)
    let pos = 0
    const worker = async () => {
      while (pos < queue.length) {
        const code = queue[pos++]
        mark(code, 'running', 'создаём черновик…')
        try {
          await api.post(`/master-deals/${code}/edo/send`, {}, auth())
          mark(code, 'done', 'черновик создан')
        } catch (e) {
          mark(code, 'error', detailText(e, 'не удалось'))
        }
      }
    }
    await Promise.all(Array.from({ length: Math.min(CONCURRENCY, queue.length) }, worker))
    setRunning(false); setDone(true)
    onDone?.()
  }

  const okCount = Object.values(progress).filter(x => x.state === 'done').length
  const errCount = Object.values(progress).filter(x => x.state === 'error').length

  return (
    <Modal title="Выгрузить в ЭДО" width={760} onClose={() => { if (!running) onClose() }}
      summary={`Пакеты в «выставлении» с каналом ЭДО, без черновика: ${ready.length}`}
      footer={<>
        <span style={{ marginRight: 'auto', fontSize: 12, color: 'var(--text-muted)' }}>
          {done ? `Готово: ${okCount} создано${errCount ? `, ${errCount} с ошибкой` : ''}` : running ? `Обработано ${okCount + errCount} из ${selected.length}` : 'Выберите пакеты и создайте черновики'}
        </span>
        <button style={btn(false)} disabled={running} onClick={onClose}>Закрыть</button>
        <button style={{ ...btn(true), opacity: running || !selected.length ? 0.6 : 1 }}
          disabled={running || !selected.length} onClick={run}>
          {running ? <><Cube variant="spinner" size={14} /> Создаём…</> : `Создать черновики в ЭДО${selected.length ? ` · ${selected.length}` : ''}`}
        </button>
      </>}>
      {!ready.length && <div style={{ padding: 24, textAlign: 'center', color: 'var(--text-faint)' }}>Нет пакетов, готовых к выгрузке</div>}
      {!!ready.length && (
        <>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '2px 2px 8px', fontSize: 12, color: 'var(--text-secondary)' }}>
            <label style={{ display: 'inline-flex', gap: 6, alignItems: 'center', cursor: running ? 'default' : 'pointer' }}>
              <input type="checkbox" checked={allOn} disabled={running} onChange={() => setPicked(allOn ? new Set() : new Set(ready.map(r => r.code)))} />
              выбрать все
            </label>
            <span style={{ marginLeft: 'auto', fontFamily: MONO, fontSize: 11 }}>{selected.length} из {ready.length}</span>
          </div>
          <div style={{ display: 'flex', flexDirection: 'column', borderTop: '1px solid var(--border-inner)' }}>
            {ready.map(r => {
              const p = progress[r.code] || {}
              return (
                <label key={r.code} style={{ display: 'grid', gridTemplateColumns: '22px 88px minmax(0,1fr) 150px 120px', gap: 10,
                  alignItems: 'center', padding: '8px 2px', borderBottom: '1px solid var(--border-row)', fontSize: 12.5,
                  color: running ? 'var(--text-secondary)' : 'var(--text-primary)' }}>
                  <input type="checkbox" checked={picked.has(r.code)} disabled={running} onChange={() => toggle(r.code)} />
                  <span style={{ fontFamily: MONO, fontWeight: 700, color: 'var(--accent)' }}>{r.code}</span>
                  <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{r.counterparty || '—'}</span>
                  <span style={{ color: 'var(--text-muted)' }}>{r.period || '—'}</span>
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
                    {p.state === 'running' && <Cube variant="spinner" size={14} />}
                    {p.state === 'done' && <span style={{ color: 'var(--income-fg)', fontWeight: 800 }}>✓</span>}
                    {p.state === 'error' && <span style={{ color: 'var(--danger-fg)', fontWeight: 800 }}>⚠</span>}
                    <span title={p.text} style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
                      color: p.state === 'error' ? 'var(--danger-fg)' : p.state === 'done' ? 'var(--income-fg)' : 'var(--text-muted)' }}>
                      {p.text || 'ждёт выгрузки'}
                    </span>
                  </span>
                </label>
              )
            })}
          </div>
        </>
      )}
    </Modal>
  )
}

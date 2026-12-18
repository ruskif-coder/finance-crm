/**
 * «Договоры ОРД» — три вкладки из старого ОРД в одном окне:
 *   · Доходные     — доходные договоры кабинета, сошедшиеся с нашим реестром;
 *   · Изначальные  — справочник ord_initial_contracts (рекламодатель/исполнитель);
 *   · Разобрать    — доходные кабинета без нашего договора (новые и отложенные).
 *
 * Таблицы — по канону реестра «Контрагенты» (pages/directory/counterparties):
 * одна CSS-grid на шапку и строки, шапка без заливки (только нижняя граница),
 * mono-капс 10px, числа/связи справа, строки в одну линию с разделителем и hover.
 *
 * Данные — существующие ручки /api/ord/finals и /api/ord/initial; действия
 * «Разобрать» — /ord/finals/{id}/link|defer|reopen. Модалка из salesTableKit.
 */
import { useEffect, useMemo, useState } from 'react'
import { Modal, btn, btnSm, inp, MONO } from '@/components/salesTableKit'
import api, { auth } from '@/lib/http'
import { detailText } from '@/lib/loadError'
import { fmtDateFull } from '@/lib/salesFormat'
import { can, getPermissions } from '@/lib/auth'

const TABS = [
  { key: 'income', label: 'Доходные' },
  { key: 'initial', label: 'Изначальные' },
  { key: 'review', label: 'Разобрать' },
]
// Сетки — как COLS в реестре «Контрагенты»: одна на шапку и все строки.
// Текстовые колонки тянутся (fr), числовые/короткие — фикс, gap 12.
const GRID = {
  income: 'minmax(230px, 1.5fr) 110px 140px 96px 96px 110px minmax(220px, 1.2fr)',
  initial: 'minmax(220px, 1.4fr) minmax(200px, 1.2fr) 140px 94px minmax(180px, 1.1fr) 96px 112px 86px 56px',
  review: 'minmax(220px, 1.4fr) 112px 140px 94px 86px 110px minmax(220px, 1.2fr) 214px',
}
const HEAD = { fontFamily: MONO, fontSize: 10, letterSpacing: '.08em', textTransform: 'uppercase',
  color: 'var(--text-faint)', whiteSpace: 'nowrap', padding: '0 8px 10px', overflow: 'hidden', textOverflow: 'ellipsis' }
const CELL = { padding: '0 8px', minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }
const ROW = { display: 'grid', gap: 12, alignItems: 'center', padding: '10px 0',
  borderBottom: '1px solid var(--border-row)', borderRadius: 10 }
const rowHover = {
  onMouseEnter: (e) => { e.currentTarget.style.background = 'var(--bg-subtle)' },
  onMouseLeave: (e) => { e.currentTarget.style.background = 'transparent' },
}
const shortId = (v) => (v ? `…${String(v).slice(-8)}` : '—')
const emptyText = (tab, hasQ) => {
  if (hasQ) return 'Ничего не найдено — измените запрос.'
  if (tab === 'initial') return 'Изначальных договоров нет.'
  if (tab === 'income') return 'Доходных договоров, сошедшихся с нашим реестром, нет.'
  return 'Разбирать нечего: все доходные договоры кабинета сошлись с нашим реестром.'
}

function StatusChip({ value }) {
  const s = value || '—'
  const active = String(s).toLowerCase() === 'active'
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', height: 22, padding: '0 8px', borderRadius: 7,
      fontSize: 11, fontWeight: 700, whiteSpace: 'nowrap',
      background: active ? 'var(--income-tint)' : 'var(--bg-subtle)',
      color: active ? 'var(--income)' : 'var(--text-muted)' }}>{s}</span>
  )
}

function SourceBadge({ source }) {
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', height: 22, padding: '0 8px', borderRadius: 7,
      fontSize: 10.5, fontWeight: 700, fontFamily: MONO, whiteSpace: 'nowrap',
      background: source === 'prod' ? 'var(--danger-tint)' : source === 'demo' ? 'var(--accent-tint)' : 'var(--bg-subtle)',
      color: source === 'prod' ? 'var(--danger)' : source === 'demo' ? 'var(--accent)' : 'var(--text-muted)' }}>
      {source === 'prod' ? 'ПРОД' : source}
    </span>
  )
}

export default function OrdContractsModal({ onClose }) {
  const [tab, setTab] = useState('income')
  const [finals, setFinals] = useState([])
  const [initials, setInitials] = useState([])
  const [loading, setLoading] = useState(true)
  const [err, setErr] = useState('')
  const [q, setQ] = useState('')
  const [mayEdit, setMayEdit] = useState(false)
  const [busy, setBusy] = useState('')
  const [linking, setLinking] = useState(null)
  const [ours, setOurs] = useState(null)
  const [linkQ, setLinkQ] = useState('')
  const [defer, setDefer] = useState(null)
  const [deferNote, setDeferNote] = useState('')

  useEffect(() => { setMayEdit(can(getPermissions(), 'ord', 'edit')) }, [])

  const loadFinals = async () => {
    const r = await api.get('/ord/finals', { ...auth(), params: { state: 'all' } })
    setFinals(r.data?.items || [])
  }

  const loadAll = async () => {
    setLoading(true); setErr('')
    try {
      const [f, i] = await Promise.all([
        api.get('/ord/finals', { ...auth(), params: { state: 'all' } }),
        api.get('/ord/initial', auth()),
      ])
      setFinals(f.data?.items || [])
      setInitials(i.data || [])
    } catch (e) {
      setErr(detailText(e, 'Не удалось загрузить договоры ОРД'))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    loadAll()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    const onKey = (e) => {
      if (e.key !== 'Escape') return
      if (linking) { setLinking(null); return }
      if (defer) { setDefer(null); return }
      onClose?.()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [linking, defer, onClose])

  const income = useMemo(() => finals.filter(r => r.contract), [finals])
  const review = useMemo(() => finals.filter(r => !r.contract), [finals])
  const counts = { income: income.length, initial: initials.length, review: review.length }

  const rows = useMemo(() => {
    const needle = q.trim().toLowerCase()
    const has = (parts) => parts.filter(Boolean).join(' ').toLowerCase().includes(needle)
    if (tab === 'income') {
      return income.filter(r => !needle || has([r.client_name, r.client_inn, r.number, r.date, r.status,
        r.ord_id, r.contract?.number, r.contract?.counterparty, r.contract?.ord_contract_id]))
    }
    if (tab === 'initial') {
      return initials.filter(r => !needle || has([r.advertiser?.name, r.advertiser?.inn, r.contractor?.name,
        r.contractor?.inn, r.number, r.date, r.subject_type, r.status, r.ord_id, r.source]))
    }
    return review.filter(r => !needle || has([r.client_name, r.client_inn, r.number, r.date, r.status,
      r.ord_id, r.match_note, r.review_note, r.review_state]))
  }, [tab, q, income, initials, review])

  const openLink = async (row) => {
    setLinking(row); setLinkQ(''); setErr('')
    if (ours) return
    try {
      const r = await api.get('/contracts/registry', auth())
      setOurs(r.data?.items || [])
    } catch (e) {
      setErr(detailText(e, 'Не удалось загрузить реестр договоров'))
    }
  }

  const doLink = async (row, c) => {
    setBusy(String(row.id)); setErr('')
    try {
      await api.post(`/ord/finals/${row.id}/link`, { contract_id: c.id }, auth())
      setLinking(null)
      await loadFinals()
    } catch (e) {
      setErr(detailText(e, 'Не удалось привязать договор'))
    } finally {
      setBusy('')
    }
  }

  const doDefer = async () => {
    if (!defer || !deferNote.trim()) return
    setBusy(String(defer.id)); setErr('')
    try {
      await api.post(`/ord/finals/${defer.id}/defer`, { note: deferNote.trim() }, auth())
      setDefer(null); setDeferNote('')
      await loadFinals()
    } catch (e) {
      setErr(detailText(e, 'Не удалось отложить разбор'))
    } finally {
      setBusy('')
    }
  }

  const doReopen = async (row) => {
    setBusy(String(row.id)); setErr('')
    try {
      await api.post(`/ord/finals/${row.id}/reopen`, {}, auth())
      await loadFinals()
    } catch (e) {
      setErr(detailText(e, 'Не удалось вернуть на разбор'))
    } finally {
      setBusy('')
    }
  }

  const linkCands = useMemo(() => {
    if (!linking || !ours) return []
    const needle = linkQ.trim().toLowerCase()
    return ours
      .filter(c => !c.ord_contract_id)
      .filter(c => needle
        ? `${c.contract_number || ''} ${c.counterparty_name || ''} ${c.inn || ''}`.toLowerCase().includes(needle)
        : c.inn === linking.client_inn)
      .slice(0, 80)
  }, [linking, ours, linkQ])

  const activeGrid = GRID[tab]
  const headCell = (label, right) => (
    <div style={{ ...HEAD, textAlign: right ? 'right' : 'left' }}>{label}</div>
  )

  return (
    <>
      <Modal fill width={2000} title="Договоры ОРД" onClose={onClose}
        summary={`Кабинет ОРД · доходные ${counts.income} · изначальные ${counts.initial} · разобрать ${counts.review}`}
        footer={(
          <span style={{ display: 'flex', alignItems: 'center', gap: 12, width: '100%' }}>
            <span style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
              Доходные — кабинет, сошедшийся с нашим реестром; Изначальные — справочник ОРД; Разобрать — доходные кабинета без нашего договора.
            </span>
            <button type="button" style={{ ...btn(false), marginLeft: 'auto' }} onClick={onClose}>Закрыть</button>
          </span>
        )}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10, flex: 1, minHeight: 0 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <div role="tablist" style={{ display: 'inline-flex', gap: 6 }}>
              {TABS.map(t => (
                <button key={t.key} type="button" role="tab" aria-selected={tab === t.key}
                  onClick={() => { setTab(t.key); setQ(''); setErr('') }} style={btnSm(tab === t.key)}>
                  {t.label}
                  <span style={{ marginLeft: 6, fontFamily: MONO, fontSize: 11, opacity: 0.75 }}>{counts[t.key]}</span>
                </button>
              ))}
            </div>
            <input value={q} onChange={e => setQ(e.target.value)}
              placeholder="поиск: договор, юрлицо, ИНН, №, ID…"
              style={{ ...inp, width: 340, marginLeft: 'auto' }} />
            <button type="button" style={btnSm(false)} disabled={loading} onClick={loadAll}>Обновить</button>
          </div>

          {!!err && (
            <div style={{ padding: '9px 12px', borderRadius: 10, background: 'var(--danger-tint)',
              color: 'var(--danger)', fontSize: 12.5, display: 'flex', gap: 10, alignItems: 'center' }}>
              <span>{err}</span>
              <button type="button" style={{ ...btnSm(false), marginLeft: 'auto' }} onClick={loadAll}>Повторить</button>
            </div>
          )}

          {loading ? (
            <div style={{ padding: 24, color: 'var(--text-muted)', fontSize: 13 }}>Загрузка договоров…</div>
          ) : (
            <div style={{ flex: 1, minHeight: 0, overflow: 'auto' }}>
              <div style={{ display: 'grid', gridTemplateColumns: activeGrid, gap: 12, borderBottom: '1px solid var(--border-card)',
                position: 'sticky', top: 0, zIndex: 2, background: 'var(--bg-card)', paddingTop: 6 }}>
                {tab === 'income' && <>
                  {headCell('Заказчик')}{headCell('ИНН')}{headCell('№ в ОРД')}{headCell('Дата')}{headCell('Статус')}{headCell('ID в ОРД')}{headCell('Наш договор')}
                </>}
                {tab === 'initial' && <>
                  {headCell('Рекламодатель')}{headCell('Исполнитель')}{headCell('Номер')}{headCell('Дата')}{headCell('Вид')}{headCell('Статус')}{headCell('ID в ОРД')}{headCell('Источник')}{headCell('Связи', true)}
                </>}
                {tab === 'review' && <>
                  {headCell('Заказчик')}{headCell('ИНН')}{headCell('№ в ОРД')}{headCell('Дата')}{headCell('Статус')}{headCell('ID в ОРД')}{headCell('Почему / что делать')}{headCell('')}
                </>}
              </div>

              {rows.length === 0 && (
                <div style={{ padding: '28px 10px', textAlign: 'center', color: 'var(--text-muted)', fontSize: 13 }}>
                  {emptyText(tab, !!q.trim())}
                </div>
              )}

              {rows.map(r => tab === 'income' ? (
                <div key={r.id} {...rowHover} style={{ ...ROW, gridTemplateColumns: GRID.income }}>
                  <div style={{ ...CELL, fontSize: 13, fontWeight: 600, color: 'var(--text-primary)' }} title={r.client_name || ''}>{r.client_name || '—'}</div>
                  <div style={{ ...CELL, fontFamily: MONO, fontSize: 12, color: 'var(--text-secondary)' }}>{r.client_inn || '—'}</div>
                  <div style={{ ...CELL, fontFamily: MONO, fontSize: 12 }}>{r.number || 'б/н'}</div>
                  <div style={{ ...CELL, fontFamily: MONO, fontSize: 12, color: 'var(--text-secondary)' }}>{fmtDateFull(r.date)}</div>
                  <div style={CELL}><StatusChip value={r.status} /></div>
                  <div style={{ ...CELL, fontFamily: MONO, fontSize: 11.5, color: 'var(--text-muted)' }} title={r.ord_id || ''}>{shortId(r.ord_id)}</div>
                  <div style={{ ...CELL, fontSize: 12 }} title={`${r.contract?.number || ''}${r.contract?.counterparty ? ' · ' + r.contract.counterparty : ''}`}>
                    <span style={{ fontFamily: MONO }}>{r.contract?.number || 'б/н'}</span>
                    {!!r.contract?.counterparty && <span style={{ color: 'var(--text-muted)' }}> · {r.contract.counterparty}</span>}
                  </div>
                </div>
              ) : tab === 'initial' ? (
                <div key={r.id} {...rowHover} style={{ ...ROW, gridTemplateColumns: GRID.initial }}>
                  <div style={{ ...CELL, fontSize: 13, fontWeight: 600, color: 'var(--text-primary)' }} title={r.advertiser?.name || ''}>{r.advertiser?.name || '—'}</div>
                  <div style={{ ...CELL, fontSize: 12.5, color: 'var(--text-secondary)' }} title={r.contractor?.name || ''}>{r.contractor?.name || '—'}</div>
                  <div style={{ ...CELL, fontFamily: MONO, fontSize: 12 }}>{r.number || 'б/н'}</div>
                  <div style={{ ...CELL, fontFamily: MONO, fontSize: 12, color: 'var(--text-secondary)' }}>{fmtDateFull(r.date)}</div>
                  <div style={{ ...CELL, fontSize: 12.5, color: 'var(--text-secondary)' }} title={r.subject_type || ''}>{r.subject_type || '—'}</div>
                  <div style={CELL}><StatusChip value={r.status} /></div>
                  <div style={{ ...CELL, fontFamily: MONO, fontSize: 11.5, color: 'var(--text-muted)' }} title={r.ord_id || ''}>{shortId(r.ord_id)}</div>
                  <div style={CELL}><SourceBadge source={r.source} /></div>
                  <div style={{ ...CELL, fontFamily: MONO, fontSize: 12, textAlign: 'right', color: r.links ? 'var(--text-primary)' : 'var(--text-faint)' }}>{r.links || 0}</div>
                </div>
              ) : (
                <div key={r.id} {...rowHover} style={{ ...ROW, gridTemplateColumns: GRID.review }}>
                  <div style={{ ...CELL, fontSize: 13, fontWeight: 600, color: 'var(--text-primary)' }} title={r.client_name || ''}>{r.client_name || '—'}</div>
                  <div style={{ ...CELL, fontFamily: MONO, fontSize: 12, color: 'var(--text-secondary)' }}>{r.client_inn || '—'}</div>
                  <div style={{ ...CELL, fontFamily: MONO, fontSize: 12 }}>{r.number || 'б/н'}</div>
                  <div style={{ ...CELL, fontFamily: MONO, fontSize: 12, color: 'var(--text-secondary)' }}>{fmtDateFull(r.date)}</div>
                  <div style={CELL}><StatusChip value={r.status} /></div>
                  <div style={{ ...CELL, fontFamily: MONO, fontSize: 11.5, color: 'var(--text-muted)' }} title={r.ord_id || ''}>{shortId(r.ord_id)}</div>
                  <div style={{ ...CELL, display: 'flex', alignItems: 'center', gap: 6, fontSize: 12, color: 'var(--text-muted)' }}
                    title={`${r.match_note || ''}${r.review_note ? ` · ${r.review_note}` : ''}`}>
                    {r.review_state === 'deferred' && (
                      <span style={{ flex: '0 0 auto', padding: '1px 7px', borderRadius: 7, fontSize: 10.5, fontWeight: 700,
                        background: 'var(--warning-tint)', color: 'var(--warning-text)' }}>отложен</span>
                    )}
                    <span style={{ minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {r.review_state === 'deferred' ? (r.review_note || r.match_note || '—') : (r.match_note || '—')}
                    </span>
                  </div>
                  <div style={{ padding: '0 0 0 8px', textAlign: 'right', whiteSpace: 'nowrap' }}>
                    {!mayEdit ? (
                      <span style={{ fontSize: 12, color: 'var(--text-faint)' }}>нужно право на правку</span>
                    ) : r.review_state === 'deferred' ? (
                      <button type="button" style={btnSm(false)} disabled={!!busy} onClick={() => doReopen(r)}>
                        {busy === String(r.id) ? '…' : 'вернуть на разбор'}
                      </button>
                    ) : (
                      <>
                        <button type="button" style={btnSm(false)} disabled={!!busy} onClick={() => openLink(r)}>привязать</button>
                        <button type="button" style={{ ...btnSm(false), marginLeft: 6 }} disabled={!!busy}
                          onClick={() => { setDefer(r); setDeferNote(''); setErr('') }}>отложить</button>
                      </>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}

          <div style={{ display: 'flex', gap: 10, alignItems: 'center', fontSize: 11.5, color: 'var(--text-muted)' }}>
            <span>Показано {rows.length} из {counts[tab]}{q.trim() ? ` · поиск: «${q.trim()}»` : ''}</span>
            <span style={{ marginLeft: 'auto' }}>Данные кабинета ОРД · контур ПРОД</span>
          </div>
        </div>
      </Modal>

      {!!linking && (
        <Modal width={680} title="Привязать доходный договор ОРД к нашему"
          summary={`${linking.client_name || 'без заказчика'} · № ${linking.number || 'б/н'} · ИНН ${linking.client_inn || '—'}`}
          onClose={() => setLinking(null)}
          footer={(
            <span style={{ display: 'flex', gap: 8, marginLeft: 'auto' }}>
              <button type="button" style={btn(false)} onClick={() => setLinking(null)}>Отмена</button>
            </span>
          )}>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            <input autoFocus value={linkQ} onChange={e => setLinkQ(e.target.value)}
              placeholder="номер договора, контрагент или ИНН" style={{ ...inp, width: '100%' }} />
            {!ours ? (
              <div style={{ padding: 14, color: 'var(--text-muted)', fontSize: 12.5 }}>Загрузка реестра договоров…</div>
            ) : (
              <>
                <div style={{ maxHeight: 360, overflowY: 'auto', border: '1px solid var(--border-card)', borderRadius: 10 }}>
                  {linkCands.length === 0 && (
                    <div style={{ padding: 14, fontSize: 12.5, color: 'var(--text-muted)' }}>
                      {linkQ.trim()
                        ? 'Ничего не найдено — измените запрос.'
                        : 'Среди наших договоров с тем же ИНН свободных нет. Введите номер или контрагента в поиск.'}
                    </div>
                  )}
                  {linkCands.map(c => (
                    <button key={c.id} type="button" disabled={!!busy} onClick={() => doLink(linking, c)}
                      style={{ width: '100%', border: 0, borderBottom: '1px solid var(--border-row)', background: 'transparent',
                        padding: '8px 10px', cursor: 'pointer', display: 'flex', gap: 10, alignItems: 'baseline', textAlign: 'left',
                        fontFamily: 'inherit', color: 'inherit', fontSize: 12.5 }}>
                      <span style={{ fontFamily: MONO }}>{c.contract_number || 'б/н'}</span>
                      <span style={{ color: 'var(--text-muted)' }}>{c.counterparty_name || '—'}</span>
                      {c.inn === linking.client_inn && (
                        <span style={{ marginLeft: 'auto', fontSize: 11, color: 'var(--accent)' }}>ИНН совпадает</span>
                      )}
                    </button>
                  ))}
                </div>
                <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                  {linkQ.trim()
                    ? 'Показаны договоры по запросу; отметка ОРД уже стоящая на договоре — не предлагается.'
                    : 'Без поиска показаны договоры контрагента с тем же ИНН (отметка ОРД уже стоящая не предлагается).'}
                </div>
                {!!err && <div style={{ fontSize: 12.5, color: 'var(--danger)' }}>{err}</div>}
              </>
            )}
          </div>
        </Modal>
      )}

      {!!defer && (
        <Modal width={560} title="Отложить разбор"
          summary={`${defer.client_name || 'без заказчика'} · № ${defer.number || 'б/н'}`}
          onClose={() => { setDefer(null); setDeferNote('') }}
          footer={(
            <span style={{ display: 'flex', gap: 8, marginLeft: 'auto' }}>
              <button type="button" style={btn(false)} onClick={() => { setDefer(null); setDeferNote('') }}>Отмена</button>
              <button type="button" style={{ ...btn(true), opacity: deferNote.trim() ? 1 : 0.5 }}
                disabled={!deferNote.trim() || !!busy} onClick={doDefer}>
                {busy ? 'Сохраняю…' : 'Отложить'}
              </button>
            </span>
          )}>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            <div style={{ fontSize: 12.5, color: 'var(--text-muted)' }}>
              Причина обязательна: «отложено» без объяснения через месяц неотличимо от «забыли».
            </div>
            <textarea autoFocus rows={3} value={deferNote} onChange={e => setDeferNote(e.target.value)}
              placeholder="например: номер в ОРД ошибочный, попросили исправить"
              style={{ ...inp, width: '100%', resize: 'vertical' }} />
            {!!err && <div style={{ fontSize: 12.5, color: 'var(--danger)' }}>{err}</div>}
          </div>
        </Modal>
      )}
    </>
  )
}

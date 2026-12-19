/**
 * Модалка «Услуги месяца» годового плана (владелец 19.12.2026: понятнее и в нашей стилистике).
 *
 * Вместо тесного поповера — обычное окно кита (Modal): сделки месяца, в каждой строке
 * услуга, редактируемая ЦЕНА единицы, КОЛИЧЕСТВО и СУММА. Три поля связаны:
 *   · правишь количество → сумма = кол-во × цена (для CPM цена за 1000 показов);
 *   · правишь сумму → количество = сумма ÷ цена;
 *   · правишь цену → сумма пересчитывается от текущего количества.
 * Так «задали только единицы» больше не значит «бюджет 0». Своя цена строки хранится
 * в `unit_price` (иначе берётся из справочника). Доп. услуги — свои режимы
 * (100% / 50% / Бонус / ₽), у них цена — база, количество не задаётся.
 */
import React, { useEffect, useState } from 'react'
import { Modal, btn, MONO, UI } from '@/components/salesTableKit'
import { grp } from '@/lib/salesFormat'
import { num } from '@/lib/mpRow'
import {
  addonModeRate, amountFromUnits, catalogPrice, groupsOf, itemNumbers, mainCount,
  priceUnitLabel, unitLabel, unitsFromAmount,
} from '@/lib/yearPlanServices.mjs'

const T = {
  t1: 'var(--text-primary)', t2: 'var(--text-secondary)', t3: 'var(--text-muted)', t4: 'var(--text-faint)',
  accent: 'var(--accent)', accentTint: 'var(--accent-tint)', accentBorder: 'var(--accent-border)',
  border: 'var(--border-card)', inner: 'var(--border-inner)', row: 'var(--border-row)', subtle: 'var(--bg-subtle)',
  income: 'var(--income)', incomeTint: 'var(--income-tint)', incomeBorder: 'var(--income-border)',
  addon: 'var(--violet-fg)', addonTint: 'var(--violet-tint)', addonBorder: 'var(--violet-border)',
  danger: 'var(--danger-fg)',
}
const CAP = { fontFamily: MONO, fontSize: 9.5, fontWeight: 700, letterSpacing: '.08em', textTransform: 'uppercase', color: T.t4 }
const ROW_COLS = 'minmax(220px, 1fr) 238px 200px 150px 24px'
const NUM_INP = {
  width: 112, flex: '0 0 112px', boxSizing: 'border-box', height: 30, padding: '0 8px',
  border: `1px solid ${T.inner}`, borderRadius: 8, background: 'var(--bg-card)', color: T.t1,
  fontFamily: MONO, fontSize: 12.5, fontWeight: 700, textAlign: 'right', outline: 'none',
}
const SUFFIX = { fontSize: 10.5, fontWeight: 600, color: T.t4, whiteSpace: 'nowrap' }
const PICK = {
  width: '100%', display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10,
  padding: '7px 10px', marginBottom: 5, border: `1px solid ${T.inner}`, borderRadius: 9,
  background: 'var(--bg-card)', color: T.t1, fontFamily: UI, fontSize: 12.5, fontWeight: 600,
  textAlign: 'left', cursor: 'pointer',
}
const MINI = {
  height: 26, padding: '0 9px', borderRadius: 8, border: `1px solid ${T.border}`,
  background: 'var(--bg-card)', color: T.t2, fontFamily: UI, fontSize: 11.5, fontWeight: 700, cursor: 'pointer',
}
const CHIP = {
  height: 25, padding: '0 7px', borderRadius: 7, border: `1px solid ${T.addonBorder}`,
  background: 'transparent', color: T.t3, fontFamily: MONO, fontSize: 10, fontWeight: 700, cursor: 'pointer',
}

function NumInp({ value, onChange, label, suffix, title }) {
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5, minWidth: 0 }} title={title}>
      <input value={value || ''} inputMode="decimal" aria-label={label} placeholder="—"
        onFocus={e => e.target.select()} onChange={e => onChange(e.target.value)}
        style={NUM_INP} />
      <span style={SUFFIX}>{suffix}</span>
    </span>
  )
}

export default function MonthServicesModal({
  monthLabel, advertiserLabel, brandLabel,
  items = [], services = [], addons = [], svcById = {}, addonById = {}, nameOf,
  onChange, onClose, canEdit = true,
}) {
  const [pend, setPend] = useState(null)     // номер новой пустой сделки, пока в неё не добавили услугу
  const [drag, setDrag] = useState(null)     // индекс перетаскиваемой строки в items
  const [over, setOver] = useState(null)     // подсветка сделки-цели
  const [q, setQ] = useState('')

  useEffect(() => {
    const onKey = e => { if (e.key === 'Escape') { e.stopPropagation(); onClose() } }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const grps = groupsOf(items)
  const lastIdx = grps.length ? grps[grps.length - 1].idx : 0
  const target = pend != null ? pend : lastIdx
  const shown = pend != null && !grps.some(x => x.idx === pend)
    ? [...grps, { idx: pend, rows: [] }] : grps
  const multi = shown.length > 1
  const freeIdx = Math.max(lastIdx, pend != null ? pend : 0) + 1
  const canAddDeal = items.length > 0 && pend == null
  const total = (items || []).reduce((a, it) => a + (+(it && it.amount) || 0), 0)

  const patch = (j, next) => onChange(items.map((x, k) => (k === j ? next : x)))
  const view = it => itemNumbers(it, svcById, addonById)

  // ── правки строки: три поля связаны; цена единицы — своя у строки (unit_price) ──
  const editService = (j, field, raw) => {
    const it = items[j]; if (!it) return
    const v = view(it)
    if (field === 'units') {
      const units = num(raw)
      patch(j, { ...it, units, unit_price: v.price, amount: v.price > 0 ? amountFromUnits(units, v.price, v.calcForm) : v.amount })
    } else if (field === 'price') {
      const price = num(raw)
      patch(j, { ...it, unit_price: price, units: v.units, amount: (v.units > 0 && price > 0) ? amountFromUnits(v.units, price, v.calcForm) : v.amount })
    } else if (field === 'amount') {
      const amount = num(raw)
      patch(j, { ...it, amount, unit_price: v.price, units: v.price > 0 ? unitsFromAmount(amount, v.price, v.calcForm) : v.units })
    }
  }
  const editAddon = (j, field, raw) => {
    const it = items[j]; if (!it) return
    const v = view(it)
    if (field === 'price') {
      const price = num(raw), rate = addonModeRate(it.mode || 'full')
      patch(j, { ...it, unit_price: price, amount: rate == null ? v.amount : Math.round(price * rate * 100) / 100 })
    } else if (field === 'amount') {
      patch(j, { ...it, amount: num(raw), unit_price: v.price, mode: 'fix' })
    }
  }
  const setMode = (j, mode) => {
    const it = items[j]; if (!it) return
    const v = view(it), rate = addonModeRate(mode)
    patch(j, { ...it, mode, unit_price: v.price, amount: rate == null ? v.amount : Math.round(v.price * rate * 100) / 100 })
  }
  const setInventory = (j, inv) => {
    const it = items[j]; if (!it || (it.inventory || 'web') === inv) return
    const v = view(it)
    const price = catalogPrice({ ...it, inventory: inv }, svcById, addonById)
    patch(j, { ...it, inventory: inv, unit_price: price, units: v.units, amount: (v.units > 0 && price > 0) ? amountFromUnits(v.units, price, v.calcForm) : v.amount })
  }

  // ── добавление услуг в целевую сделку ──
  const add = obj => { onChange([...items, { ...obj, deal_idx: target }]); setPend(null) }
  const addService = s => {
    const inventory = s.separate_price ? 'web' : undefined
    const price = num(s.separate_price ? s.unit_price_web : s.unit_price)
    add({ ref_id: s.id, type: 'service', amount: 0, units: 0, unit_price: price, ...(inventory ? { inventory } : {}) })
  }
  const addAddon = a => {
    const price = num(a.unit_price)
    add({ ref_id: a.id, type: 'addon', amount: price, units: 0, unit_price: price, mode: 'full' })
  }
  const moveTo = (j, toIdx) => {
    onChange(items.map((x, k) => (k === j ? { ...x, deal_idx: toIdx } : x)))
    setPend(null)
  }
  const removeDeal = idx => {
    onChange(items.filter(x => (+(x.deal_idx) || 0) !== idx))
    if (pend === idx) setPend(null)
    if (over === idx) setOver(null)
  }

  const ql = q.trim().toLowerCase()
  const svcOpts = (services || []).filter(s => !ql || String(s.name || '').toLowerCase().includes(ql))
  const addonOpts = (addons || []).filter(a => !ql || String(a.name || '').toLowerCase().includes(ql))
  const noItems = !shown.length
  const footer = (
    <>
      <span style={{ fontSize: 12, color: T.t3 }}>Итого за месяц</span>
      <span style={{ fontFamily: MONO, fontSize: 15, fontWeight: 800, color: T.t1 }}>{grp(total)} ₽</span>
      <span style={{ fontSize: 11.5, color: T.t4, marginLeft: 'auto' }}>Изменения попадут в план после «Сохранить»</span>
      <button type="button" onClick={onClose} style={btn(true)}>Готово</button>
    </>
  )

  return (
    <Modal width={1120} onClose={onClose} title={`Услуги · ${monthLabel}`}
      summary={`${advertiserLabel || '—'} · ${brandLabel || 'бренд'} · сделок: ${shown.length} · ${grp(total)} ₽`}
      footer={footer}>
      <div style={{ fontSize: 12, color: T.t3, margin: '2px 0 12px', lineHeight: 1.45 }}>
        Цена и сумма — до НДС. Впишите количество — сумма посчитается по цене; впишите сумму — количество
        пересчитается. Цену единицы можно поправить в строке.
      </div>

      {noItems && (
        <div style={{ border: `1px dashed ${T.accentBorder}`, background: T.accentTint, color: T.accent, borderRadius: 12, padding: '14px 16px', fontSize: 12.5, fontWeight: 600, marginBottom: 12 }}>
          В этом месяце услуг пока нет — выберите их в блоке «Добавить услугу» ниже.
        </div>
      )}

      {shown.map((gr, gi) => {
        const sum = gr.rows.reduce((a, r) => a + (+(r.it && r.it.amount) || 0), 0)
        const empty = !gr.rows.length
        return (
          <div key={gr.idx}
            onDragOver={e => { if (drag != null) { e.preventDefault(); setOver(gr.idx) } }}
            onDragLeave={() => { if (over === gr.idx) setOver(null) }}
            onDrop={e => { e.preventDefault(); if (drag != null) moveTo(drag, gr.idx); setDrag(null); setOver(null) }}
            style={{ border: `1px solid ${over === gr.idx ? T.accent : T.border}`, borderRadius: 13, background: 'var(--bg-card)', marginBottom: 12, overflow: 'hidden', boxShadow: over === gr.idx ? `0 0 0 2px ${T.accentTint}` : undefined }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '9px 12px', background: T.subtle, borderBottom: `1px solid ${T.border}` }}>
              <span style={{ ...CAP, color: T.accent }}>Сделка {gi + 1}</span>
              <span style={{ fontFamily: MONO, fontSize: 12.5, fontWeight: 700, color: T.t1 }}>{grp(sum)} ₽</span>
              <span style={{ fontSize: 11.5, color: T.t3 }}>{empty ? 'пусто' : `позиций: ${gr.rows.length}`}</span>
              <span style={{ flex: 1 }} />
              {canEdit && shown.length > 1 && (
                <button type="button" title="Убрать эту сделку вместе с её услугами" onClick={() => removeDeal(gr.idx)}
                  style={{ background: 'none', border: 'none', padding: 0, color: T.danger, fontFamily: UI, fontSize: 11.5, fontWeight: 700, cursor: 'pointer' }}>Убрать сделку</button>
              )}
            </div>

            {!empty && (
              <div style={{ display: 'grid', gridTemplateColumns: ROW_COLS, gap: 8, padding: '7px 12px 5px', borderBottom: `1px solid ${T.row}`, ...CAP }}>
                <span>Услуга</span><span>Цена</span><span>Количество</span><span>Сумма, ₽</span><span />
              </div>
            )}
            {empty && <div style={{ padding: '10px 12px', fontSize: 12, color: T.t4 }}>Выберите услугу ниже — она попадёт в эту сделку.</div>}
            {mainCount(gr.rows) > 1 && (
              <div style={{ margin: '8px 12px 2px', padding: '6px 9px', borderRadius: 8, background: 'var(--warning-tint)', border: '1px solid var(--warning-border)', color: 'var(--warning-fg)', fontSize: 11, fontWeight: 700, lineHeight: 1.35 }}>
                В одной сделке несколько размещений — сделка создастся по первому. Разделите услуги: перетащите строку в другую сделку или нажмите «+ Ещё сделка».
              </div>
            )}
            {gr.rows.map(({ it, j }) => {
              const v = view(it)
              const s = it.type === 'addon' ? null : svcById[it.ref_id]
              const isAddon = v.addon
              const rowDrag = multi ? {
                draggable: true,
                onDragStart: e => { try { e.dataTransfer.setData('text/plain', String(j)); e.dataTransfer.effectAllowed = 'move' } catch {} setDrag(j) },
                onDragEnd: () => { setDrag(null); setOver(null) },
              } : {}
              return (
                <div key={j} style={{ display: 'grid', gridTemplateColumns: ROW_COLS, gap: 8, alignItems: 'center', padding: '7px 12px', borderTop: `1px solid ${T.row}`, background: drag === j ? T.accentTint : undefined }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0, flexWrap: 'wrap' }}>
                    {multi && <span {...rowDrag} title="Перетащить в другую сделку" style={{ cursor: 'grab', color: T.t4, fontSize: 13, userSelect: 'none', flex: '0 0 auto' }}>⠿</span>}
                    <span title={nameOf(it)} style={{ fontSize: 13, fontWeight: 600, color: isAddon ? T.addon : T.t1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', maxWidth: '100%' }}>{nameOf(it)}</span>
                    {s && s.separate_price && (
                      <span style={{ display: 'inline-flex', flex: '0 0 auto', border: `1px solid ${T.border}`, borderRadius: 6, overflow: 'hidden' }}>
                        {[['web', 'Web'], ['app', 'Моб']].map(([inv, lbl]) => {
                          const act = (it.inventory || 'web') === inv
                          return <button type="button" key={inv} onClick={() => setInventory(j, inv)} title={`Прайс: ${lbl}`}
                            style={{ border: 'none', padding: '3px 7px', fontSize: 9.5, fontWeight: 700, cursor: 'pointer', background: act ? T.accent : 'transparent', color: act ? 'var(--on-accent)' : T.t3, fontFamily: UI }}>{lbl}</button>
                        })}
                      </span>
                    )}
                  </div>

                  <div style={{ display: 'flex', alignItems: 'center' }}>
                    <NumInp value={v.price} label={`Цена — ${nameOf(it)}`} suffix={isAddon ? '₽' : `₽ ${priceUnitLabel(v.calcForm)}`}
                      title={isAddon ? 'Базовая цена доп. услуги' : 'Цена единицы; её можно изменить для этого расчёта'}
                      onChange={raw => (isAddon ? editAddon(j, 'price', raw) : editService(j, 'price', raw))} />
                  </div>

                  <div style={{ display: 'flex', alignItems: 'center', gap: 4, flexWrap: 'wrap' }}>
                    {isAddon ? (
                      [['full', '100%'], ['half', '50%'], ['bonus', 'Бонус'], ['fix', '₽']].map(([m, lbl]) => {
                        const act = (it.mode || 'full') === m
                        return <button type="button" key={m} onClick={() => setMode(j, m)}
                          title={m === 'fix' ? 'Фикс в рублях — впишите сумму в поле «Сумма»' : m === 'bonus' ? 'Бонус — сумма 0 ₽' : `Режим цены: ${lbl}`}
                          style={{ ...CHIP, background: act ? T.addon : 'transparent', borderColor: T.addonBorder, color: act ? 'var(--on-accent)' : T.t3 }}>{lbl}</button>
                      })
                    ) : (
                      <>
                        <NumInp value={v.units} label={`Количество — ${nameOf(it)}`} suffix={unitLabel(v.calcForm)}
                          title={v.calcForm === 'CPM' ? 'Показы; цена указана за 1000 показов' : v.calcForm === 'CPC' ? 'Клики; цена за клик' : 'Штуки'}
                          onChange={raw => editService(j, 'units', raw)} />
                        {v.price <= 0 && <span title="У услуги нет цены в справочнике — впишите её слева, чтобы считать бюджет" style={{ fontSize: 10, color: T.danger, fontWeight: 600 }}>нет цены</span>}
                      </>
                    )}
                  </div>

                  <div style={{ display: 'flex', alignItems: 'center' }}>
                    <NumInp value={v.amount} label={`Сумма — ${nameOf(it)}`} suffix="₽"
                      title="Сумма до НДС"
                      onChange={raw => (isAddon ? editAddon(j, 'amount', raw) : editService(j, 'amount', raw))} />
                  </div>

                  {canEdit && (
                    <button type="button" title="Убрать услугу" onClick={() => onChange(items.filter((_, k) => k !== j))}
                      style={{ border: 'none', background: 'none', padding: 0, fontFamily: UI, fontSize: 18, lineHeight: 1, color: T.danger, cursor: 'pointer' }}>×</button>
                  )}
                </div>
              )
            })}
          </div>
        )
      })}

      <div style={{ display: 'flex', alignItems: 'center', gap: 10, margin: '2px 0 14px' }}>
        <button type="button" disabled={!canAddDeal} onClick={() => canAddDeal && setPend(freeIdx)}
          title={canAddDeal ? 'Следующие услуги пойдут в новую сделку' : pend != null ? 'Сначала добавьте услугу в открытую сделку' : 'Сначала добавьте хотя бы одну услугу'}
          style={{ ...MINI, borderStyle: 'dashed', borderColor: canAddDeal ? T.accentBorder : T.border, color: canAddDeal ? T.accent : T.t4, cursor: canAddDeal ? 'pointer' : 'default', opacity: canAddDeal ? 1 : 0.65 }}>+ Ещё сделка</button>
        {pend != null && <span style={{ fontSize: 11.5, color: T.accent, fontWeight: 600 }}>Новая сделка {shown.length}: добавьте в неё услугу</span>}
        {!pend && multi && <span style={{ fontSize: 11.5, color: T.t4 }}>Услуги в разных сделках можно перетаскивать за ⠿</span>}
      </div>

      <div style={{ borderTop: `1px solid ${T.border}`, paddingTop: 12 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', marginBottom: 9 }}>
          <span style={{ fontSize: 14, fontWeight: 700, color: T.t1 }}>Добавить услугу</span>
          <span style={{ fontSize: 11.5, color: T.t3 }}>в сделку {shown.findIndex(x => x.idx === target) >= 0 ? shown.findIndex(x => x.idx === target) + 1 : shown.length + 1}</span>
          <span style={{ flex: 1 }} />
          <input value={q} onChange={e => setQ(e.target.value)} placeholder="Поиск услуги…" aria-label="Поиск услуги"
            style={{ width: 230, height: 30, boxSizing: 'border-box', padding: '0 10px', border: `1px solid ${T.border}`, borderRadius: 9, background: 'var(--bg-card)', color: T.t1, fontFamily: UI, fontSize: 12.5, outline: 'none' }} />
        </div>
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16 }}>
          <div>
            <div style={{ ...CAP, marginBottom: 5 }}>Размещения · {svcOpts.length}</div>
            {svcOpts.map(s => {
              const price = num(s.separate_price ? s.unit_price_web : s.unit_price)
              return (
                <button type="button" key={'s' + s.id} className="yp-opt" onClick={() => addService(s)} style={PICK}>
                  <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{s.name}</span>
                  <span style={{ fontFamily: MONO, fontSize: 10.5, fontWeight: 600, color: T.t3, whiteSpace: 'nowrap' }}>
                    {price > 0 ? `${grp(price)} ₽ · ${priceUnitLabel(s.calc_form)}` : 'цена не задана'}
                  </span>
                </button>
              )
            })}
            {!svcOpts.length && <div style={{ fontSize: 12, color: T.t4, padding: '5px 2px' }}>{ql ? 'ничего не найдено' : 'услуг нет'}</div>}
          </div>
          <div>
            <div style={{ ...CAP, marginBottom: 5, color: T.addon }}>Доп. услуги · {addonOpts.length}</div>
            {addonOpts.map(a => (
              <button type="button" key={'a' + a.id} className="yp-opt" onClick={() => addAddon(a)} style={PICK}>
                <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{a.name}</span>
                <span style={{ fontFamily: MONO, fontSize: 10.5, fontWeight: 600, color: T.t3, whiteSpace: 'nowrap' }}>{grp(a.unit_price || 0)} ₽</span>
              </button>
            ))}
            {!addonOpts.length && <div style={{ fontSize: 12, color: T.t4, padding: '5px 2px' }}>{ql ? 'ничего не найдено' : 'доп. услуг нет'}</div>}
          </div>
        </div>
      </div>
    </Modal>
  )
}

/**
 * Панель раскладки (дизайн §3–4, §7–8): стартовый № ДС, «Раскладка изменена», шаги 1–4, «Получится», «В YYYY-MM закрывали так».
 * Настройки меняют ЧЕРНОВИК (`draft`), предпросмотр считает сервер; «Сохранить раскладку» пишет. После выпуска ДС всё погашено.
 */
import { useState } from 'react'
import { contrastTone, useThemeKey } from '@/lib/theme'
import Link from 'next/link'
import api, { auth } from '@/lib/api'
import { MONO, UI, btn, inp, Segmented } from '@/components/salesTableKit'
import { isAdmin } from '@/lib/auth'
import { fmtDateTimeShort } from '@/lib/dates'
import { rub2, pctComma } from '@/lib/salesFormat'
import { CAP, CARD, Note, SETTING_LABEL, num, plural, sameSettings } from '@/components/master/kit'

// Кнопки внутри узкой панели (330px) — компактные, в одну строку.
const SMALL = { padding: '6px 12px', fontSize: 12.5, whiteSpace: 'nowrap', height: 32 }

const Chip = ({ on, label, disabled, onClick, title }) => (
  <button type="button" disabled={disabled} onClick={onClick} title={title}
    style={{ display: 'inline-flex', alignItems: 'center', gap: 7, height: 34, padding: '0 12px', borderRadius: 10, fontFamily: UI, fontWeight: 700, fontSize: 13,
      cursor: disabled ? 'default' : 'pointer', opacity: disabled ? 0.5 : 1, border: `1px solid ${on ? 'var(--accent)' : 'var(--border-card)'}`,
      background: on ? 'var(--accent-tint)' : 'var(--bg-card)', color: on ? 'var(--accent-fg)' : 'var(--text-secondary)' }}>
    <span style={{ width: 15, height: 15, borderRadius: 4, border: `1.5px solid ${on ? 'var(--md-on, var(--accent))' : 'var(--border-hover)'}`, background: on ? 'var(--md-on, var(--accent))' : 'transparent',
      color: 'var(--md-on-fg, var(--bg-card))', fontSize: 11, display: 'inline-flex', alignItems: 'center', justifyContent: 'center' }}>{on ? '✓' : ''}</span>{label}
  </button>
)

const Step = ({ n, title, hint, children }) => (
  <div style={{ padding: '12px 0', borderTop: '1px solid var(--border-row)' }}>
    <b style={{ fontSize: 14 }}>{n}. {title}</b>
    <div style={{ fontSize: 12, color: 'var(--text-muted)', margin: '3px 0 8px', lineHeight: 1.45 }}>{hint}</div>
    {children}
  </div>
)

// Вид документа по договору (владелец 31.10.2026): выбирается здесь, при первой сборке, вместе со стартовым номером, и
// фиксируется в договоре. Дальше переключать может только администратор — сервер держит то же правило (`doc_kind.assign`).
// Не выбран — для мастер-сделки предвыбрано «ДС»: так документы пакета печатаются и сейчас (решение 15.10.2026).
const WORDS = [{ value: 'приложение', label: 'ПР' }, { value: 'дс', label: 'ДС' }]
const wordLabel = (w) => (w === 'дс' ? 'ДС' : w === 'приложение' ? 'ПР' : 'не выбран')

function StartNo({ m, locked, busy, onSave }) {
  const fixed = (m.contract && m.contract.annex_word) || null
  const mayWord = !fixed || isAdmin()                          // первичный выбор — любому, кто собирает; дальше — админ
  const [word, setWord] = useState(fixed || 'дс')
  // Не задан руками — последний известный по договору (`start_no_auto`, 13.11.2026): спрашивать нечего, если и вид документа выбран.
  const shown = m.start_no != null ? m.start_no : m.start_no_auto
  const [edit, setEdit] = useState(shown == null || !fixed)
  const [v, setV] = useState(shown != null ? String(shown) : (m.last_issued != null ? String(m.last_issued) : ''))
  const [chk, setChk] = useState(null)
  const n = num(v)
  const bad = v !== '' && !(Number.isInteger(n) && n >= 0)
  const check = async (val) => {
    setV(val)
    const x = num(val)
    if (!(Number.isInteger(x) && x >= 0)) { setChk(null); return }
    try { setChk((await api.get(`/master-deals/${m.code}/start-no/check`, { ...auth(), params: { no: x } })).data) } catch { setChk(null) }
  }
  if (!edit) {
    return (
      <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: '4px 8px', padding: '9px 12px', borderRadius: 12, background: 'var(--bg-subtle)', fontSize: 13 }}>
        <span style={{ width: 7, height: 7, borderRadius: 2, background: 'var(--income)', flex: '0 0 7px' }} />
        <span>Последний ДС по договору — № <b style={{ fontFamily: MONO }}>{shown}</b></span>
        {m.start_no == null && <span style={{ color: 'var(--text-muted)' }} title="Номер не задан вручную — взят последний известный по договору: выпущенные ДС, «ДС с» договора, номера других пакетов">· по договору</span>}
        <span style={{ color: 'var(--text-muted)' }}>· вид документа: <b style={{ color: fixed ? 'var(--text-primary)' : 'var(--warning-fg)' }}>{wordLabel(fixed)}</b></span>
        {!locked && <button type="button" onClick={() => setEdit(true)} style={{ marginLeft: 'auto', border: 0, background: 'none', color: 'var(--accent)', fontWeight: 700, cursor: 'pointer', fontFamily: UI }}>изменить</button>}
      </div>
    )
  }
  const blocked = busy || bad || v === '' || (chk && !chk.ok)
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8, padding: '10px 12px', borderRadius: 12, background: 'var(--warning-bg)', border: '1px solid var(--warning-border)' }}>
      <span style={{ fontSize: 12.5, color: 'var(--warning-text)', fontWeight: 700 }}>{shown == null ? 'Стартовый номер ДС не задан' : 'Последний ДС по договору'}</span>
      <span style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>Введите последний актуальный № по договору — ДС пакета пронумеруются от следующего.</span>
      <div style={{ display: 'flex', gap: 8 }}>
        <input value={v} onChange={e => check(e.target.value)} placeholder="№" disabled={locked}
          style={{ ...inp, width: 90, fontFamily: MONO, borderColor: bad || (chk && !chk.ok) ? 'var(--danger-border)' : undefined }} />
        <button type="button" disabled={blocked} onClick={async () => { if (await onSave(n, mayWord ? word : undefined)) setEdit(false) }} data-act="main" style={{ ...btn(true), opacity: blocked ? 0.5 : 1 }}>Сохранить</button>
        {shown != null && !!fixed && <button type="button" onClick={() => setEdit(false)} style={btn(false)}>Отмена</button>}
      </div>
      {chk && !chk.ok && (
        <span style={{ fontSize: 11.5, color: 'var(--danger-fg)' }}>{chk.text}{' '}
          <button type="button" onClick={() => check(String(chk.last))} style={{ border: 0, background: 'none', color: 'var(--accent)', cursor: 'pointer', fontWeight: 700 }}>Подставить № {chk.last}</button></span>
      )}
      {chk?.warn && <span style={{ fontSize: 11.5, color: 'var(--warning-text)' }}>{chk.warn}</span>}
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', paddingTop: 2 }}>
        <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>Вид документа по договору</span>
        <Segmented value={word} options={WORDS} onChange={setWord} disabled={!mayWord || locked}
                   title={mayWord ? 'Каким словом называются ДС по этому договору — в номере и тексте. Фиксируется в договоре'
                                  : 'Вид уже выбран — изменить может только администратор'} />
        {!fixed && <span style={{ fontSize: 11, color: 'var(--text-muted)' }}>выбирается один раз — дальше менять сможет только администратор</span>}
      </div>
    </div>
  )
}

function OrphanDs({ m, locked, busy, onTake }) {
  // ДС от расформированного пакета (03.12.2026, Д2): «взять документ» — если его сделки уже в этом пакете,
  // «взять номер» — если он не подписан (старый документ аннулируется, номер уходит нашему ДС).
  if (locked || !m.orphans || !m.orphans.length) return null
  return (
    <div style={{ marginTop: 10, display: 'flex', flexDirection: 'column', gap: 7, padding: '10px 12px', borderRadius: 12,
      background: 'var(--violet-tint)', border: '1px solid var(--violet-border)' }}>
      <span style={{ ...CAP, fontWeight: 700, color: 'var(--violet-fg)' }}>ДС от расформированного пакета</span>
      {m.orphans.map(o => (
        <div key={o.id} style={{ display: 'flex', gap: 8, alignItems: 'baseline', flexWrap: 'wrap', fontSize: 12.5 }}>
          <b style={{ fontFamily: MONO }}>№ {o.no}</b>
          <span style={{ color: 'var(--text-muted)' }}>
            {o.dissolved_master} · {o.signed ? 'подписан' : 'не подписан'}{o.deals && o.deals.length ? ` · ${o.deals.join(', ')}` : ''}
          </span>
          {o.attachable
            ? <button type="button" disabled={busy} onClick={() => onTake(o.id)}
                title="Документ вернётся в этот пакет: состав совпал, номер не меняется"
                style={{ ...btn(false), ...SMALL, marginLeft: 'auto' }}>Взять документ</button>
            : o.reusable
              ? <button type="button" disabled={busy} onClick={() => onTake(o.id)}
                  title="Старый ДС аннулируется, его номер получит ДС этого пакета"
                  style={{ ...btn(false), ...SMALL, marginLeft: 'auto' }}>Взять номер № {o.no}</button>
              : <span style={{ marginLeft: 'auto', color: 'var(--text-muted)' }}>подписан, сделки другие — взять нельзя</span>}
        </div>
      ))}
    </div>
  )
}

export default function LayoutPanel({ m, draft, preview, locked, busy, onDraft, onSave, onRevert, onStartNo, onTakePrev, onTakeDs }) {
  const tone = contrastTone(useThemeKey())
  const lay = preview || m.layout
  const changed = !sameSettings(draft, m.settings)
  const set = (patch) => onDraft({ ...draft, ...patch })
  const toggle = (k) => set({ [k]: !draft[k] })
  const diff = m.prev ? Object.keys(SETTING_LABEL).filter(k => m.prev.settings[k] !== draft[k]) : []
  const sumOk = Math.abs(lay.total_net - m.deals_total_net) < 0.05
  return (
    <div data-step-target="layout" style={{ ...CARD, padding: '16px 18px', position: 'sticky', top: 12 }}>
      <div style={{ ...CAP, marginBottom: 10 }}>Раскладка</div>
      {m.issued_ds ? (
        <Note tone="ok">ДС № {m.issued_ds.no} выпущен {fmtDateTimeShort(m.issued_ds.at)} — раскладка закреплена. Изменить — через отзыв ДС у юриста.</Note>
      ) : locked ? (
        <Note tone="ok">ДС пакета созданы — раскладка только для чтения. Править — «Вернуть в раскладку» внизу, пока ДС не подтверждены.</Note>
      ) : <><StartNo m={m} locked={locked} busy={busy} onSave={onStartNo} /><OrphanDs m={m} locked={locked} busy={busy} onTake={onTakeDs} /></>}
      {changed && !locked && (
        <div style={{ marginTop: 10, padding: '12px 14px', borderRadius: 12, background: 'var(--bg-tint)', border: '1px solid var(--accent-border)' }}>
          <b style={{ display: 'block', fontSize: 14, color: 'var(--accent-fg)' }}>Раскладка изменена</b>
          {!!m.saved && <span style={{ ...CAP, fontWeight: 600, color: 'var(--text-muted)' }}>сохранена {m.saved.by || ''} · {fmtDateTimeShort(m.saved.at)}</span>}
          <span style={{ display: 'flex', gap: 8, marginTop: 10 }}>
            <button type="button" onClick={onRevert} style={{ ...btn(false), ...SMALL }}>Вернуть</button>
            <button type="button" disabled={busy} onClick={onSave} style={{ ...btn(true), ...SMALL }}>Сохранить раскладку</button>
          </span>
        </div>
      )}
      <div style={{ pointerEvents: locked ? 'none' : 'auto', opacity: locked ? 0.5 : 1, marginTop: 6 }}>
        <Step n={1} title="Допы" hint={lay.has_paid_extras ? 'Как платные допы попадают в документы.' : 'Платных допов нет'}>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6, alignItems: 'flex-start' }}>
            <Chip on={draft.addons_mode === 'separate'} label="Допы отдельным ДС" disabled={!lay.has_paid_extras} onClick={() => set({ addons_mode: 'separate' })} />
            <Chip on={draft.addons_mode === 'together'} label="Всё одним ДС" disabled={!lay.has_paid_extras} onClick={() => set({ addons_mode: 'together' })} />
            <Chip on={draft.addons_mode === 'fold'} label="Включить в стоимость"
              disabled={!lay.has_paid_extras || !lay.addons_fold?.ok}
              title={!lay.has_paid_extras ? 'Платных допов нет' : (lay.addons_fold?.reason || '')}
              onClick={() => set({ addons_mode: 'fold' })} />
          </div>
          {draft.addons_mode === 'fold' && (
            <Note tone="info" style={{ marginTop: 8 }}>Допы включены в стоимость базовой услуги: цена по договору не меняется, объём завышен расчётно; доп-услуга в документе и основании не видна.</Note>
          )}
        </Step>
        <Step n={2} title="Бонусные допы" hint="Допы со стоимостью 0.">
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            <Chip on={draft.bonus_addons === 'zero'} label="строкой с нулём" onClick={() => set({ bonus_addons: 'zero' })} />
            <Chip on={draft.bonus_addons === 'hide'} label="не включать" onClick={() => set({ bonus_addons: 'hide' })} />
          </div>
        </Step>
        <Step n={3} title="Строки ДС группировать по" hint="Ничего не отмечено — одна группа на ДС.">
          <div style={{ display: 'flex', gap: 6 }}>
            <Chip on={draft.ds_by_brand} label="Бренд" onClick={() => toggle('ds_by_brand')} />
            <Chip on={draft.ds_by_service} label="Услуга" onClick={() => toggle('ds_by_service')} />
          </div>
        </Step>
        <Step n={4} title="Закрывающие делить по" hint="Комплект = счёт + УПД + отчёт. Ничего не отмечено — один комплект на ДС.">
          <div style={{ display: 'flex', gap: 6 }}>
            <Chip on={draft.upd_by_brand} label="Бренд" onClick={() => toggle('upd_by_brand')} />
            <Chip on={draft.upd_by_service} label="Услуга" onClick={() => toggle('upd_by_service')} />
          </div>
        </Step>
      </div>

      {/* NAVY: итог раскладки — контрастный блок, как полоса стадий (README §2) */}
      <div data-tone={tone} style={{ marginTop: 6, padding: '12px 14px', borderRadius: 12, background: tone ? 'var(--bg-card)' : 'var(--bg-tint)',
        border: `1px solid ${tone ? 'var(--border-card)' : 'var(--accent-border)'}` }}>
        <span style={CAP}>Получится</span>
        <div style={{ display: 'flex', gap: 22, marginTop: 6 }}>
          <span><b style={{ fontFamily: MONO, fontSize: 24, color: 'var(--accent-fg)' }}>{lay.ds.length}</b><span style={{ display: 'block', fontSize: 11.5, color: 'var(--text-muted)' }}>ДС</span></span>
          {!m.issue?.start?.phase && <span><b style={{ fontFamily: MONO, fontSize: 24, color: 'var(--accent-fg)' }}>{lay.upd_count}</b>
            <span style={{ display: 'block', fontSize: 11.5, color: 'var(--text-muted)' }}>{plural(lay.upd_count, ['комплект', 'комплекта', 'комплектов'])} закрывающих</span></span>}
        </div>
        <div style={{ fontSize: 12.5, marginTop: 8 }}>Пакет <b style={{ fontFamily: MONO }}>{rub2(lay.total_net)}</b> до НДС</div>
        <div style={{ fontSize: 12, marginTop: 4, color: sumOk ? 'var(--income-fg)' : 'var(--danger-fg)' }}>
          {sumOk ? '= сумме сделок к закрытию' : `не сходится с суммой сделок ${rub2(m.deals_total_net)}`}</div>
      </div>
      {/* для сведения (владелец 11.11.2026): скидка СК в счёт — в цене единицы строк размещения, отдельной строки в ДС нет */}
      {lay.sk_in_invoice?.length > 0 && (
        <Note tone="info" style={{ marginTop: 10 }}>Документы со скидкой в счёт: {lay.sk_in_invoice.map(x => `${x.deal} — ${pctComma(x.pct)}`).join(', ')}.
          Скидка уже в цене единицы размещения — отдельной строки в ДС и УПД нет.</Note>
      )}

      {m.prev && (
        <div style={{ marginTop: 12, padding: '12px 14px', borderRadius: 12, background: diff.length ? 'var(--warning-bg)' : 'var(--income-tint)',
          border: `1px solid ${diff.length ? 'var(--warning-border)' : 'var(--income-border)'}` }}>
          <div style={{ display: 'flex', alignItems: 'baseline', gap: 8 }}>
            <b style={{ fontSize: 13, color: diff.length ? 'var(--warning-text)' : 'var(--income-fg)' }}>В {m.prev.period} закрывали так</b>
            <Link href={`/accounts/master/${m.prev.code}`} style={{ marginLeft: 'auto', fontFamily: MONO, fontSize: 12, color: 'var(--accent)' }}>{m.prev.code}</Link>
          </div>
          <div style={{ fontFamily: MONO, fontSize: 12.5, margin: '4px 0' }}>{m.prev.ds} ДС · {m.prev.kits} {plural(m.prev.kits, ['комплект', 'комплекта', 'комплектов'])}</div>
          {diff.length ? (
            <>
              <div style={{ fontSize: 12, color: 'var(--warning-text)' }}>раскладка отличается — {diff.length} {plural(diff.length, ['настройка', 'настройки', 'настроек'])}</div>
              {diff.map(k => (
                <div key={k} style={{ display: 'flex', gap: 6, fontSize: 11.5, marginTop: 3 }}>
                  <span style={{ color: 'var(--text-muted)' }}>{SETTING_LABEL[k][0]}</span>
                  <span style={{ marginLeft: 'auto', color: 'var(--text-faint)' }}>{SETTING_LABEL[k][1](m.prev.settings[k])}</span>→<b>{SETTING_LABEL[k][1](draft[k])}</b>
                </div>
              ))}
              {!locked && <button type="button" onClick={onTakePrev} style={{ ...btn(false), marginTop: 8, color: 'var(--accent)' }}>Взять раскладку {m.prev.code}</button>}
            </>
          ) : <div style={{ fontSize: 12, color: 'var(--income-fg)' }}>раскладка совпадает</div>}
        </div>
      )}
    </div>
  )
}

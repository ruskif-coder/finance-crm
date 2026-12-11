// «Настройки → Банки и счета» (владелец 09.12.2026, макет docs/design_handoff_bank_accounts_navy.zip):
// один банк — несколько счетов; остатки, реквизиты, цвет банка и архив счетов.
import { useCallback, useEffect, useMemo, useState } from 'react'
import Head from 'next/head'
import { useRouter } from 'next/router'
import Link from 'next/link'
import Navbar, { can } from '@/components/Navbar'
import SettingsTabs, { settingsSectionAllowed } from '@/components/SettingsTabs'
import { MONO, UI, card, inp, sel, primaryBtn, btn, Modal } from '@/components/salesTableKit'
import api, { auth } from '@/lib/http'
import { getPermissions, isAdmin } from '@/lib/auth'
import { firstAllowedHref } from '@/lib/nav'
import { grp0 as money } from '@/lib/salesFormat'
import { detailText } from '@/lib/loadError'
import { plural } from '@/lib/publisherRecon.mjs'
import useRefreshOnReturn from '@/lib/useRefreshOnReturn'
import { useDialogs } from '@/components/dialogs'

const PALETTE = [
  ['Красный', '#E8453F'], ['Бирюзовый', '#2FB8A8'], ['Стальной', '#8B93A6'], ['Фиолетовый', '#8B7BE8'],
  ['Синий', '#4F6CE6'], ['Зелёный', '#2F8C74'], ['Оранжевый', '#E89020'], ['Графит', '#2D3E50'],
]
const CURRENCIES = ['RUB', 'USD', 'EUR', 'CNY']
const CHIP = { display: 'inline-flex', alignItems: 'center', gap: 5, height: 22, padding: '0 8px', borderRadius: 7,
  fontFamily: MONO, fontSize: 9, fontWeight: 600, letterSpacing: '.06em', textTransform: 'uppercase' }
const accountType = (a) => (a.kind === 'cash' ? 'Наличный' : 'Расчётный')
const accountAmount = (v, currency) => `${money(v)} ${currency === 'RUB' ? '₽' : (currency || 'RUB')}`
const bankCurrency = (b) => (b.totals?.balance?.RUB != null ? 'RUB' : (Object.keys(b.totals?.balance || {})[0] || 'RUB'))
const bankValue = (b, field) => (b.totals?.[field]?.[bankCurrency(b)] ?? b[field] ?? 0)
const FIELD_CAP = { fontFamily: MONO, fontSize: 9.5, letterSpacing: '.07em', textTransform: 'uppercase', color: 'var(--text-muted)', fontWeight: 700 }
const CARD = { ...card, borderRadius: 16 }

const emptyAccount = (bank) => ({
  name: bank?.kind === 'cash' ? 'Наличные' : 'Основной расчётный', kind: bank?.kind === 'cash' ? 'cash' : 'calc',
  currency: 'RUB', own_company_id: '', opening_balance: 0, rs: '', bik: '', bank_full_name: '', bank_city: '',
  ks: '', comment: '', is_primary: false, export_payments: bank?.kind !== 'cash', is_active: true, sort_order: 100,
})

function Field({ label, hint, children, full }) {
  return (
    <label style={{ display: 'flex', flexDirection: 'column', gap: 5, minWidth: 0, gridColumn: full ? '1 / -1' : undefined }}>
      <span style={FIELD_CAP}>{label}</span>{children}
      {hint && <span style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>{hint}</span>}
    </label>
  )
}

function Seg({ value, options, onChange, disabled }) {
  return (
    <div style={{ display: 'flex', gap: 3, padding: 3, background: 'var(--bg-subtle)', border: '1px solid var(--border-card)', borderRadius: 10 }}>
      {options.map(([key, label]) => {
        const on = value === key
        return <button key={key} type="button" disabled={disabled} onClick={() => onChange(key)}
          style={{ flex: 1, height: 30, border: 'none', borderRadius: 7, cursor: disabled ? 'default' : 'pointer',
            background: on ? 'var(--accent-tint)' : 'transparent', color: on ? 'var(--accent-fg)' : 'var(--text-secondary)',
            fontSize: 12, fontWeight: on ? 700 : 600, fontFamily: UI }}>{label}</button>
      })}
    </div>
  )
}

function Tone({ color }) {
  return <span style={{ width: 9, height: 9, borderRadius: 3, background: color || 'var(--text-faint)', flex: '0 0 auto' }} />
}

function AccountCard({ a, onEdit, onToggle }) {
  const active = a.is_active !== false
  const amount = accountAmount(a.balance, a.currency)
  return (
    <div style={{ display: 'grid', gridTemplateColumns: '48px minmax(0,1fr) 190px auto', gap: 16, alignItems: 'center',
      padding: 16, border: '1px solid var(--border-card)', borderRadius: 16, background: 'var(--bg-card)', boxShadow: 'var(--shadow-card)',
      opacity: active ? 1 : .68 }}>
      <span style={{ width: 48, height: 48, display: 'grid', placeItems: 'center', borderRadius: 13,
        color: 'var(--attn-fg)', background: 'var(--attn-tint)', border: '1px solid var(--attn-border)' }}>
        <svg width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <rect x="2.5" y="5" width="15" height="10" rx="2" /><path d="M2.5 8h15M6 12.5h3" />
        </svg>
      </span>
      <div style={{ minWidth: 0 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 7, flexWrap: 'wrap' }}>
          <span style={{ fontSize: 14, fontWeight: 800 }}>{a.name}</span>
          <span style={{ ...CHIP, background: active ? 'var(--money-tint)' : 'var(--bg-subtle)', color: active ? 'var(--money-fg)' : 'var(--text-muted)',
            border: `1px solid ${active ? 'var(--money-border)' : 'var(--border-card)'}` }}>{active ? 'Активен' : 'Архив'}</span>
          {a.is_primary && <span style={{ ...CHIP, background: 'var(--bg-subtle)', color: 'var(--text-muted)', border: '1px solid var(--border-card)' }}>Основной</span>}
          <span style={{ ...CHIP, background: 'var(--bg-subtle)', color: 'var(--text-muted)', border: '1px solid var(--border-card)' }}>{a.currency}</span>
        </div>
        <div style={{ marginTop: 6, display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap', color: 'var(--text-muted)', fontSize: 11 }}>
          <span>{accountType(a)}</span>
          {a.kind !== 'cash' && <>
            <span style={{ fontFamily: MONO, color: 'var(--text-secondary)', fontSize: 10.5 }}>Р/С {a.rs || '—'}</span>
            <span style={{ fontFamily: MONO, color: 'var(--text-secondary)', fontSize: 10.5 }}>БИК {a.bik || '—'}</span>
          </>}
        </div>
        {a.comment && <div style={{ marginTop: 8, color: 'var(--text-muted)', fontSize: 12, maxWidth: 680 }}>{a.comment}</div>}
        {a.own_company_name && <div style={{ ...CHIP, height: 24, marginTop: 9, padding: '0 9px', borderRadius: 8, background: 'var(--bg-subtle)',
          color: 'var(--text-secondary)', border: '1px solid var(--border-card)', fontSize: 11, fontWeight: 700, letterSpacing: 0, textTransform: 'none' }}>
          {a.own_company_name}{a.own_company_inn ? ` · ИНН ${a.own_company_inn}` : ''}</div>}
      </div>
      <div style={{ textAlign: 'right' }}>
        <div style={{ ...FIELD_CAP, fontSize: 8.5 }}>Текущий остаток</div>
        <strong style={{ display: 'block', marginTop: 6, fontFamily: MONO, fontSize: 18, letterSpacing: '-.02em', color: amount.startsWith('-') ? 'var(--danger-fg)' : 'var(--money-fg)' }}>{amount}</strong>
      </div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 7, minWidth: 160 }}>
        <button type="button" onClick={() => onEdit(a)} style={{ ...btn(false), height: 34, fontSize: 11, width: '100%', gap: 7 }}>
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M12 20h9" /><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z" />
          </svg>Редактировать
        </button>
        <button type="button" onClick={() => onToggle(a)} style={{ ...btn(false), height: 34, fontSize: 11, width: '100%' }}>{active ? 'В архив' : 'Вернуть'}</button>
      </div>
    </div>
  )
}

function BankModal({ bank, onClose, onSaved }) {
  const [f, setF] = useState({ name: bank?.name || '', kind: bank?.kind || 'bank', color: bank?.color || PALETTE[4][1] })
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const set = (k) => (e) => setF((x) => ({ ...x, [k]: e.target.value }))
  const save = async () => {
    setBusy(true); setErr('')
    try {
      const body = { name: f.name.trim(), kind: f.kind, color: f.color }
      const res = bank ? await api.patch(`/banks/${bank.id}`, body, auth()) : await api.post('/banks', body, auth())
      onSaved(res.data)
    } catch (e) { setErr(detailText(e, 'Не удалось сохранить банк')) } finally { setBusy(false) }
  }
  return (
    <Modal title={bank ? 'Изменить банк' : 'Новый банк'} width={520} onClose={() => !busy && onClose()}
      footer={<div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end', width: '100%' }}>
        <button type="button" style={btn(false)} onClick={onClose} disabled={busy}>Отмена</button>
        <button type="button" style={primaryBtn} onClick={save} disabled={busy || !f.name.trim()}>{busy ? '…' : 'Сохранить банк'}</button>
      </div>}>
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 14, padding: '4px 0 8px' }}>
        <Field label="Название банка" full>
          <input value={f.name} onChange={set('name')} autoFocus style={{ ...inp, width: '100%' }} placeholder="например, Т-Банк" />
        </Field>
        <Field label="Тип" full>
          <Seg value={f.kind} onChange={(v) => setF((x) => ({ ...x, kind: v }))} options={[['bank', 'Банк'], ['cash', 'Наличные']]}
            disabled={!!bank && (bank.accounts || []).length > 0} />
        </Field>
        <div style={{ gridColumn: '1 / -1' }}>
          <span style={FIELD_CAP}>Цвет банка в системе</span>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4,1fr)', gap: 8, marginTop: 8 }}>
            {PALETTE.map(([name, value]) => (
              <button key={value} type="button" onClick={() => setF((x) => ({ ...x, color: value }))}
                style={{ height: 40, display: 'inline-flex', alignItems: 'center', gap: 8, padding: '0 10px', borderRadius: 10, cursor: 'pointer',
                  background: 'var(--bg-card)', border: `1px solid ${f.color === value ? value : 'var(--border-card)'}`,
                  color: 'var(--text-secondary)', fontSize: 12, fontFamily: UI, fontWeight: 600 }}>
                <span style={{ width: 18, height: 18, borderRadius: 6, background: value }} />{name}
              </button>
            ))}
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 9, fontSize: 12, color: 'var(--text-muted)' }}>
            <input type="color" value={f.color} onChange={set('color')} style={{ width: 34, height: 28, border: '1px solid var(--border-card)', borderRadius: 7, background: 'var(--bg-card)' }} />
            свой цвет <span style={{ fontFamily: MONO }}>{f.color}</span>
          </div>
        </div>
        {err && <div style={{ gridColumn: '1 / -1', fontSize: 12, color: 'var(--danger-fg)' }}>{err}</div>}
      </div>
    </Modal>
  )
}

function AccountDrawer({ bank, account, onClose, onSaved }) {
  const [f, setF] = useState({ ...emptyAccount(bank), ...(account || {}),
    own_company_id: account?.own_company_id ?? '', opening_balance: account?.opening_balance ?? 0 })
  const [own, setOwn] = useState([])
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const cash = f.kind === 'cash'
  useEffect(() => {
    api.get('/counterparties/own', auth()).then((r) => setOwn(r.data))
      .catch((e) => setErr(detailText(e, 'Юрлица не загрузились')))
  }, [])
  const set = (k) => (e) => setF((x) => ({ ...x, [k]: e.target.value }))
  const save = async () => {
    setBusy(true); setErr('')
    const body = { ...f, own_company_id: f.own_company_id ? Number(f.own_company_id) : null, opening_balance: Number(f.opening_balance) || 0 }
    try {
      const res = account
        ? await api.patch(`/banks/accounts/${account.id}`, body, auth())
        : await api.post(`/banks/${bank.id}/accounts`, body, auth())
      onSaved(res.data)
    } catch (e) { setErr(detailText(e, 'Не удалось сохранить счёт')) } finally { setBusy(false) }
  }
  return (
    <div style={{ position: 'fixed', inset: 0, zIndex: 80, background: 'var(--scrim)', display: 'flex', justifyContent: 'flex-end' }} data-overlay>
      <aside role="dialog" aria-modal="true" style={{ width: 560, maxWidth: '100vw', height: '100%', background: 'var(--bg-card)', borderLeft: '1px solid var(--border-card)',
        display: 'flex', flexDirection: 'column', boxShadow: 'var(--shadow-card)' }}>
        <div style={{ padding: '18px 22px 14px', borderBottom: '1px solid var(--border-card)', display: 'flex', gap: 12, alignItems: 'flex-start' }}>
          <div style={{ flex: 1 }}>
            <div style={{ fontSize: 18, fontWeight: 800 }}>{account ? 'Редактирование счёта' : 'Новый счёт'}</div>
            <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 3 }}>{bank.name} · {cash ? 'наличный' : 'расчётный'} счёт</div>
          </div>
          <button type="button" onClick={onClose} disabled={busy} style={{ ...btn(false), width: 32, height: 32, padding: 0 }}>✕</button>
        </div>
        <div style={{ flex: 1, overflowY: 'auto', padding: '16px 22px 20px', display: 'flex', flexDirection: 'column', gap: 14 }}>
          {err && <div style={{ padding: '9px 11px', borderRadius: 9, background: 'var(--danger-tint)', color: 'var(--danger-fg)', fontSize: 12.5 }}>{err}</div>}
          <div style={{ ...CARD, padding: 14 }}>
            <div style={{ fontSize: 13, fontWeight: 800, marginBottom: 10 }}>Основное</div>
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
              <Field label="Название счёта" full><input value={f.name} onChange={set('name')} style={{ ...inp, width: '100%' }} /></Field>
              <Field label="Тип счёта"><Seg value={f.kind} onChange={(v) => setF((x) => ({ ...x, kind: v, ...(v === 'cash' ? { rs: '', bik: '', ks: '', export_payments: false } : {}) }))}
                options={[['calc', 'Расчётный'], ['cash', 'Наличный']]} disabled={bank.kind === 'cash'} /></Field>
              <Field label="Валюта"><Seg value={f.currency} onChange={(v) => setF((x) => ({ ...x, currency: v }))}
                options={CURRENCIES.map((c) => [c, c])} /></Field>
              <Field label="Стартовый остаток"><input type="number" step="0.01" value={f.opening_balance} onChange={set('opening_balance')} style={{ ...inp, width: '100%', textAlign: 'right' }} /></Field>
              <Field label="Юрлицо"><select value={f.own_company_id} onChange={set('own_company_id')} style={{ ...sel, width: '100%' }}>
                <option value="">— не привязано —</option>{own.map((c) => <option key={c.id} value={c.id}>{c.name}{c.inn ? ` · ИНН ${c.inn}` : ''}</option>)}
              </select></Field>
            </div>
          </div>
          <div style={{ ...CARD, padding: 14, opacity: cash ? .55 : 1 }}>
            <div style={{ fontSize: 13, fontWeight: 800, marginBottom: 10 }}>Реквизиты</div>
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
              <Field label="Расчётный счёт"><input value={f.rs || ''} onChange={set('rs')} disabled={cash} maxLength={20} inputMode="numeric" style={{ ...inp, width: '100%', fontFamily: MONO }} /></Field>
              <Field label="БИК"><input value={f.bik || ''} onChange={set('bik')} disabled={cash} maxLength={9} inputMode="numeric" style={{ ...inp, width: '100%', fontFamily: MONO }} /></Field>
              <Field label="Полное наименование банка" full><input value={f.bank_full_name || ''} onChange={set('bank_full_name')} disabled={cash} style={{ ...inp, width: '100%' }} /></Field>
              <Field label="Город банка"><input value={f.bank_city || ''} onChange={set('bank_city')} disabled={cash} style={{ ...inp, width: '100%' }} /></Field>
              <Field label="Корреспондентский счёт"><input value={f.ks || ''} onChange={set('ks')} disabled={cash} maxLength={20} inputMode="numeric" style={{ ...inp, width: '100%', fontFamily: MONO }} /></Field>
            </div>
          </div>
          <div style={{ ...CARD, padding: 14, display: 'flex', flexDirection: 'column', gap: 9 }}>
            <div style={{ fontSize: 13, fontWeight: 800 }}>Настройки и комментарий</div>
            {[['is_primary', 'Основной счёт банка', 'Выбирается по умолчанию в операциях и отчётах.'],
              ['export_payments', 'Использовать для выгрузки платёжек', 'Реквизиты будут доступны при формировании платёжных поручений.'],
              ['is_active', 'Счёт активен', 'Неактивный счёт остаётся в истории, но не предлагается для новых операций.']].map(([k, t, hint]) => (
              <label key={k} style={{ display: 'flex', gap: 9, alignItems: 'flex-start', padding: '8px 9px', borderRadius: 9, background: 'var(--bg-subtle)' }}>
                <input type="checkbox" checked={!!f[k]} disabled={cash && k === 'export_payments'} onChange={(e) => setF((x) => ({ ...x, [k]: e.target.checked }))} style={{ marginTop: 2 }} />
                <span><span style={{ fontSize: 12.5, fontWeight: 700 }}>{t}</span><span style={{ display: 'block', fontSize: 11.5, color: 'var(--text-muted)', marginTop: 2 }}>{hint}</span></span>
              </label>
            ))}
            <Field label="Комментарий"><textarea value={f.comment || ''} onChange={set('comment')} rows={3} style={{ ...inp, width: '100%', resize: 'vertical', fontFamily: UI }} /></Field>
          </div>
        </div>
        <div style={{ padding: '14px 22px', borderTop: '1px solid var(--border-card)', display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
          <button type="button" style={btn(false)} onClick={onClose} disabled={busy}>Отмена</button>
          <button type="button" style={primaryBtn} onClick={save} disabled={busy || !f.name.trim()}>{busy ? '…' : 'Сохранить счёт'}</button>
        </div>
      </aside>
    </div>
  )
}

export default function BanksAndAccounts() {
  const router = useRouter()
  const { alert } = useDialogs()
  const [banks, setBanks] = useState([])
  const [selected, setSelected] = useState(null)
  const [loading, setLoading] = useState(true)
  const [err, setErr] = useState('')
  const [perm, setPerm] = useState(false)
  const [bankModal, setBankModal] = useState(null)       // null | {} | bank
  const [drawer, setDrawer] = useState(null)             // null | { account? }
  const [toast, setToast] = useState('')

  const load = useCallback(async () => {
    setErr('')
    try {
      const r = await api.get('/banks', auth())
      setBanks(r.data.banks)
      setSelected((cur) => cur != null && r.data.banks.some((b) => b.id === cur) ? cur : (r.data.banks[0]?.id ?? null))
    } catch (e) {
      if (e.response?.status === 401) router.push('/login')
      else setErr(detailText(e, 'Банки не загрузились'))
    } finally { setLoading(false) }
  }, [router])

  useEffect(() => {
    if (typeof window === 'undefined') return
    if (!localStorage.getItem('token')) { router.push('/login'); return }
    if (!settingsSectionAllowed('balances')) { router.push(firstAllowedHref(getPermissions(), isAdmin())); return }
    setPerm(can(getPermissions(), 'settings_balances', 'edit'))
    load()
  }, [load, router])

  const bank = useMemo(() => banks.find((b) => b.id === selected) || null, [banks, selected])
  useRefreshOnReturn(load, { enabled: !bankModal && !drawer })
  const total = useMemo(() => banks.reduce((s, b) => s + (b.totals?.balance?.RUB ?? b.balance ?? 0), 0), [banks])
  const foreignTotals = useMemo(() => {
    const out = {}
    for (const b of banks) for (const [cur, v] of Object.entries(b.totals?.balance || {})) {
      if (cur !== 'RUB') out[cur] = (out[cur] || 0) + v
    }
    return out
  }, [banks])
  const flash = (text) => { setToast(text); setTimeout(() => setToast(''), 2200) }
  const saved = () => { setBankModal(null); setDrawer(null); load(); flash('Сохранено') }

  const toggleAccount = async (a) => {
    try {
      await api.patch(`/banks/accounts/${a.id}`, { is_active: !a.is_active }, auth())
      saved()
    } catch (e) { alert(detailText(e, 'Не удалось изменить счёт')) }
  }

  return (
    <>
      <Head><title>Банки и счета · Настройки | SIMB-AD ERP</title></Head>
      <Navbar active="settings" />
      <div style={{ padding: '20px 26px 50px', background: 'var(--bg-canvas)', minHeight: '100vh', fontFamily: UI }}>
        <SettingsTabs active="balances" />
        <div style={{ maxWidth: 1600, margin: '0 auto' }}>
          <div style={{ display: 'flex', alignItems: 'flex-end', justifyContent: 'space-between', gap: 20, margin: '10px 0 16px', flexWrap: 'wrap' }}>
            <div>
              <div style={{ ...FIELD_CAP, marginBottom: 5 }}>Настройки · деньги</div>
              <h1 style={{ margin: 0, fontSize: 28, fontWeight: 800, letterSpacing: '-.03em' }}>Банки и счета</h1>
              <div style={{ fontSize: 13, color: 'var(--text-muted)', marginTop: 5 }}>Управление банковскими группами, счетами, реквизитами и цветами, которые используются в деньгах, графиках и фильтрах.</div>
            </div>
            <div style={{ ...CARD, padding: '13px 18px', minWidth: 290 }}>
              <div style={{ ...FIELD_CAP }}>Общий остаток по всем счетам</div>
              <div style={{ fontFamily: MONO, fontSize: 26, fontWeight: 800, color: total < 0 ? 'var(--danger-fg)' : 'var(--text-primary)', marginTop: 4 }}>{accountAmount(total, 'RUB')}</div>
              <div style={{ fontSize: 11.5, color: 'var(--text-muted)', marginTop: 3 }}>Стартовый остаток + поступления − списания · только оплаченные</div>
              {Object.keys(foreignTotals).length > 0 && <div style={{ fontFamily: MONO, fontSize: 11, color: 'var(--text-muted)', marginTop: 4 }}>
                {Object.entries(foreignTotals).map(([cur, v]) => accountAmount(v, cur)).join(' · ')}
              </div>}
            </div>
          </div>

          {err && <div style={{ ...CARD, padding: 16, color: 'var(--danger-fg)', fontSize: 13, marginBottom: 12 }}>{err}</div>}
          {loading ? <div style={{ ...CARD, padding: 40, textAlign: 'center', color: 'var(--text-muted)' }}>Загрузка…</div> : (
            <div style={{ display: 'grid', gridTemplateColumns: 'minmax(280px, 360px) minmax(0, 1fr)', gap: 16, alignItems: 'start' }}>
              <aside style={{ ...CARD, padding: 12, position: 'sticky', top: 16 }}>
                <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', padding: '4px 6px 10px' }}>
                  <span style={{ fontSize: 15, fontWeight: 800 }}>Банки</span><span style={{ fontFamily: MONO, fontSize: 10.5, color: 'var(--text-faint)' }}>{banks.length} {plural(banks.length, 'банк', 'банка', 'банков')}</span>
                </div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 5, maxHeight: '58vh', overflowY: 'auto' }}>
                  {banks.map((b) => {
                    const on = b.id === selected
                    const active = (b.accounts || []).filter((a) => a.is_active).length
                    return <button key={b.id} type="button" onClick={() => setSelected(b.id)}
                      style={{ textAlign: 'left', display: 'flex', gap: 10, alignItems: 'center', padding: '10px 11px', borderRadius: 11, cursor: 'pointer',
                        background: on ? 'var(--bg-subtle)' : 'transparent', border: `1px solid ${on ? 'var(--border-hover)' : 'transparent'}`, fontFamily: UI }}>
                      <span style={{ width: 4, height: 30, borderRadius: 3, background: b.color, flex: '0 0 auto' }} />
                      <span style={{ flex: 1, minWidth: 0 }}>
                        <span style={{ display: 'block', fontSize: 13.5, fontWeight: 800, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{b.name}</span>
                        <span style={{ display: 'block', fontSize: 11, color: 'var(--text-muted)', marginTop: 2 }}>{active} {plural(active, 'счёт', 'счёта', 'счетов')} · {PALETTE.find((x) => x[1].toLowerCase() === String(b.color).toLowerCase())?.[0] || 'свой цвет'}</span>
                      </span>
                      <span style={{ fontFamily: MONO, fontSize: 12, fontWeight: 700, color: bankValue(b, 'balance') < 0 ? 'var(--danger-fg)' : 'var(--text-primary)' }}>{accountAmount(bankValue(b, 'balance'), bankCurrency(b))}</span>
                    </button>
                  })}
                </div>
                {perm && <button type="button" onClick={() => setBankModal({})} style={{ ...btn(false), width: '100%', height: 38, marginTop: 10, border: '1px dashed var(--accent-border)', color: 'var(--accent-fg)' }}>+ Новый банк</button>}
              </aside>

              {!bank ? <div style={{ ...CARD, padding: 40, textAlign: 'center', color: 'var(--text-muted)' }}>Выберите банк слева</div> : (
                <section style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
                  <div style={{ ...CARD, padding: '18px 20px', borderLeft: `4px solid ${bank.color}` }}>
                    <div style={{ display: 'flex', alignItems: 'flex-start', gap: 14, flexWrap: 'wrap' }}>
                      <span style={{ width: 52, height: 52, display: 'inline-flex', alignItems: 'center', justifyContent: 'center', borderRadius: 14, background: 'var(--bg-subtle)', color: bank.color, fontSize: 23 }}>▤</span>
                      <div style={{ flex: 1, minWidth: 200 }}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                          <span style={{ fontSize: 22, fontWeight: 800 }}>{bank.name}</span>
                          <span style={{ ...CHIP, background: 'var(--money-tint)', color: 'var(--money-fg)', border: '1px solid var(--money-border)' }}>{bank.is_active ? 'Активен' : 'Архив'}</span>
                        </div>
                        <div style={{ fontSize: 12.5, color: 'var(--text-muted)', marginTop: 4 }}>{bank.accounts.filter((a) => a.is_active).length} активных {plural(bank.accounts.filter((a) => a.is_active).length, 'счёт', 'счёта', 'счетов')} · цвет и счета используются в операциях и отчётах</div>
                      </div>
                      <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                        {perm && <button type="button" onClick={() => setBankModal(bank)} style={{ ...btn(false), height: 38, gap: 8 }}>
                          <span style={{ width: 16, height: 16, borderRadius: 5, background: bank.color, boxShadow: 'inset 0 0 0 1px rgba(16,24,32,.08)' }} />
                          {PALETTE.find((x) => x[1].toLowerCase() === String(bank.color).toLowerCase())?.[0] || 'Свой цвет'}
                        </button>}
                        {perm && <button type="button" onClick={() => setBankModal(bank)} style={{ ...btn(false), height: 36 }}>Изменить банк</button>}
                        {perm && <button type="button" onClick={() => setDrawer({ account: null })} style={{ ...primaryBtn, height: 36 }}>+ Добавить счёт</button>}
                      </div>
                    </div>
                    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, minmax(120px,1fr))', gap: 1, marginTop: 18, borderTop: '1px solid var(--border-inner)', paddingTop: 14 }}>
                      {[['Текущий остаток', bankValue(bank, 'balance'), 'var(--text-primary)'], ['Стартовый остаток', bankValue(bank, 'opening_balance'), 'var(--text-secondary)'],
                        ['Поступило', bankValue(bank, 'income'), 'var(--income)'], ['Списано', bankValue(bank, 'expense'), 'var(--danger)']].map(([l, v, c]) => (
                        <div key={l} style={{ padding: '0 14px', borderLeft: l === 'Текущий остаток' ? 'none' : '1px solid var(--border-inner)' }}>
                          <div style={{ ...FIELD_CAP }}>{l}</div><div style={{ fontFamily: MONO, fontSize: 20, fontWeight: 800, color: c, marginTop: 5 }}>{accountAmount(v, bankCurrency(bank))}</div>
                        </div>
                      ))}
                    </div>
                    {!!(bank.credit_lines || []).length && (
                      <div style={{ marginTop: 14, padding: '12px 14px', border: '1px solid var(--warning-border)', background: 'var(--warning-tint)', borderRadius: 12 }}>
                        <div style={{ display: 'flex', alignItems: 'baseline', gap: 8, flexWrap: 'wrap' }}>
                          <span style={{ ...FIELD_CAP, color: 'var(--warning-fg)' }}>Кредитная линия</span>
                          <Link href="/finance/operations?tab=credit" style={{ marginLeft: 'auto', fontSize: 12, fontWeight: 700, color: 'var(--accent-fg)' }}>Все кредиты →</Link>
                        </div>
                        {(bank.credit_lines || []).map((c) => (
                          <div key={c.id} style={{ display: 'flex', gap: 16, flexWrap: 'wrap', marginTop: 7, fontSize: 12.5 }}>
                            <span>лимит <b style={{ fontFamily: MONO }}>{accountAmount(c.limit_amount, 'RUB')}</b></span>
                            <span>выбрано <b style={{ fontFamily: MONO, color: 'var(--warning-fg)' }}>{accountAmount(c.used_amount, 'RUB')}</b></span>
                            <span>свободно <b style={{ fontFamily: MONO, color: c.free < 0 ? 'var(--danger-fg)' : 'var(--accent-fg)' }}>{accountAmount(c.free, 'RUB')}</b></span>
                          </div>
                        ))}
                        <div style={{ marginTop: 6, fontSize: 11.5, color: 'var(--text-muted)' }}>Кредит не входит в остаток счёта: остаток — это деньги, кредит — отдельная линия.
                          {' '}Справочно с учётом выбранного кредита: <b style={{ fontFamily: MONO, color: 'var(--text-secondary)' }}>{accountAmount(bankValue(bank, 'balance') + (bank.credit_lines || []).reduce((s, c) => s + (c.used_amount || 0), 0), 'RUB')}</b>.
                        </div>
                      </div>
                    )}
                  </div>
                  <div style={{ display: 'flex', alignItems: 'baseline', gap: 10 }}>
                    <span style={{ fontSize: 16, fontWeight: 800 }}>Счета</span>
                    <span style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>Реквизиты, валюта и комментарии</span>
                    <span style={{ marginLeft: 'auto', fontFamily: MONO, fontSize: 10.5, color: 'var(--text-faint)' }}>
                      {bank.accounts.filter((a) => a.is_active).length} активных · {bank.accounts.length} всего</span>
                  </div>
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 9 }}>
                    {bank.accounts.map((a) => <AccountCard key={a.id} a={a} onEdit={(x) => setDrawer({ account: x })} onToggle={toggleAccount} />)}
                    {!bank.accounts.length && <div style={{ ...CARD, padding: 30, textAlign: 'center', color: 'var(--text-muted)', fontSize: 13 }}>У банка пока нет счетов — добавьте первый.</div>}
                  </div>
                </section>
              )}
            </div>
          )}
        </div>
      </div>
      {bankModal && <BankModal bank={bankModal.id ? bankModal : null} onClose={() => setBankModal(null)} onSaved={saved} />}
      {drawer && bank && <AccountDrawer bank={bank} account={drawer.account} onClose={() => setDrawer(null)} onSaved={saved} />}
      {toast && <div style={{ position: 'fixed', right: 24, bottom: 24, zIndex: 100, padding: '10px 14px', borderRadius: 10, background: 'var(--text-primary)', color: 'var(--bg-card)', fontSize: 13, boxShadow: 'var(--shadow-card)' }}>{toast}</div>}
    </>
  )
}

/**
 * Полоса «что сделать сейчас» (хендофф реестра v3, 12.11.2026) — первая в блоке «ДС · комплекты · документы» расхлопа.
 * Разметка — из макета (`Мастер-сделки - реестр v3.dc.html`); что показать — `lib/masterStepBar.js`.
 */
import { useState } from 'react'
import Link from 'next/link'
import api, { auth } from '@/lib/api'
import { downloadFile } from '@/lib/download'
import { stepBar } from '@/lib/masterStepBar'
import { can, getPermissions } from '@/lib/auth'
import { MONO } from '@/components/salesTableKit'
import { detailText } from '@/lib/loadError'
import { useDialogs } from '@/components/dialogs'
import { Cube } from '@/components/LogoLoader'
import AnnulModal from '@/components/master/registry/AnnulModal'
import { ST } from '@/lib/statusModel'

const TONE = {
  act: ['var(--accent-tint)', 'var(--accent-border)', 'var(--accent-fg)'],
  wait: ['var(--bg-subtle)', 'var(--border-card)', 'var(--text-primary)'],
  bad: ['var(--danger-tint)', 'var(--danger-border)', 'var(--danger-fg)'],
  ok: ['var(--income-tint)', 'var(--income-border)', 'var(--income-fg)'],
}
// Архив рядом с главной кнопкой: у ЭДО — то, что грузят в Диадок; у бумаги — то, что печатают (владелец 20.11.2026)
const ZIP = {
  diadoc: { q: 'diadoc', label: 'Скачать для Диадока · zip', title: 'Все документы, которые нужно загрузить в Диадок: ДС и комплекты · pdf и xml' },
  paper: { q: 'paper', label: 'Скачать для печати · zip', title: 'Всё, что печатаем и подписываем: ДС, счёт и УПД из 1С · без xml и сканов' },
}
const BTN = { display: 'inline-flex', alignItems: 'center', gap: 6, height: 32, padding: '0 14px', boxSizing: 'border-box', borderRadius: 9, fontSize: 12,
  fontWeight: 700, whiteSpace: 'nowrap', textDecoration: 'none' }
// «Отозвать» (владелец 26.11.2026): с «выставления» и дальше — все комплекты пакета разом назад бухгалтеру в 1С.
// Правила те же, что у построчной «Вернуть на переделку» (revert.revert → _reset_kits), причина обязательна.
const RECALL_FROM = new Set([ST.ISSUE, ST.WAIT_PAY, ST.WAIT_SCANS])
const BACK_ICON = 'M9 14L4 9l5-5M4 9h9a7 7 0 0 1 0 14h-3'
const Svg = ({ d, w = 2 }) => (
  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={w} strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d={d} /></svg>
)

export default function StepBar({ m, canEdit, onDone, setErr }) {
  const { prompt } = useDialogs()
  const [busy, setBusy] = useState(false)
  const [sendBusy, setSendBusy] = useState(false)
  const [sendErr, setSendErr] = useState('')
  const [syncBusy, setSyncBusy] = useState(false)
  const [syncMsg, setSyncMsg] = useState('')
  const [annulBusy, setAnnulBusy] = useState(false)
  const [annulOpen, setAnnulOpen] = useState(false)
  const draft = m.edo_draft
  const sent = m.edo_sent
  const edo = m.issue?.channel === 'ЭДО' && !m.issue?.paper
  const reload = async () => { const r = await api.get(`/master-deals/${m.code}`, auth()); onDone(r.data) }
  const syncEdo = async () => {
    setSyncBusy(true); setSyncMsg(''); setSendErr(''); setErr('')
    try {
      const r = await api.post(`/master-deals/${m.code}/edo/sync`, {}, auth())
      await reload()
      const out = r.data || {}
      setSyncMsg(out.is_draft
        ? 'В Диадоке ещё черновик — подпишите и отправьте его там'
        : `Статусы обновлены${out.marked ? ` · документов: ${out.marked}` : ''}`)
    } catch (e) { setSendErr(detailText(e, 'Статусы ЭДО не получены')) } finally { setSyncBusy(false) }
  }
  const annulEdo = async () => {
    const reason = await prompt('Аннулирование в ЭДО — с причиной: что не так с документами')
    if (reason === null) return
    if (!reason.trim()) { setErr('Без причины не аннулируем'); return }
    setAnnulBusy(true); setErr('')
    try {
      try { await api.post(`/master-deals/${m.code}/edo/annul`, { reason: reason.trim() }, auth()) }
      catch (e) {
        const text = detailText(e, '')
        if (/R3|по соглашению/i.test(text)) {
          if (!window.confirm('Контрагент уже подписал документы. Аннулирование только по соглашению. Отправить заявку?')) return
          await api.post(`/master-deals/${m.code}/edo/annul`, { reason: reason.trim(), agreement: true }, auth())
        } else throw e
      }
      await reload()
      setAnnulOpen(true)
    }
    catch (e) { setErr(detailText(e, 'Заявка на аннулирование не создана')) } finally { setAnnulBusy(false) }
  }
  const makeDraft = async () => {
    setSendBusy(true); setSendErr(''); setErr('')
    try { await api.post(`/master-deals/${m.code}/edo/send`, {}, auth()); await reload() }
    catch (e) {
      const msg = detailText(e, 'Не удалось отправить в ЭДО')
      setSendErr(msg); setErr(msg)
    } finally { setSendBusy(false) }
  }
  const b = stepBar(m, canEdit)
  const maySign = can(getPermissions(), 'master_deals_sign', 'edit')   // отправку отмечают финансы (04.12.2026)
  const sign = m.issue?.summary || null
  const maySendEdo = maySign && edo && !draft?.message_id && !sent?.message_id
  const [bg, border, fg] = TONE[b.tone] || TONE.wait
  const mayRecall = RECALL_FROM.has(m.status) && can(getPermissions(), 'master_deals_revert', 'edit')
  const recall = async () => {
    const reason = await prompt('Отозвать все пакеты к бухгалтеру — с причиной: что не так с документами')
    if (reason === null) return
    if (!reason.trim()) { setErr('Без причины не отзываем — напишите, что переделываем'); return }
    setBusy(true); setErr('')
    try {
      const r = await api.post(`/master-deals/${m.code}/back`, { to: ST.WAIT_1C, reason: reason.trim() }, auth())
      onDone(r.data)
    } catch (e) { setErr(detailText(e, 'Не удалось отозвать пакеты')) } finally { setBusy(false) }
  }
  const run = async () => {
    const { btn } = b
    if (!btn.status && !maySign) { setErr('Отметку отправки ставит финансы — нет права «Мастер-сделки · ЭДО»'); return }
    let body = btn.body
    if (btn.track) {
      const track = await prompt('Трек-номер отправки (можно оставить пустым)')
      if (track === null) return
      body = { ...body, reason: track.trim() || null }
    }
    setBusy(true); setErr('')
    try {
      const r = btn.status ? await api.post(`/master-deals/${m.code}/status`, { to: btn.status }, auth())
        : await api.post(`/master-deals/${m.code}/sent`, body, auth())
      onDone(r.data)
    } catch (e) { setErr(detailText(e, 'Не удалось отметить')) } finally { setBusy(false) }
  }
  return (
    <div data-noexp style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '10px 12px', maxWidth: 1120, boxSizing: 'border-box', borderRadius: 10,
      background: bg, border: `1px solid ${border}`, cursor: 'default' }}>
      <span style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: 1, width: 44, height: 38, flex: '0 0 44px',
        borderRadius: 9, background: 'var(--bg-card)', border: `1px solid ${border}` }}>
        <span style={{ fontFamily: MONO, fontSize: 13, fontWeight: 700, lineHeight: 1, color: fg }}>{b.no}</span>
        <span style={{ fontFamily: MONO, fontSize: 8, letterSpacing: '.06em', color: 'var(--text-faint)' }}>из 6</span>
      </span>
      <span style={{ display: 'flex', flexDirection: 'column', gap: 3, minWidth: 0, flex: '1 1 auto' }}>
        <span style={{ fontSize: 13.5, fontWeight: 700, color: fg, lineHeight: 1.35 }}>{b.title}</span>
        {!!b.sub && <span style={{ fontSize: 11.5, color: 'var(--text-muted)', lineHeight: 1.4 }}>{b.sub}</span>}
        {!!sign?.total && (
          <span style={{ fontSize: 10.5, color: 'var(--text-muted)', lineHeight: 1.4 }}>
            Подписано {sign.signed} из {sign.total}
            {sign.rejected ? ` · отказ ${sign.rejected}` : ''}
            {sign.all_signed ? ' · все подписи собраны' : ''}
          </span>
        )}
        {!!draft?.items?.length && (
          <span title={draft.items.map(i => i.label).join(' · ')} style={{ fontSize: 10.5, color: 'var(--text-muted)', lineHeight: 1.4, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
            В ЭДО: {draft.items.slice(0, 3).map(i => i.label).join(' · ')}{draft.items.length > 3 ? ` · ещё ${draft.items.length - 3}` : ''}
          </span>
        )}
      </span>
      <span style={{ display: 'flex', alignItems: 'center', gap: 8, flex: '0 0 auto' }}>
        {!!ZIP[b.zip] && (
          <span onClick={() => downloadFile(`/master-deals/${m.code}/zip?${ZIP[b.zip].q}=true`, null, setErr)}
            title={ZIP[b.zip].title}
            style={{ ...BTN, padding: '0 12px', border: '1px solid var(--border-card)', background: 'var(--bg-card)', color: 'var(--text-primary)', cursor: 'pointer' }}>
            <Svg d="M12 4v11M7.5 10.5L12 15l4.5-4.5M5 20h14" />{ZIP[b.zip].label}</span>
        )}
        {maySendEdo && (
          <button type="button" disabled={sendBusy} aria-busy={sendBusy} onClick={makeDraft}
            title={m.edo_configured ? 'Создать черновик в Диадоке и заявку на подпись' : 'Диадок не настроен — кнопка создаст локальный черновик'}
            style={{ ...BTN, border: 'none', background: 'var(--accent)', color: 'var(--on-accent)', cursor: sendBusy ? 'default' : 'pointer', opacity: sendBusy ? 0.75 : 1 }}>
            {sendBusy
              ? <Cube variant="spinner" size={14} />
              : <Svg d="M4 4h10l4 4v12H4zM14 4v4h4" />}
            {sendBusy ? 'Создаём черновик…' : 'Отправить в ЭДО'}
          </button>
        )}
        {!!sendErr && (
          <span data-noexp style={{ maxWidth: 360, fontSize: 11.5, lineHeight: 1.35, color: 'var(--danger-fg)' }}>{sendErr}</span>
        )}
        {m.edo_configured && (!!draft?.message_id || !!sent?.message_id) && (
          <button type="button" data-noexp disabled={syncBusy} onClick={syncEdo} title="Забрать статусы подписи и доставки из Диадока"
            style={{ ...BTN, padding: '0 12px', border: '1px solid var(--border-card)', background: 'var(--bg-card)', color: 'var(--text-secondary)', cursor: syncBusy ? 'default' : 'pointer', opacity: syncBusy ? 0.75 : 1 }}>
            {syncBusy ? <Cube variant="spinner" size={14} /> : <Svg d="M20 11a8 8 0 1 0-2.3 5.7M20 5v6h-6" />}
            {syncBusy ? 'Проверяю статусы…' : 'Проверить статусы'}
          </button>
        )}
        {!!syncMsg && (
          <span data-noexp style={{ maxWidth: 320, fontSize: 11.5, lineHeight: 1.35, color: 'var(--text-secondary)' }}>{syncMsg}</span>
        )}
        {m.edo_configured && (!!draft?.message_id || !!sent?.message_id) && maySign && (
          <span onClick={() => !annulBusy && annulEdo()} title="Заявка на аннулирование: подписывает владелец в Диадоке"
            style={{ ...BTN, padding: '0 12px', border: '1px solid var(--danger-border)', background: 'var(--danger-tint)', color: 'var(--danger-fg)', cursor: annulBusy ? 'default' : 'pointer', opacity: annulBusy ? 0.6 : 1 }}>
            <Svg d="M6 6l12 12M18 6L6 18" />Аннулировать
          </span>
        )}
        {!!b.btn && (!!b.btn.status || maySign) && !edo && (
          <button type="button" data-act="main" disabled={busy} onClick={run} title={b.btn.title}
            style={{ ...BTN, border: 'none', background: 'var(--accent)', color: 'var(--on-accent)', cursor: busy ? 'default' : 'pointer', opacity: busy ? 0.6 : 1 }}>
            <Svg d="M5 12.5l4.5 4.5L19 7.5" w={2.4} />{b.btn.label}</button>
        )}
        {!!b.link && (
          <Link href={b.link.href} data-act={b.link.tone === 'act' ? 'main' : undefined}
            style={{ ...BTN, background: b.link.tone === 'act' ? 'var(--accent)' : 'var(--bg-card)', border: `1px solid ${b.link.tone === 'act' ? 'var(--accent)' : 'var(--danger-border)'}`,
              color: b.link.tone === 'act' ? 'var(--on-accent)' : 'var(--danger-fg)' }}>{b.link.label}</Link>
        )}
        {/* после всех кнопок: пиктограмма с красным контуром — вернуть ВСЕ комплекты бухгалтеру в 1С */}
        {mayRecall && (
          <button type="button" disabled={busy} onClick={recall} title="Отозвать все пакеты к бухгалтеру в 1С"
            aria-label="Отозвать все пакеты к бухгалтеру в 1С"
            style={{ display: 'inline-flex', alignItems: 'center', justifyContent: 'center', width: 32, height: 32, boxSizing: 'border-box',
              padding: 0, borderRadius: 9, border: '1px solid var(--danger-border)', background: 'transparent',
              color: 'var(--danger-fg)', cursor: busy ? 'default' : 'pointer', opacity: busy ? 0.5 : 1 }}>
            <Svg d={BACK_ICON} w={2.2} />
          </button>
        )}
      </span>
      {annulOpen && <AnnulModal m={m} onClose={() => setAnnulOpen(false)} onDone={reload} />}
    </div>
  )
}

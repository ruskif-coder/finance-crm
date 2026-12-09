/**
 * Отправка в ЭДО по каждому документу (хендофф реестра v3, §2, 12.11.2026). Статус — плашка у номера без клика: «к отправке»
 * (пунктир, часы) → «отправлен · 12.11 15:30» → на «ждём оплату» «ждём подпись» → «подписан». Действие — справа, перед файлами:
 * «✓ отметить отправку», после отметки «отменить» (пока пакет на «выставлении»). Отметки ставит `POST /master-deals/{код}/sent`.
 */
import { useState } from 'react'
import api, { auth } from '@/lib/api'
import { fmtDateTimeShort } from '@/lib/dates'
import { SignBadge } from '@/components/master/docParts'
import { can, getPermissions } from '@/lib/auth'
import { detailText } from '@/lib/loadError'
import { ST } from '@/lib/statusModel'

const ISSUE = ST.ISSUE
const WAIT = new Set([ST.WAIT_PAY, ST.WAIT_SCANS])
const CLOCK = 'M12 7v5l3 2M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0'
const OK = 'M5 12.5l4.5 4.5L19 7.5'

/** Режим документа в расхлопе: send — ЭДО на «выставлении», wait — ЭДО после него, null — прежние отметки подписи. */
export const sendMode = (m) => (m.docs?.paper ? null : m.status === ISSUE ? 'send' : WAIT.has(m.status) ? 'wait' : null)

/** Полоса комплекта в режиме отправки: к отправке — жёлтая, отправлен — синяя, подписан — зелёная. */
export const sendFrame = (state) => (state === 'подписан' ? 'var(--income)' : state === 'выставлен' ? 'var(--accent)' : 'var(--warning)')

function Pill({ text, bg, fg, border, dashed, icon, title }) {
  return (
    <span title={title} aria-label={title} style={{ display: 'inline-flex', alignItems: 'center', gap: 4, height: 18, padding: '0 7px', borderRadius: 6,
      background: bg, color: fg, border: `1px ${dashed ? 'dashed' : 'solid'} ${border}`, fontSize: 10, fontWeight: 700, whiteSpace: 'nowrap' }}>
      <svg width="9" height="9" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d={icon} /></svg>
      {text}
    </span>
  )
}

export function SendBadge({ sign, mode, draft, stage }) {
  const s = sign?.state
  if (stage === 'sent' && s !== 'подписан' && s !== 'отклонён') {
    return <Pill text="ждём подписи контрагента" bg="var(--accent-tint)" fg="var(--accent-fg)" border="var(--accent-border)" icon={CLOCK}
      title="Пакет подписан и отправлен — ждём подпись клиента в Диадоке" />
  }
  if (stage === 'draft' && s !== 'подписан' && s !== 'отклонён') {
    return <Pill text="ждёт нашей подписи" bg="var(--warning-bg)" fg="var(--warning-fg)" border="var(--warning-border)" dashed icon={CLOCK}
      title="Черновик в ЭДО создан — подпишите и отправьте его в кабинете Диадока" />
  }
  if (mode === 'send' && draft && s !== 'подписан' && s !== 'отклонён' && s !== 'выставлен') {
    return <Pill text="ждёт подписи" bg="var(--warning-bg)" fg="var(--warning-fg)" border="var(--warning-border)" dashed icon={CLOCK}
      title="Черновик в ЭДО создан — подпишите его в Диадоке" />
  }
  if (mode === 'send' && s === 'выставлен') {
    return <Pill text={`отправлен · ${fmtDateTimeShort(sign.sent_at)}`} bg="var(--accent-tint)" fg="var(--accent-fg)" border="var(--accent-border)" icon={OK}
      title={`Отправлен клиенту в Диадок ${fmtDateTimeShort(sign.sent_at)}${sign.sent_by ? ` · ${sign.sent_by}` : ''}`} />
  }
  if (mode === 'send' && s !== 'подписан' && s !== 'отклонён') {
    return <Pill text="к отправке" bg="var(--warning-bg)" fg="var(--warning-fg)" border="var(--warning-border)" dashed icon={CLOCK} title="Ещё не отправлен клиенту" />
  }
  if (mode === 'wait' && s === 'выставлен') {
    return <Pill text="ждём подпись" bg="var(--warning-tint)" fg="var(--warning-fg)" border="var(--warning-border)" icon={CLOCK}
      title={`Отправлен ${fmtDateTimeShort(sign.sent_at)} — подпись клиента ещё не пришла`} />
  }
  if (s === 'подписан') {
    return <Pill text="подписан" bg="var(--income-tint)" fg="var(--income-fg)" border="var(--income-border)" icon={OK} title="Подписан клиентом" />
  }
  if (s === 'отклонён') {
    return <Pill text="отклонён" bg="var(--danger-tint)" fg="var(--danger-fg)" border="var(--danger-border)" icon="M6 6l12 12M18 6L6 18"
      title={`Клиент отклонил документ${sign.reject_reason ? `: ${sign.reject_reason}` : ''}`} />
  }
  return <SignBadge s={s || 'none'} small />
}

/** «✓ отметить отправку» / «отменить» — только в режиме send и с правом на правку. */
export function SendButton({ code, target, sign, label, onDone, setErr }) {
  const [busy, setBusy] = useState(false)
  const s = sign?.state
  if (!can(getPermissions(), 'master_deals_sign', 'edit')) return null
  if (s === 'подписан') return null
  const on = s !== 'выставлен'
  const run = async (e) => {
    e.stopPropagation()
    setBusy(true); setErr('')
    try { onDone((await api.post(`/master-deals/${code}/sent`, { items: [target], on, state: 'выставлен' }, auth())).data) }
    catch (er) { setErr(detailText(er, 'Не удалось отметить')) } finally { setBusy(false) }
  }
  return on ? (
    <button type="button" data-noexp disabled={busy} onClick={run} title={`Загрузили ${label} в Диадок и отправили клиенту — отметить`}
      style={{ display: 'inline-flex', alignItems: 'center', gap: 5, height: 24, padding: '0 9px', boxSizing: 'border-box', borderRadius: 7, border: '1px solid var(--accent)',
        background: 'var(--bg-card)', color: 'var(--accent)', fontSize: 11, fontWeight: 700, whiteSpace: 'nowrap', cursor: busy ? 'default' : 'pointer', opacity: busy ? 0.6 : 1 }}>
      <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d={OK} /></svg>
      отметить отправку</button>
  ) : (
    <span data-noexp onClick={busy ? undefined : run} title="Отметили по ошибке — вернуть «к отправке»"
      style={{ display: 'inline-flex', alignItems: 'center', height: 24, padding: '0 4px', fontSize: 11, color: 'var(--text-muted)', whiteSpace: 'nowrap', cursor: busy ? 'default' : 'pointer' }}>
      отменить</span>
  )
}

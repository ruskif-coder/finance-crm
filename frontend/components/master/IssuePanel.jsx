/**
 * Выставление пакета — сводка по документам (02.11.2026; до того — отметки «подписано у нас / отправлено» на пакете целиком).
 * Клиент может отказать в подписи одного документа пакета, поэтому отметки — у каждого ДС и УПД (`DsCard`, `registry/PackDocs`),
 * а здесь только итог: канал договора, сколько документов у клиента и подписано, какие отклонены. Видна с «выставления».
 * Правила — на сервере (`backend/app/master_deal/issue.py`, `doc_sign.py`).
 */
import { fmtDateTime } from '@/lib/dates'
import { CAP, CARD, Note } from '@/components/master/kit'
import { ST } from '@/lib/statusModel'
import api, { auth } from '@/lib/api'
import { can, getPermissions } from '@/lib/auth'
import { detailText } from '@/lib/loadError'
import { useState } from 'react'

export const SHOWN = new Set([ST.ISSUE, ST.WAIT_PAY, ST.WAIT_SCANS, ST.ARCHIVE])

const Count = ({ n, of, title, done }) => (
  <span style={{ display: 'inline-flex', alignItems: 'baseline', gap: 6 }}>
    <span style={{ fontSize: 13, fontWeight: 700, color: done ? 'var(--income-fg)' : 'var(--text-primary)' }}>{title}</span>
    <span style={{ fontSize: 13, fontWeight: 700, color: done ? 'var(--income-fg)' : 'var(--text-secondary)' }}>{n} из {of}</span>
  </span>
)

export default function IssuePanel({ m, footer }) {
  const i = m.issue
  const [redoBusy, setRedoBusy] = useState(false)
  const [redoErr, setRedoErr] = useState('')
  const mayRedoDs = can(getPermissions(), 'master_deals_revert', 'edit')
  if (!i || !SHOWN.has(m.status)) return null
  const s = i.summary || { total: 0, sent: 0, signed: 0 }
  const redoDs = async (r) => {
    const reason = window.prompt('Переделать только ДС — с причиной: что не так в документе')
    if (!reason || !reason.trim()) return
    setRedoBusy(true); setRedoErr('')
    try {
      await api.post(`/master-deals/${m.code}/edo/redo-ds`, { reason: reason.trim() }, auth())
      window.location.reload()
    } catch (e) { setRedoErr(detailText(e, 'ДС не отправлен на пересборку')) } finally { setRedoBusy(false) }
  }
  return (
    <div style={{ ...CARD, padding: '16px 20px', marginBottom: 14 }}>
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 10, marginBottom: 10 }}>
        <span style={{ fontSize: 15, fontWeight: 800 }}>Выставление</span>
        <span style={CAP}>{i.channel || 'способ не задан'}</span>
        {!!i.last_sent_at && <span style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>последняя отправка {fmtDateTime(i.last_sent_at)}</span>}
      </div>
      {!i.channel && !s.sent && <Note tone="bad">У договора не задано «Выставление» — ЭДО или бумага. Проставьте его в реестре договоров.</Note>}
      {!!i.rejected_details?.length && (
        <div style={{ marginBottom: 10, padding: '9px 11px', border: '1px solid var(--danger-border)', background: 'var(--danger-tint)', borderRadius: 8 }}>
          <div style={{ fontSize: 12, fontWeight: 800, color: 'var(--danger-fg)', marginBottom: 5 }}>Отказ контрагента в подписи</div>
          {i.rejected_details.map((r, n) => (
            <div key={`${r.label}-${n}`} style={{ fontSize: 11.5, color: 'var(--text-primary)', lineHeight: 1.5 }}>
              <b>{r.kind} {r.label}</b> — {r.reason}
              {r.signer ? ` · ${r.signer}` : ''}{r.at ? ` · ${fmtDateTime(r.at)}` : ''}
              {r.kind === 'ДС' && mayRedoDs && (
                <button type="button" disabled={redoBusy} onClick={() => redoDs(r)}
                  style={{ marginLeft: 8, height: 22, padding: '0 8px', border: '1px solid var(--danger-border)', borderRadius: 6,
                    background: 'var(--bg-card)', color: 'var(--danger-fg)', fontSize: 10.5, fontWeight: 700, cursor: redoBusy ? 'default' : 'pointer' }}>
                  Переделать только ДС
                </button>
              )}
            </div>
          ))}
          {!!redoErr && <div style={{ marginTop: 5, fontSize: 11, color: 'var(--danger-fg)' }}>{redoErr}</div>}
        </div>
      )}
      {!i.rejected_details?.length && !!i.rejected?.length && (
        <Note tone="bad" style={{ marginBottom: 10 }}>Клиент отклонил: {i.rejected.join(', ')} — причина в истории документа; переделайте и выставьте снова.</Note>
      )}
      <div style={{ display: 'flex', alignItems: 'center', gap: '10px 18px', flexWrap: 'wrap' }}>
        {!!footer && <span style={{ display: 'inline-flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>{footer}</span>}
        <Count title="У клиента" n={s.sent} of={s.total} done={!!s.total && s.sent === s.total} />
        <Count title="Подписано" n={s.signed} of={s.total} done={!!s.total && s.signed === s.total} />
        <span style={{ fontSize: 11.5, color: 'var(--text-faint)' }}>Отметки — у каждого ДС и УПД ниже: клиент подписывает документы по отдельности.</span>
      </div>
    </div>
  )
}

/**
 * Колонка «Действие»: шаг-отметка с подтверждением, «в договор» или «открыть».
 * Часть реестра мастер-сделок (`pages/finance/master-deals.js`), вынесено при аудите 20.10.2026.
 */
import Link from 'next/link'
import { MONO } from '@/components/salesTableKit'
import { STEP, stepLabel } from '@/lib/masterSteps'
import StepConfirm from '@/components/master/StepConfirm'
import { BTN_ARCH, BTN_LINK, BTN_STEP } from '@/components/master/registry/kit'
import { ST } from '@/lib/statusModel'

export default function ActionCell({ r, canEdit, open, onAsk, onClose, onDone, onExpand, onAnnul, onReturn, onRedraft, onDsReissue, onRecall }) {
  const step = canEdit ? STEP[r.step] : null
  const followUp = r.status === ST.WAIT_REDO
  const withAnnul = !!onAnnul && r.channel === 'ЭДО' && r.edo_stage === 'sent' && !followUp
  const withRecall = !!onRecall && r.edo_stage === 'new' && r.status === ST.ISSUE && !followUp
  const withIcon = withAnnul || withRecall
  const mainStyle = (style) => withIcon ? { ...style, width: 118, minWidth: 118 } : style
  return (
    <span data-pop-root style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-start', gap: 4, minWidth: 0, width: '100%', position: 'relative' }}>
      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4, minWidth: 0, width: '100%' }}>
      {!followUp && (step ? (
        <span style={{ position: 'relative', display: 'inline-flex', minWidth: 0 }}>
          <button type="button" data-act={step.quiet ? undefined : ''} title={step.title} onClick={step.expand ? onExpand : onAsk} style={mainStyle(step.quiet ? BTN_ARCH : BTN_STEP)}>{stepLabel(step, r.step, r.send)}</button>
          {open && !step.expand && <StepConfirm code={r.code} step={step} onClose={onClose} onDone={onDone} />}
        </span>
      ) : r.step === 'contract' ? (
        <Link href={`/directory/contracts?q=${encodeURIComponent(r.contract?.number || '')}`} title="Открыть договор: не задано ЭДО или бумага"
          style={{ ...BTN_LINK, width: withAnnul ? 118 : BTN_LINK.width, minWidth: withAnnul ? 118 : BTN_LINK.width, color: 'var(--danger-fg)', fontWeight: 700 }}>в договор</Link>
      ) : r.status !== ST.ARCHIVE ? (
        <Link href={`/accounts/master/${r.code}`} title="Открыть карточку пакета" style={mainStyle(BTN_LINK)}>открыть</Link>
      ) : null)}
      {withRecall && (
        <button type="button" title="Вернуть бухгалтеру в 1С" aria-label="Вернуть бухгалтеру в 1С"
          onClick={e => { e.stopPropagation(); onRecall() }}
          style={{ display: 'inline-flex', alignItems: 'center', justifyContent: 'center', width: 26, height: 26, flex: '0 0 26px',
            boxSizing: 'border-box', padding: 0, border: '1px solid var(--danger-border)', borderRadius: 7,
            background: 'var(--danger-tint)', color: 'var(--danger-fg)', cursor: 'pointer' }}>
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2"
            strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d="M19 12H5M12 19l-7-7 7-7" /></svg>
        </button>
      )}
      {withAnnul && (
        <button type="button" title="Аннулировать документы в ЭДО" aria-label="Аннулировать документы в ЭДО"
          onClick={e => { e.stopPropagation(); onAnnul() }}
          style={{ display: 'inline-flex', alignItems: 'center', justifyContent: 'center', width: 26, height: 26, flex: '0 0 26px',
            boxSizing: 'border-box', padding: 0, border: '1px solid var(--danger-border)', borderRadius: 7,
            background: 'var(--danger-tint)', color: 'var(--danger-fg)', cursor: 'pointer' }}>
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2"
            strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d="M19 12H5M12 19l-7-7 7-7" /></svg>
        </button>
      )}
      {followUp && (!!onReturn || !!onRedraft || !!onDsReissue) && (
        <span style={{ display: 'inline-flex', gap: 3, minWidth: 0, flexWrap: 'nowrap' }}>
          {!!onDsReissue && <button type="button" onClick={e => { e.stopPropagation(); onDsReissue() }} style={{ ...BTN_LINK, width: 38, minWidth: 38, fontSize: 10.5 }} title="Пересобрать ДС и отдать аккаунту">ДС</button>}
          {!!onReturn && <button type="button" onClick={e => { e.stopPropagation(); onReturn() }} style={{ ...BTN_LINK, width: 42, minWidth: 42, fontSize: 10.5 }} title="Вернуть документы в 1С">В 1С</button>}
          {!!onRedraft && <button type="button" onClick={e => { e.stopPropagation(); onRedraft() }} style={{ ...BTN_LINK, width: 62, minWidth: 62, fontSize: 10.5 }} title="Создать новый черновик">Выгрузить</button>}
        </span>
      )}
      </span>
      {!!r.moved && <span style={{ fontFamily: MONO, fontSize: 9, letterSpacing: '.04em', color: 'var(--income-fg)', whiteSpace: 'nowrap' }}>✓ перешёл в «{r.moved}»</span>}
    </span>
  )
}

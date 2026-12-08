/**
 * Шапка мастер-сделки и сделки пакета (дизайн §1–2): мета договора, сумма пакета, таблица сделок, «+ сделка» (тот же договор
 * и месяц), × — убрать из пакета, предупреждение о несверенных. После выпуска ДС правки состава скрыты.
 */
import { useEffect, useState } from 'react'
import Link from 'next/link'
import { MONO, UI, PortalPopover } from '@/components/salesTableKit'
import { StatusPill } from '@/components/closing/StatusPill'
import { fmtDateFull, rub2 } from '@/lib/salesFormat'
import { CARD, Note, NW } from '@/components/master/kit'
import { CLOSE_MODE, MasterStatusPill } from '@/lib/masterStatus'
import EfficiencyRow from '@/components/master/EfficiencyRow'
import StagePipeline from '@/components/master/StagePipeline'
import RevertStage from '@/components/master/RevertStage'
import { ST } from '@/lib/statusModel'

// хендофф «реестр + карточка»: код·название · статус · сверка · режим · цена за ед.·модель · к закрытию до НДС · с НДС · ×
const GRID = 'minmax(0,2fr) 150px minmax(0,1.2fr) 100px 110px 150px 150px 26px'
const VERDICT = { ok: 'var(--income-fg)', warn: 'var(--warning-fg)', bad: 'var(--danger-fg)', off: 'var(--text-muted)' }

// «Пересобрать пакет» — такая же кнопка, как «+ сделка» (владелец 03.12.2026: «сделай в виде такой же кнопки»):
// пунктирная рамка, высота 30, тот же шрифт. Была подчёркнутой ссылкой отдельной строкой.
const REBUILD_BTN = {
  display: 'inline-flex', alignItems: 'center', gap: 7, height: 30, padding: '0 12px', borderRadius: 9,
  border: '1px dashed var(--accent-border)', background: 'var(--bg-card)', color: 'var(--accent)',
  fontSize: 12, fontFamily: UI, fontWeight: 600, cursor: 'pointer',
}

function RebuildButton({ busy, onClick }) {
  return (
    <button type="button" disabled={busy} onClick={onClick} style={REBUILD_BTN}
      title="Поменять состав сделок пакета: ДС пересоберутся с теми же номерами и датами (только админ, с причиной)">
      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
        <path d="M20.5 12a8.5 8.5 0 1 1-2.7-6.2" /><path d="M20.5 4.5V10H15" />
      </svg>
      пересобрать пакет</button>
  )
}

export default function MasterHeader({ m, locked, busy, onAdd, onRemove, onDisband, onRebuild, canEdit, onApply, onScans }) {
  const [pop, setPop] = useState(false)
  useEffect(() => {
    if (!pop) return undefined
    const off = (e) => { if (!e.target.closest('[data-pop-root]')) setPop(false) }
    document.addEventListener('mousedown', off)
    return () => document.removeEventListener('mousedown', off)
  }, [pop])
  const nw = NW
  // Строка «+ сделка» показывается, пока пакет не закреплён ДС (кроме стартового без выпущенного ДС).
  // Правки состава встают в неё же справа (03.12.2026); если строки нет — они рисуются отдельной.
  const canAdd = !locked && (!m.issued_at_start || m.start_open)
  return (
    <div style={{ ...CARD, padding: '18px 22px 16px', marginBottom: 14, display: 'flex', flexDirection: 'column', gap: 12 }}>
      {/* хендофф «мастер и шапка» (19.10.2026): шапка, эффективность и сделки — одна карточка */}
      <span style={{ display: 'flex', alignItems: 'baseline', gap: 8, flexWrap: 'wrap', marginBottom: -6, fontSize: 12, color: 'var(--text-faint)' }}>
        <Link href="/finance/master-deals" style={{ fontWeight: 600, color: 'var(--text-muted)', textDecoration: 'none' }}>← Мастер-сделки</Link>
        {!!m.deals.length && <>
          <span aria-hidden>·</span>
          <span>{m.deals.length === 1 ? 'сделка' : 'сделки'}</span>
          {m.deals.map((d, i) => (
            <span key={d.id}><Link href={`/sales/deals/${d.code}`} style={{ fontFamily: MONO, fontWeight: 700, color: 'var(--accent)' }}>{d.code}</Link>{i < m.deals.length - 1 ? ',' : ''}</span>
          ))}
        </>}
      </span>
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 12, flexWrap: 'wrap' }}>
        <span style={{ fontSize: 22, fontWeight: 800, letterSpacing: '-0.025em', whiteSpace: 'nowrap' }}>Мастер-сделка {m.code}</span>
        <span style={{ alignSelf: 'center' }}><MasterStatusPill status={m.status} label={m.status} height={24} /></span>
        {!!m.docs && m.status !== ST.DRAFT && <span style={{ fontFamily: MONO, fontSize: 9, letterSpacing: '.06em', textTransform: 'uppercase', color: 'var(--text-faint)' }}>{m.docs.paper ? 'бумага' : 'ЭДО'}</span>}
        <span style={{ fontSize: 12, color: 'var(--text-muted)', minWidth: 0 }}>
          договор <span style={{ fontFamily: MONO, color: 'var(--text-secondary)', ...nw }}>№ {m.contract?.number || '—'}</span> от <span style={nw}>{fmtDateFull(m.contract?.date)}</span>
          {' · '}{m.payer?.name || 'плательщик не задан'}{m.payer?.inn ? <>, ИНН <span style={{ fontFamily: MONO, ...nw }}>{m.payer.inn}</span></> : ''}
          {' · '}<span style={nw}>период <span style={{ fontFamily: MONO }}>{m.period}</span></span>
        </span>
        {/* назад — штатным возвратом с причиной и правом (12.11.2026), а не шагом «← статус» */}
        <RevertStage m={m} onDone={onApply} />
        <span style={{ marginLeft: 'auto', display: 'inline-flex', alignItems: 'baseline', gap: 6, whiteSpace: 'nowrap' }}>
          <span style={{ fontFamily: MONO, fontSize: 20, fontWeight: 700, letterSpacing: '-0.02em' }}>{rub2(m.layout.total_gross)}</span>
          <span style={{ fontFamily: MONO, fontSize: 9, letterSpacing: '.08em', textTransform: 'uppercase', color: 'var(--text-muted)' }}>с НДС</span>
        </span>
      </div>
      <StagePipeline m={m} canEdit={canEdit} onDone={onApply} onScans={onScans} />
      <EfficiencyRow eff={m.efficiency} />

      <div style={{ display: 'flex', flexDirection: 'column' }}>
      <div style={{ display: 'grid', gridTemplateColumns: GRID, gap: 14, padding: '0 4px 8px', borderBottom: '1px solid var(--border-card)', fontFamily: MONO, fontSize: 9, letterSpacing: '.08em', textTransform: 'uppercase', color: 'var(--text-muted)' }}>
        <span>Сделка</span><span>Статус</span><span>Итоговая сверка</span><span>Сумма ДС</span><span style={{ textAlign: 'right' }}>Цена за ед.</span><span style={{ textAlign: 'right' }}>К закрытию, до НДС</span><span style={{ textAlign: 'right' }}>С НДС</span><span />
      </div>
      {!m.deals.length && (
        <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 4, padding: '22px 0', borderBottom: '1px solid var(--border-row)' }}>
          <span style={{ fontSize: 13, fontWeight: 600, color: 'var(--text-muted)' }}>В пакете нет сделок</span>
          <span style={{ fontSize: 11.5, color: 'var(--text-faint)' }}>Добавьте сделку этого договора за {m.period} — раскладка и ДС соберутся из её сверки.</span>
        </div>
      )}
      {m.deals.map(d => (
        <div key={d.id} style={{ display: 'grid', gridTemplateColumns: GRID, gap: 14, alignItems: 'center', padding: '9px 4px', borderBottom: '1px solid var(--border-row)' }}>
          <span style={{ display: 'inline-flex', alignItems: 'baseline', gap: 10, minWidth: 0 }}>
            <Link href={`/sales/deals/${d.code}`} style={{ fontFamily: MONO, fontSize: 12, fontWeight: 700, flex: '0 0 auto', color: 'var(--accent)' }}>{d.code}</Link>
            <span style={{ fontSize: 12.5, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{d.title}</span>
          </span>
          <span style={{ display: 'flex' }}><StatusPill state={d.state} text={d.status} /></span>
          <span title={d.verdict.text} style={{ fontFamily: MONO, fontSize: 11.5, color: VERDICT[d.verdict.tone], whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{d.verdict.text}</span>
          <span style={{ fontSize: 12, color: 'var(--text-secondary)' }}>{CLOSE_MODE[d.mode]}</span>
          <span title={d.price ? 'цена за единицу базовой строки медиаплана' : ''} style={{ fontFamily: MONO, fontSize: 11.5, color: 'var(--text-secondary)', textAlign: 'right', whiteSpace: 'nowrap' }}>
            {d.price ? `${rub2(d.price.price)} · ${d.price.model}` : '—'}</span>
          <span style={{ fontFamily: MONO, fontSize: 12.5, fontWeight: 700, textAlign: 'right', whiteSpace: 'nowrap' }}>{rub2(d.total_net)}</span>
          <span style={{ fontFamily: MONO, fontSize: 12.5, fontWeight: 700, textAlign: 'right', whiteSpace: 'nowrap' }}>{d.total_gross == null ? '—' : rub2(d.total_gross)}</span>
          <span>{!locked && <button type="button" disabled={busy} onClick={() => onRemove(d)} title="Убрать сделку из пакета"
            style={{ display: 'inline-flex', alignItems: 'center', justifyContent: 'center', width: 22, height: 22, borderRadius: 6, border: 0, background: 'none', color: 'var(--text-faint)', cursor: 'pointer' }}>
            <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" aria-hidden><path d="M6 6l12 12M18 6L6 18" /></svg></button>}</span>
        </div>
      ))}
      {/* Стартовый пакет — одна сделка, объединения нет (владелец 02.11.2026) — ПОКА по нему не выпущен ДС на старте
          (03.12.2026, M-0065: стартовый ДС не выпускали, а «+ сделка» не было). Пока документов нет, пакет обычный
          черновик: добавление сделки делает его закрывающим, и об этом сказано рядом с кнопкой. */}
      {!locked && m.issued_at_start && !m.start_open && (
        <div style={{ paddingTop: 9, fontSize: 12, color: 'var(--text-muted)', maxWidth: 620, lineHeight: 1.5 }}>
          Пакет со стартовым ДС: одна сделка — один ДС, объединение недоступно.
          Чтобы собрать несколько сделок, отправьте их в ДО из карточки сделки — там создаётся обычный пакет.
        </div>
      )}
      {canAdd && (
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, paddingTop: 9 }}>
          <span data-pop-root style={{ position: 'relative', display: 'inline-flex' }}>
            <button type="button" disabled={busy} onClick={() => setPop(p => !p)}
              style={{ display: 'inline-flex', alignItems: 'center', gap: 7, height: 30, padding: '0 12px', borderRadius: 9, border: '1px dashed var(--accent-border)', background: 'var(--bg-card)', color: 'var(--accent)', fontSize: 12, fontFamily: UI, fontWeight: 600, cursor: 'pointer' }}>
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden><path d="M12 5v14M5 12h14" /></svg>сделка</button>
            <PortalPopover open={pop} minWidth={460}>
              <div data-pop-root style={{ padding: 8, fontFamily: UI }}>
                {!m.candidates.length && <div style={{ padding: 10, fontSize: 12.5, color: 'var(--text-muted)' }}>Других сделок по договору за {m.period} нет</div>}
                {m.candidates.map(c => (
                  <button key={c.id} type="button" onClick={() => { setPop(false); onAdd(c) }}
                    style={{ display: 'flex', width: '100%', gap: 8, alignItems: 'baseline', padding: '8px 10px', border: 0, borderRadius: 8, background: 'none', cursor: 'pointer', textAlign: 'left' }}>
                    <b style={{ fontFamily: MONO, color: 'var(--accent)' }}>{c.code}</b>
                    <span style={{ fontSize: 12.5, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{c.title}</span>
                    <span style={{ marginLeft: 'auto', fontSize: 11.5, color: 'var(--text-muted)', whiteSpace: 'nowrap' }}>{c.stage}</span>
                  </button>
                ))}
              </div>
            </PortalPopover>
          </span>
          <span style={{ fontFamily: MONO, fontSize: 9, letterSpacing: '.06em', textTransform: 'uppercase', color: 'var(--text-faint)' }}>
            {m.issued_at_start ? 'стартовый ДС не выпущен — добавление сделает пакет закрывающим' : 'только этого договора и месяца'}</span>
          {/* Правки состава — справа в этой же строке (владелец 03.12.2026: «пересобрать пакет справа от
              добавить сделку в одну строку»): раньше пересборка стояла отдельной строкой под кнопкой.
              Расформировать пустой пакет (03.12.2026) — здесь же: ДС остаются документами договора с пометкой
              «расформирован», номер не освобождается. Только админ — решает сервер (`may_disband`). */}
          {(!!m.may_rebuild || !!m.may_disband) && (
            <span style={{ marginLeft: 'auto', display: 'inline-flex', alignItems: 'center', gap: 14, whiteSpace: 'nowrap' }}>
              {!!m.may_rebuild && <RebuildButton busy={busy} onClick={onRebuild} />}
              {!!m.may_disband && (
                <button type="button" disabled={busy} onClick={onDisband}
                  title="Убрать пустой пакет из реестра. ДС останутся в реестре с пометкой «расформирован», номер остаётся за документом"
                  style={{ border: 0, background: 'none', color: 'var(--danger-fg)', fontSize: 12, fontWeight: 600, cursor: 'pointer', textDecoration: 'underline dotted' }}>
                  расформировать пакет</button>
              )}
            </span>
          )}
        </div>
      )}
      {/* Пустой пакет без «+ сделка» (например, стартовый с собранным ДС) — расформировать можно и без кандидатов */}
      {!canAdd && !locked && !!m.may_disband && (
        <div style={{ paddingTop: 9 }}>
          <button type="button" disabled={busy} onClick={onDisband}
            title="Убрать пустой пакет из реестра. ДС останутся в реестре с пометкой «расформирован»"
            style={{ border: 0, background: 'none', color: 'var(--danger-fg)', fontSize: 12, fontWeight: 600, cursor: 'pointer', textDecoration: 'underline dotted' }}>
            расформировать пакет</button>
        </div>
      )}
      {/* Пересборка состава админом (03.12.2026, Д3): работает и на закреплённом пакете — ДС пересоберутся с теми же
          номерами. Отдельной строкой — только когда строки «+ сделка» нет; иначе она стоит в ней справа. */}
      {!canAdd && !!m.may_rebuild && (
        <div style={{ paddingTop: 9 }}>
          <RebuildButton busy={busy} onClick={onRebuild} />
        </div>
      )}
      </div>
      {!m.gate.ok && (
        <Note><b>Дальше конструктора документов пакет не уйдёт</b>, пока сверка не завершена у всех сделок:{' '}
          {m.gate.wait.map(w => `${w.code} — ${w.status}`).join('; ')}. Раскладку и ДС можно готовить уже сейчас.</Note>
      )}
    </div>
  )
}

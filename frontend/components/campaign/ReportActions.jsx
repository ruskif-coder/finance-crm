/**
 * «Отчёт по РК» — PNG, XLS и календарь одним блоком.
 *
 * Одна реализация на два экрана (владелец 03.12.2026: «в это место в карточке сделки
 * продублировать отчёт по РК, так же кнопка PNG, XLS и календарь»). Вторая копия тех же
 * трёх кнопок разошлась бы с первой при первой правке — в проекте так уже расходились
 * расчёт статуса площадки и генератор имени.
 *
 * Клик по PNG скачивает картинку и, если браузер умеет, кладёт её в буфер; отказ буфера
 * не ошибка — файл уже скачан. Причина любого отказа выводится строкой рядом, без модалок.
 */
import { useState } from 'react'
import BusyAct from '@/components/BusyAct'
import ReportDates, { reportUrl } from '@/components/ReportDates'
import { ACT } from '@/components/accounts/deals/nowWidgets'
import { downloadBlob } from '@/lib/dealDocs'
import { downloadAndCopy } from '@/lib/download'

const BOX = {
  display: 'flex', alignItems: 'center', gap: 8, minWidth: 0,
  // Высота — по строке карточки, а не своя: рядом стоит плашка KPI, и блок отчёта
  // был на пару пикселей выше неё (владелец 03.12.2026: «по высоте выровняй»).
  height: '100%', boxSizing: 'border-box',
  padding: '0 10px', border: '1px solid var(--border-card)', borderRadius: 10,
  background: 'var(--bg-card)',
}

export default function ReportActions({ dealId, ready, from, groups = [], label = 'Отчёт по РК', box = true }) {
  const [err, setErr] = useState('')
  const body = (
    <>
      <span style={{ fontSize: 12.5, fontWeight: 700, flex: 1, whiteSpace: 'nowrap',
        color: ready ? 'var(--text-primary)' : 'var(--text-muted)' }}>{label}</span>
      {ready ? (
        <>
          <BusyAct label="PNG" style={ACT}
            title="Скачать картинку и скопировать её в буфер — шапка, цифры, дни, итоги, динамика"
            run={() => { setErr(''); return downloadAndCopy(`/sales/deals/${dealId}/campaign.png`, '', setErr) }} />
          <BusyAct label="XLS" title="Отчёт клиенту в Excel — весь флайт" style={ACT}
            run={() => downloadBlob(reportUrl(dealId))} />
          <ReportDates dealId={dealId} startDate={from} groups={groups}
            style={{ ...ACT, padding: 0, width: 26 }} />
        </>
      ) : (
        <span style={{ fontSize: 11, color: 'var(--text-faint)', whiteSpace: 'nowrap' }}>
          после первого дня показов</span>
      )}
      {err ? <span style={{ fontSize: 10.5, color: 'var(--danger-fg)' }}>{err}</span> : null}
    </>
  )
  return box ? <div style={BOX}>{body}</div> : body
}

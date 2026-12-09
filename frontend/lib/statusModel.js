/**
 * Единая модель статусов мастер-сделки (07.12.2026, план ЭДО §8.10).
 *
 * Один источник на фронте: ключи, порядок, подписи и наборы. Строки статусов больше не пишем
 * литералами — их ловит `scripts/check-status.mjs`. Бэкенд — `backend/app/master_deal/status.py`.
 */
export const ST = Object.freeze({
  DRAFT: 'черновик',
  AGREE: 'согласование',
  WAIT_CLOSE: 'ждём закрытия',
  WAIT_1C: 'ждём 1С',
  ISSUE: 'выставление',
  WAIT_CONTRACTOR: 'ждём контрагента',
  WAIT_REDO: 'ждём перевыпуска',
  WAIT_SCANS: 'ждём сканы',
  WAIT_PAY: 'ждём оплату',
  ARCHIVE: 'архив',
})

export const MASTER_STATUSES = Object.freeze([
  ST.DRAFT, ST.AGREE, ST.WAIT_CLOSE, ST.WAIT_1C, ST.ISSUE, ST.WAIT_CONTRACTOR, ST.WAIT_REDO, ST.WAIT_SCANS, ST.WAIT_PAY, ST.ARCHIVE,
])

export const MASTER_LABEL = Object.freeze({
  [ST.DRAFT]: 'Черновик',
  [ST.AGREE]: 'Согласование',
  [ST.WAIT_CLOSE]: 'Ждём закрытия',
  [ST.WAIT_1C]: 'Ждём 1С',
  [ST.ISSUE]: 'Выставление',
  [ST.WAIT_CONTRACTOR]: 'Ждём контрагента',
  [ST.WAIT_REDO]: 'Ждём перевыпуска',
  [ST.WAIT_SCANS]: 'Ждём сканы',
  [ST.WAIT_PAY]: 'Ждём оплату',
  [ST.ARCHIVE]: 'Архив',
})

export const BEFORE_ISSUE = Object.freeze([ST.DRAFT, ST.AGREE, ST.WAIT_CLOSE, ST.WAIT_1C])
export const AT_ISSUE = Object.freeze([ST.ISSUE])
export const WAITING = Object.freeze([ST.WAIT_CONTRACTOR, ST.WAIT_REDO, ST.WAIT_SCANS, ST.WAIT_PAY])
export const CLOSED = Object.freeze([ST.ARCHIVE])
export const ISSUE_OR_LATER = Object.freeze([ST.ISSUE, ...WAITING, ST.ARCHIVE])
export const PAPER_WAIT = Object.freeze([ST.WAIT_SCANS, ST.WAIT_PAY])
export const EDO_WAIT = Object.freeze([ST.WAIT_CONTRACTOR, ST.WAIT_PAY])

export const isIssue = (s) => s === ST.ISSUE
export const isWaiting = (s) => WAITING.includes(s)
export const isClosed = (s) => s === ST.ARCHIVE

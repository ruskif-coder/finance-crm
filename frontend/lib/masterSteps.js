import { ST } from './statusModel.js'
/**
 * Шаги мастер-сделки, которые делаются одной отметкой (хендофф 19.10.2026) — общие для строки реестра и карточки.
 * Ключ приходит с сервера (`step`, backend/app/master_deal/status.py → row_step); правила и запреты — там же.
 * `expand` — шаг не отметка, а набор документов: строка раскрывается к документам пакета, окна нет.
 */
export const STEP = {
  docs_1c: { label: 'В «выставление»', title: 'Счёт и УПД бухгалтер внесла — перевести пакет в «выставление»', url: 'status', body: { to: ST.ISSUE },
    text: 'Счёт, УПД и Отчёт пришли из 1С. Пакет перейдёт на «выставление». С интеграцией 1С эту отметку поставит ответ 1С.' },
  paid: { label: 'Оплачено', title: 'Отметить оплату', url: 'status', body: { to: ST.WAIT_SCANS },
    text: 'Деньги пришли. Пакет перейдёт в «ждём сканы»: в архив — когда подписаны все ДС и УПД (у бумаги — сканом).' },
  send: { label: 'Отправить', title: 'Открыть документы к отправке в Диадок', expand: true },   // реестр v3: «Отправить · 3» → «· ещё 2»
  docs: { label: 'Документы', title: 'Отметить подпись документов пакета — у каждого ДС и УПД своя', expand: true },
  archive: { label: 'В архив', title: 'Перевести в архив', url: 'status', body: { to: ST.ARCHIVE }, run: 'В архив', quiet: true,
    text: 'Оплачено, все документы подписаны. Пакет уйдёт в архив, сделки — в «Архив успешных сделок».' },
}

/** Подпись документа (02.11.2026 — у каждого ДС и УПД своя): [текст, подложка, рамка, цвет]. Ключ — `sign.state` с сервера
 * (`backend/app/master_deal/doc_sign.py`); пусто — ДС ещё черновик (у УПД — пришёл из 1С, не выставлен). */
export const SIGN = {
  none: ['не выпущен', 'var(--bg-subtle)', 'var(--border-card)', 'var(--text-muted)'],
  upd: ['не выставлен', 'var(--bg-subtle)', 'var(--border-card)', 'var(--text-secondary)'],
  'выпущен': ['выпущен', 'var(--bg-subtle)', 'var(--border-card)', 'var(--text-secondary)'],
  'согласован': ['согласован', 'var(--accent-tint)', 'var(--accent-border)', 'var(--accent-fg)'],
  'подписан у нас': ['подписан нами', 'var(--warning-tint)', 'var(--warning-border)', 'var(--warning-fg)'],
  'выставлен': ['у клиента', 'var(--warning-tint)', 'var(--warning-border)', 'var(--warning-fg)'],
  'подписан': ['подписан', 'var(--income-tint)', 'var(--income-border)', 'var(--income-fg)'],
  'отклонён': ['отклонён', 'var(--danger-tint)', 'var(--danger-border)', 'var(--danger-fg)'],
}
export const signKey = (sign, upd = false) => (sign?.state || (upd ? 'upd' : 'none'))

/** Кнопка следующей отметки: подпись зависит от канала (ЭДО — «Отправлен в ЭДО», бумага — «Отправлен клиенту»). */
export function signAction(next, sign) {
  const paper = sign?.channel === 'бумага'
  if (next === 'выставлен') return sign?.state === 'отклонён' ? 'Выставить снова' : paper ? 'Отправлен клиенту' : 'Отправлен в ЭДО'
  return { 'согласован': 'Согласован клиентом', 'подписан у нас': 'Подписан у нас', 'подписан': 'Подписан клиентом',
    'отклонён': 'Клиент отклонил' }[next] || next
}

/** ДС пакета, которые карточка показывает строкой «ДС пакета созданы» вместо кнопки «В конструктор ДС →».
 * Черновик пакета — ДС закрытия ещё нет: подписанный ДС старта остаётся в пакете после «Отправить в ДО» (и после «Вернуть в
 * раскладку»), но кнопку конструктора не прячет — иначе пакет нечем закрыть (прод 12.11.2026, M-0036). */
export function createdAnnexes(m) {
  return m?.status === ST.DRAFT ? [] : (m?.annexes || [])
}

/** Подпись кнопки строки: у «Отправить» — сколько документов осталось (реестр v3, `send` с сервера). */
export function stepLabel(step, key, send) {
  if (key !== 'send' || !send) return step.label
  return send.left === send.total ? `${step.label} · ${send.total}` : `${step.label} · ещё ${send.left}`
}

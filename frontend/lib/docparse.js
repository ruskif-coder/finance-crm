// Разбор документов в форме операции (владелец 15.12.2026): источник и заполнение.
//
// Счёт поставщика — наше обязательство, поэтому операция всегда становится «ПЛАН ОПЛАТ»:
// дата, банк и поступление очищаются (дату оплаты и банк при оплате выберут отдельно).
// Статья — расходная по умолчанию у контрагента, остальные реквизиты — из счёта.
// Правило одно для создания и правки; вынесено из страницы, чтобы его держал unit-тест.

export const PLAN_STATUS = 'ПЛАН ОПЛАТ'

const has = (v) => v !== null && v !== undefined
const PARSEABLE_EXT = /\.(pdf|xml)$/i

export function isParseableDocument(name) {
  return PARSEABLE_EXT.test(String(name || ''))
}

// Что разбирать по одной кнопке: приложенный PDF/XML важнее ссылки; если файла нет —
// ссылка Диадока. Если файл неподходящий (jpg/docx) и ссылки нет — разбирать нечего.
export function pickParseSource({ files = [], link = '' } = {}) {
  const list = Array.isArray(files) ? files : []
  const file = [...list].reverse().find(f => isParseableDocument(f?.original_name || f?.name))
  if (file) return { kind: 'file', file }
  const url = String(link || '').trim()
  if (url) return { kind: 'link', url }
  return null
}

export function applyParsedToOperation(form, data) {
  const s = (data && data.suggest) || {}
  const next = {
    ...form,
    status: s.status || PLAN_STATUS,
    date: '',
    bank: '',
    bank_account_id: '',
    income: '',
    document_link: has(s.document_link) ? s.document_link : (form.document_link || ''),
  }
  if (has(s.expense)) next.expense = s.expense
  if (has(s.vat_rate)) next.vat_rate = s.vat_rate
  if (has(s.invoice)) next.invoice = s.invoice
  if (has(s.invoice_date)) next.invoice_date = s.invoice_date
  if (has(s.counterparty_id)) next.counterparty_id = s.counterparty_id
  if (has(s.article_id)) next.article_id = s.article_id
  if (has(s.period)) next.period = s.period
  if (has(s.description)) next.description = s.description
  return next
}

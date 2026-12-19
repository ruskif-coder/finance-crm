// Услуги в ячейке годового плана: единицы, цена единицы и бюджет месяца.
//
// В строке products[m] лежат { ref_id, type, amount, units, unit_price?, inventory?, mode?, deal_idx }.
// Сумма (до НДС) = units × цена; для CPM цена — за 1000 показов (как в справочнике и МП),
// поэтому там делим на 1000. Единая формула — `rowNet` из mpRow.js (зеркало backend mp_row).
//
// `unit_price` в строке — редактируемая цена единицы ЭТОГО расчёта; если её нет (старые
// строки), берём цену из справочника услуги (web/app — по inventory). Цена из справочника
// не переписывает старую строку сама по себе: пока её не правили, она остаётся каталожной.
import { isCpm, isCpc, num, rowNet } from './mpRow.js'

export const groupsOf = (items) => {
  const by = new Map()
  ;(items || []).forEach((it, j) => {
    const k = +(it && it.deal_idx) || 0
    if (!by.has(k)) by.set(k, [])
    by.get(k).push({ it, j })
  })
  return [...by.entries()].sort((a, c) => a[0] - c[0]).map(([idx, rows]) => ({ idx, rows }))
}

export const mainCount = (rows) => rows.filter(r => (r.it && r.it.type) !== 'addon').length

export function unitLabel(calcForm) {
  if (isCpm(calcForm)) return 'показы'
  if (isCpc(calcForm)) return 'клики'
  return 'шт.'
}

// Для тултипа/подписи количества: «5 000 кликов», «1 000 000 показов».
export function unitCountLabel(calcForm) {
  if (isCpm(calcForm)) return 'показов'
  if (isCpc(calcForm)) return 'кликов'
  return 'шт.'
}

export function priceUnitLabel(calcForm) {
  if (isCpm(calcForm)) return 'за 1000 показов'
  if (isCpc(calcForm)) return 'за клик'
  return 'за ед.'
}

export function calcFormOf(it, svcById) {
  if (!it || it.type === 'addon') return ''
  return (svcById[it.ref_id] || {}).calc_form || ''
}

export function catalogPrice(it, svcById, addonById) {
  if (!it) return 0
  if (it.type === 'addon') return num((addonById[it.ref_id] || {}).unit_price)
  const s = svcById[it.ref_id]
  if (!s) return 0
  if (s.separate_price) return num(it.inventory === 'app' ? s.unit_price_app : s.unit_price_web)
  return num(s.unit_price)
}

export function itemPrice(it, svcById, addonById) {
  const own = it && it.unit_price
  if (own !== null && own !== undefined && own !== '') return num(own)
  return catalogPrice(it, svcById, addonById)
}

// units → бюджет. Для CPM единицы — показы, цена — за 1000 показов.
export function amountFromUnits(units, price, calcForm) {
  const u = num(units), p = num(price)
  if (!(u > 0) || !(p > 0)) return 0
  return rowNet(calcForm, u, p)
}

// бюджет → units. Обратная сторона той же формулы (до копеек).
export function unitsFromAmount(amount, price, calcForm) {
  const a = num(amount), p = num(price)
  if (!(a > 0) || !(p > 0)) return 0
  return Math.round((isCpm(calcForm) ? a * 1000 / p : a / p) * 100) / 100
}

// То, что показываем в строке модалки. Старые строки без units/цены получают
// вычисляемое значение только для показа — само сохранение идёт по действию человека.
export function itemNumbers(it, svcById, addonById) {
  const addon = (it && it.type) === 'addon'
  const calcForm = addon ? '' : calcFormOf(it, svcById)
  const price = itemPrice(it, svcById, addonById)
  let amount = num(it && it.amount)
  let units = num(it && it.units)
  if (!addon && price > 0) {
    if (units <= 0 && amount > 0) units = unitsFromAmount(amount, price, calcForm)
    if (amount <= 0 && units > 0) amount = amountFromUnits(units, price, calcForm)
  }
  return { addon, calcForm, price, units, amount }
}

// Доля базовой цены у режима доп. услуги; null — «Фикс, ₽» (сумма вводится руками).
export function addonModeRate(mode) {
  if (mode === 'full') return 1
  if (mode === 'half') return 0.5
  if (mode === 'bonus') return 0
  return null
}

// Арифметика услуг годового плана: units × цена → бюджет, и обратно.
// Входит в `npm run test-rk`.
import assert from 'node:assert/strict'
import test from 'node:test'
import {
  addonModeRate, amountFromUnits, calcFormOf, catalogPrice, groupsOf, itemNumbers, itemPrice,
  mainCount, priceUnitLabel, unitCountLabel, unitLabel, unitsFromAmount,
} from './yearPlanServices.mjs'

const SVC = {
  28: { id: 28, name: 'еФарм', calc_form: 'CPM', separate_price: true, unit_price_web: 340, unit_price_app: 350 },
  24: { id: 24, name: 'Альфарм-Таргет', calc_form: 'CPM', separate_price: false, unit_price: 280 },
  32: { id: 32, name: 'еФарм CPC', calc_form: 'CPC', separate_price: false, unit_price: 50 },
  17: { id: 17, name: 'Polza', calc_form: 'Пакет', separate_price: false, unit_price: 150000 },
}
const ADDON = { 1: { id: 1, name: 'Sales-Lift', unit_price: 150000 } }

test('CPM: единицы — показы, цена — за 1000 показов', () => {
  assert.equal(amountFromUnits(500000, 340, 'CPM'), 170000)
  assert.equal(unitsFromAmount(170000, 340, 'CPM'), 500000)
  assert.equal(unitsFromAmount(1300000, 340, 'CPM'), 3823529.41)
  assert.equal(unitLabel('CPM'), 'показы')
  assert.equal(priceUnitLabel('CPM'), 'за 1000 показов')
})

test('CPC и Фикс: бюджет = единицы × цена', () => {
  assert.equal(amountFromUnits(1000, 50, 'CPC'), 50000)
  assert.equal(unitsFromAmount(50000, 50, 'CPC'), 1000)
  assert.equal(amountFromUnits(2, 150000, 'Пакет'), 300000)
  assert.equal(unitLabel('CPC'), 'клики')
  assert.equal(unitCountLabel('CPC'), 'кликов')
  assert.equal(unitCountLabel('CPM'), 'показов')
  assert.equal(priceUnitLabel('CPC'), 'за клик')
  assert.equal(unitLabel('Пакет'), 'шт.')
  assert.equal(priceUnitLabel('Пакет'), 'за ед.')
})

test('пустая цена / пустые единицы не дают ложного бюджета', () => {
  assert.equal(amountFromUnits(500000, 0, 'CPM'), 0)
  assert.equal(amountFromUnits(0, 340, 'CPM'), 0)
  assert.equal(unitsFromAmount(100, 0, 'CPM'), 0)
})

test('цена из справочника: обычная, web/app по inventory, доп. услуга', () => {
  assert.equal(catalogPrice({ ref_id: 24, type: 'service' }, SVC, ADDON), 280)
  assert.equal(catalogPrice({ ref_id: 28, type: 'service', inventory: 'web' }, SVC, ADDON), 340)
  assert.equal(catalogPrice({ ref_id: 28, type: 'service', inventory: 'app' }, SVC, ADDON), 350)
  assert.equal(catalogPrice({ ref_id: 1, type: 'addon' }, SVC, ADDON), 150000)
  // своя цена строки важнее справочника
  assert.equal(itemPrice({ ref_id: 24, type: 'service', unit_price: 300 }, SVC, ADDON), 300)
  assert.equal(itemPrice({ ref_id: 24, type: 'service', unit_price: 0 }, SVC, ADDON), 0)
})

test('itemNumbers: старый amount без units показывает вычисленное количество', () => {
  const v = itemNumbers({ ref_id: 24, type: 'service', amount: 500000, units: 0 }, SVC, ADDON)
  assert.equal(v.price, 280)
  assert.equal(v.units, 1785714.29)   // 500 000 / 280 × 1000
  assert.equal(v.amount, 500000)
  assert.equal(v.calcForm, 'CPM')
  const w = itemNumbers({ ref_id: 24, type: 'service', amount: 0, units: 500000 }, SVC, ADDON)
  assert.equal(w.amount, 140000)
})

test('itemNumbers: quantity-only (баг «от единиц не считается бюджет») уже даёт сумму', () => {
  const v = itemNumbers({ ref_id: 28, type: 'service', inventory: 'web', amount: 0, units: 1000000 }, SVC, ADDON)
  assert.equal(v.price, 340)
  assert.equal(v.amount, 340000)
})

test('calcFormOf и режимы допов', () => {
  assert.equal(calcFormOf({ ref_id: 24, type: 'service' }, SVC), 'CPM')
  assert.equal(calcFormOf({ ref_id: 1, type: 'addon' }, SVC), '')
  assert.equal(addonModeRate('full'), 1)
  assert.equal(addonModeRate('half'), 0.5)
  assert.equal(addonModeRate('bonus'), 0)
  assert.equal(addonModeRate('fix'), null)
})

test('groupsOf и mainCount — как в прежнем YearPlan', () => {
  const items = [
    { ref_id: 1, type: 'service', deal_idx: 0 },
    { ref_id: 1, type: 'addon', deal_idx: 0 },
    { ref_id: 2, type: 'service', deal_idx: 1 },
  ]
  const g = groupsOf(items)
  assert.deepEqual(g.map(x => x.idx), [0, 1])
  assert.equal(g[0].rows.length, 2)
  assert.equal(mainCount(g[0].rows), 1)
  assert.equal(mainCount(g[1].rows), 1)
})

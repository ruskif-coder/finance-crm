// Группы годового плана = расчёты (SalesYearPlan), а не рекламодатели.
// Входит в `npm run test-rk`.
import assert from 'node:assert/strict'
import test from 'node:test'
import { groupsToLines, linesToGroups } from './yearPlanGroups.mjs'

const ADV = { id: 398, name: 'Bausch', brands: [{ id: 535, name: 'Асковит' }, { id: 536, name: 'Артелак' }] }
const LINE = (id, plan_id, brand_id, brief = {}) => ({
  id, plan_id, advertiser_id: 398, brand_id, plan_amount: 0,
  months_on: Array(12).fill(0), sums: {}, locks: {}, products: {}, deals: {},
  brief, service_forecast: {},
})
const BRAND = (line_id, brand_id, brief = {}) => ({
  id: 1000 + (line_id || 0), line_id, plan_id: null, brand: brand_id ? 'Асковит' : '', brand_id,
  plan: 0, on: Array(12).fill(0), sums: {}, locks: {}, products: {}, deals: {}, brief, service_forecast: {},
})

test('один рекламодатель — два расчёта: две группы, свои комментарии', () => {
  const lines = [
    LINE(165, 57, 535, { adv_comment: 'Ситуация 1' }),
    LINE(166, 58, 535, { adv_comment: 'Ситуация 2' }),
  ]
  const plans = [{ id: 57, title: 'Bausch · 2028' }, { id: 58, title: 'Bausch · 2028' }]
  const groups = linesToGroups(lines, [ADV], plans)
  assert.equal(groups.length, 2)                       // не 1: пакеты разные
  assert.deepEqual(groups.map(g => g.plan_id), [57, 58])
  assert.deepEqual(groups.map(g => g.brands[0].brief.adv_comment), ['Ситуация 1', 'Ситуация 2'])
  assert.ok(groups.every(g => g.adv_id === 398 && g.adv === 'Bausch'))
})

test('без плана группируем по рекламодателю, как раньше (легаси)', () => {
  const lines = [LINE(1, null, 535), LINE(2, null, 536)]
  const groups = linesToGroups(lines, [ADV], [])
  assert.equal(groups.length, 1)
  assert.equal(groups[0].brands.length, 2)
})

test('новые группы получают общий plan_token, существующий план его не получает', () => {
  const groups = [
    { id: 1, adv_id: 398, plan_id: 57, plan_title: '', brands: [BRAND(165, 535)] },
    { id: 2, adv_id: 398, plan_id: null, plan_title: '', brands: [BRAND(null, 535), BRAND(null, 536)] },
    { id: 3, adv_id: 398, plan_id: null, plan_title: '', brands: [BRAND(null, null)] },
    { id: 4, adv_id: null, plan_id: null, plan_title: '', brands: [BRAND(null, null)] },
  ]
  const lines = groupsToLines(groups)
  const p57 = lines.filter(l => l.plan_id === 57)
  assert.equal(p57.length, 1)
  assert.equal(p57[0].plan_token, undefined)           // существующий пакет не пересоздаём
  const tok2 = lines.filter(l => l.plan_token === 'new-2')
  assert.equal(tok2.length, 2)                          // два бренда одной новой группы — один пакет
  assert.equal(tok2.every(l => l.plan_id === null), true)
  assert.equal(lines.filter(l => l.plan_token === 'new-3').length, 1)   // выбран только рекламодатель — сохраняем
  assert.equal(lines.filter(l => l.plan_token === 'new-4').length, 0)   // пустую новую строку не сохраняем
  assert.equal(new Set(lines.map(l => l.plan_token).filter(Boolean)).size, 2)  // у двух новых групп токены разные
})

test('существующий пустой ряд (без рекламодателя) не выбрасываем молча', () => {
  const groups = [{ id: 5, adv_id: null, plan_id: 42, plan_title: '', brands: [BRAND(129, null)] }]
  const lines = groupsToLines(groups)
  assert.equal(lines.length, 1)
  assert.equal(lines[0].plan_id, 42)
  assert.equal(lines[0].id, 129)

  // а вот новый пустой ряд в payload не попадает — иначе он вернулся бы «сохранённым»
  const fresh = [{ id: 6, adv_id: null, plan_id: null, plan_title: '', brands: [BRAND(null, null)] }]
  assert.equal(groupsToLines(fresh).length, 0)
})

test('roundtrip: plan_id, бренды и brief сохраняются', () => {
  const src = [LINE(165, 57, 535, { adv_comment: 'Ситуация 1', brand_comment: 'Коммент 1' })]
  const groups = linesToGroups(src, [ADV], [{ id: 57, title: 'Bausch · 2028' }])
  const back = groupsToLines(groups)
  assert.equal(back.length, 1)
  assert.equal(back[0].id, 165)
  assert.equal(back[0].plan_id, 57)
  assert.equal(back[0].brief.brand_comment, 'Коммент 1')
  assert.equal(back[0].brief.adv_comment, 'Ситуация 1')
})

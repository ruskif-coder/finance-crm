// Полоса «что сделать сейчас» в расхлопе реестра (хендофф реестра v3, 12.11.2026). Поломки, которые ловит набор: главная
// кнопка отмечает и уже отправленные документы; счёт «N документов» врёт после частичной отметки; без права на правку
// видна кнопка действия; стадия без действия получает кнопку; бумага получает диадоковский текст.
import test from 'node:test'
import assert from 'node:assert/strict'
import { canSendEdo, stepBar } from './masterStepBar.js'

const sign = (state, channel = 'ЭДО') => ({ state, channel })
const pack = (status, ds, { channel = 'ЭДО', paper = false, who = 'аккаунт', draft = null, sent = null } = {}) => ({
  code: 'M-0034', status, todo: { text: 'подтвердить ДС (1)', who }, issue: { channel, paper },
  docs: { ds }, edo_draft: draft, edo_sent: sent,
})
const edo = (dsState, k1, k2) => [{ annex_id: 4, number: 'ДС № 4', sign: sign(dsState),
  kits: [{ upd_no: 1, sign: sign(k1) }, { upd_no: 2, sign: sign(k2) }] }]

test('ЭДО, нет черновика — «Ждёт выгрузки», кнопку отправки добавляет полоса', () => {
  const b = stepBar(pack('выставление', edo('согласован', null, null)), true)
  assert.equal(b.no, 4)
  assert.equal(b.tone, 'act')
  assert.equal(b.title, 'Ждёт выгрузки')
  assert.equal(b.zip, 'diadoc')
  assert.equal(b.btn, null)
})

test('ЭДО, черновик есть — «Ждёт нашей подписи»', () => {
  const b = stepBar(pack('выставление', edo('согласован', null, null), { draft: { message_id: 'm-1' } }), true)
  assert.equal(b.tone, 'act')
  assert.equal(b.title, 'Ждёт нашей подписи')
  assert.equal(b.btn, null)
  assert.match(b.sub, /кабинете Диадока/)
})

test('ЭДО отправлен — «Ждём подписи контрагента»', () => {
  const b = stepBar(pack('выставление', edo('выставлен', null, null), { sent: { message_id: 'm-1' } }), true)
  assert.equal(b.tone, 'wait')
  assert.equal(b.title, 'Ждём подписи контрагента')
  assert.equal(b.btn, null)
})

test('без права на правку — объяснение без кнопки', () => {
  const b = stepBar(pack('выставление', edo('согласован', null, null)), false)
  assert.equal(b.btn, null)
  assert.equal(b.zip, 'diadoc')
})

test('ждём 1С — серая полоса без действия; без канала — красная со ссылкой на договор', () => {
  const w = stepBar(pack('ждём 1С', edo('согласован', null, null)), true)
  assert.deepEqual([w.no, w.tone, w.title, w.btn, w.link], [3, 'wait', 'Ждём счёт и УПД из 1С', null, null])
  const bad = stepBar(pack('ждём 1С', edo('согласован', null, null), { channel: null }), true)
  assert.equal(bad.tone, 'bad')
  assert.equal(bad.link.label, 'Открыть договор')
})

test('бумага на выставлении — сначала «подписано у нас» для всех, потом «отправлено клиенту»', () => {
  const ours = stepBar(pack('выставление', edo('согласован', null, null), { channel: 'бумага', paper: true }), true)
  assert.equal(ours.title, 'Распечатайте и подпишите документы у нас')
  assert.deepEqual(ours.btn.body, { items: [], on: true, state: 'подписан у нас' })
  assert.equal(ours.zip, 'paper', 'бумагу печатают — архив «для печати», как у ЭДО «для Диадока» (владелец 20.11.2026)')
  const out = stepBar(pack('выставление', edo('подписан у нас', 'подписан у нас', 'подписан у нас'), { channel: 'бумага', paper: true }), true)
  assert.equal(out.title, 'Отправьте подписанные документы клиенту')
  assert.equal(out.btn.track, true)
  assert.equal(out.zip, 'paper', 'перепечатать перед отправкой — тот же архив')
})

test('согласование у юриста — ждём, у аккаунта — ссылка к ДС', () => {
  assert.equal(stepBar(pack('согласование', edo('выпущен', null, null), { who: 'юрист' }), true).link, null)
  assert.equal(stepBar(pack('согласование', edo('выпущен', null, null)), true).link.href, '/accounts/master/M-0034')
})

test('архив — зелёная полоса «Пакет закрыт», шаг 6', () => {
  const b = stepBar(pack('архив', edo('подписан', 'подписан', 'подписан')), true)
  assert.deepEqual([b.no, b.tone, b.title], [6, 'ok', 'Пакет закрыт'])
})

test('отклонённый клиентом не попадает в ручные отметки — ЭДО ведёт Диадок', () => {
  const b = stepBar(pack('выставление', edo('отклонён', null, 'выставлен')), true)
  assert.equal(b.btn, null)
})

test('кнопка «Отправить в ЭДО» — только на выставлении или у стартового ДС в фазе старта', () => {
  const m = (status, extra = {}) => ({ ...pack(status, edo('согласован', null, null)),
    issue: { channel: 'ЭДО', paper: false, ...(extra.issue || {}) }, ...extra.top })
  assert.equal(canSendEdo(m('выставление'), true), true)
  assert.equal(canSendEdo(m('выставление'), false), false, 'без права подписи кнопки нет')
  assert.equal(canSendEdo(m('ждём перевыпуска'), true), false, 'в перевыпуске отправка даёт 409')
  assert.equal(canSendEdo(m('согласование'), true), false, 'обычный пакет в согласовании не отправляют')
  assert.equal(canSendEdo(m('согласование', { issue: { start: { phase: true } } }), true), true,
    'стартовый ДС отправляют в фазе старта')
  assert.equal(canSendEdo(m('ждём закрытия', { issue: { start: { phase: true } } }), true), true)
  assert.equal(canSendEdo(m('ждём закрытия'), true), false)
  assert.equal(canSendEdo(m('выставление', { top: { edo_draft: { message_id: 'm-1' } } }), true), false)
  assert.equal(canSendEdo(m('выставление', { top: { edo_sent: { message_id: 'm-1' } } }), true), false)
  assert.equal(canSendEdo({ ...m('выставление'), issue: { channel: 'ЭДО', paper: true } }, true), false)
})

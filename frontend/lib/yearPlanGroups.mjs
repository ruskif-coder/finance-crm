// Группы экрана «Годовой план» = РАСЧЁТЫ (пакеты SalesYearPlan), а не рекламодатели.
//
// Один рекламодатель может иметь несколько независимых расчётов за год (разные
// ситуации / агентства / номенклатуры). Пакет — это одна группа на экране; ключ
// группировки — plan_id, а не advertiser_id. Строки без plan_id (легаси) и новые
// (ещё не сохранённые) группы получают plan_token: сервер по нему создаёт ОДИН
// новый пакет на группу (см. save_year_plan в backend/app/routers/year_plan.py).
//
// Раньше группировка шла по advertiser_id — после сохранения два расчёта одного
// рекламодателя слеплялись в один, а их комментарии перекрывали друг друга.

export const planToken = (groupId) => `new-${groupId}`

const brandNameMap = (advertisers) => {
  const out = {}
  ;(advertisers || []).forEach(a => (a.brands || []).forEach(b => { out[b.id] = b.name }))
  return out
}

export const linesToGroups = (lines, advertisers = [], plans = []) => {
  const advById = Object.fromEntries((advertisers || []).map(a => [a.id, a]))
  const planById = Object.fromEntries((plans || []).map(p => [p.id, p]))
  const brandName = brandNameMap(advertisers)
  const groups = []
  const byKey = new Map()
  let gid = 1, bid = 1
  const mkBrand = (l) => ({
    id: bid++, line_id: l.id || null, plan_id: l.plan_id || null,
    brand: l.brand_id ? (brandName[l.brand_id] || '') : '', brand_id: l.brand_id || null,
    plan: l.plan_amount || 0,
    on: (l.months_on || []).slice(0, 12).concat(Array(12).fill(0)).slice(0, 12),
    sums: l.sums || {}, locks: l.locks || {}, products: l.products || {}, deals: l.deals || {},
    brief: l.brief || {}, service_forecast: l.service_forecast || {},
  })
  for (const l of lines || []) {
    const pk = l.plan_id != null ? planById[l.plan_id] : null
    const advId = l.advertiser_id != null ? l.advertiser_id : (pk && pk.advertiser_id != null ? pk.advertiser_id : null)
    // Легаси-строки без пакета группируем по рекламодателю (как раньше); строку без
    // рекламодателя и без пакета не смешиваем с другими — каждая сама по себе.
    const key = l.plan_id != null ? `p${l.plan_id}` : (advId != null ? `a${advId}` : `x${l.id != null ? l.id : groups.length}`)
    let g = byKey.get(key)
    if (!g) {
      const a = advId != null ? advById[advId] : null
      g = {
        id: gid++, plan_id: l.plan_id || null, plan_title: (pk && pk.title) || '',
        adv: a ? a.name : (advId != null ? `#${advId}` : ''),
        adv_id: advId, open: true, brands: [],
      }
      byKey.set(key, g)
      groups.push(g)
    }
    g.brands.push(mkBrand(l))
  }
  return groups
}

export const groupsToLines = (groups) => {
  const lines = []
  ;(groups || []).forEach((g, gi) => {
    // Пакет группы: с загруженных строк / группы; у новых его ещё нет — тогда plan_token.
    const planId = g.plan_id || ((g.brands || []).find(b => b.plan_id) || {}).plan_id || null
    const token = planId ? null : planToken(g.id)
    ;(g.brands || []).forEach((b, bi) => {
      // Полностью пустую НОВУЮ строку не сохраняем: иначе она вернулась бы с line_id и
      // стала «сохранённой», хотя в ней ещё нет ни рекламодателя, ни бренда.
      // Существующую сохранённую строку не выбрасываем — её удаляет только человек.
      if (!b.line_id && !g.adv_id && !b.brand_id) return
      lines.push({
        id: b.line_id || undefined,
        plan_id: planId || null,
        ...(planId ? {} : { plan_token: token }),
        advertiser_id: g.adv_id || null,
        brand_id: b.brand_id || null,
        plan_amount: b.plan || 0,
        months_on: (b.on || []).map(v => (v ? 1 : 0)),
        sums: b.sums || {}, locks: b.locks || {}, products: b.products || {}, deals: b.deals || {},
        brief: b.brief || {}, service_forecast: b.service_forecast || {},
        sort_order: gi * 100 + bi,
      })
    })
  })
  return lines
}

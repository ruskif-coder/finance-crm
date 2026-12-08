#!/usr/bin/env node
/**
 * Гейт единой модели статусов мастер-сделки (07.12.2026, план ЭДО §8.10).
 *
 * Статусы живут в `lib/statusModel.js` (ST) и приходят с сервера. В файлах контура мастер-сделки
 * строковых литералов статусов быть не должно: иначе новая ветка снова начнёт жить своей жизнью.
 * Другие контуры (креативы, приоритезация, договоры) имеют собственные статусы — их не трогаем.
 */
import { readFileSync } from 'node:fs'
import { relative } from 'node:path'

const ROOT = new URL('../', import.meta.url)
const FILES = [
  'lib/masterStatus.js',
  'lib/masterStepBar.js',
  'lib/masterNext.js',
  'lib/masterSteps.js',
  'pages/finance/master-deals.js',
  'components/master/docParts.jsx',
  'components/master/IssuePanel.jsx',
  'components/master/MasterHeader.jsx',
  'components/master/StagePipeline.jsx',
  'components/master/registry/ActionCell.jsx',
  'components/master/registry/PackDocs.jsx',
  'components/master/registry/SendMark.jsx',
  'components/master/registry/StepBar.jsx',
  'components/accounts/deals/ContourCards.jsx',
  'components/accounts/deals/contours.js',
  'components/accounts/deals/PackBoard.jsx',
  'components/annex/ExternalUploadPick.jsx',
]
const NAMES = ['черновик', 'согласование', 'ждём закрытия', 'ждём 1С', 'выставление', 'ждём контрагента',
  'ждём сканы', 'ждём оплату', 'архив']
const RE = new RegExp(`["'](${NAMES.join('|')})["']`, 'u')
const bad = []
for (const rel of FILES) {
  let text
  try { text = readFileSync(new URL(rel, ROOT), 'utf8') } catch { continue }
  for (const [i, line] of text.split('\n').entries()) {
    if (RE.test(line)) bad.push(`${rel}:${i + 1} ${line.trim()}`)
  }
}
if (bad.length) {
  console.error('check-status: статусы мастер-сделки вне lib/statusModel.js:\n' + bad.join('\n'))
  process.exit(1)
}
console.log(`check-status: ok (${FILES.length} файлов контура, литералов статусов нет)`)

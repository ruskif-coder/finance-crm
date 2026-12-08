/**
 * Мастер-сделка · раскладка закрытия — по дизайну docs/мастер сделка.zip (design_handoff_master_layout, 15.10.2026).
 * Экран между итоговыми сверками сделок и конструктором ДС: сколько ДС и комплектов закрывающих получится из пакета и как
 * они составлены. Настройки меняют черновик (предпросмотр — тот же серверный расчёт, `POST /master-deals/{код}/preview`),
 * «Сохранить раскладку» пишет. К раскладке возвращаются и правят, пока ДС пакета не выпущен; после выпуска — закреплена.
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import Head from 'next/head'
import Link from 'next/link'
import { useRouter } from 'next/router'
import api, { auth } from '@/lib/api'
import useRefreshOnReturn from '@/lib/useRefreshOnReturn'
import Navbar from '@/components/Navbar'
import { useNavObject } from '@/lib/navObject'
import { contrastTone, useThemeKey } from '@/lib/theme'
import { UI, primaryBtn } from '@/components/salesTableKit'
import { rub2 } from '@/lib/salesFormat'
import MasterHeader from '@/components/master/MasterHeader'
import IssuePanel, { SHOWN as ISSUE_SHOWN } from '@/components/master/IssuePanel'
import { ScansPanel } from '@/components/master/docParts'
import { can, getPermissions } from '@/lib/auth'
import LayoutPanel from '@/components/master/LayoutPanel'
import DsCard from '@/components/master/DsCard'
import ChangesModal from '@/components/annex/ChangesModal'
import RebuildPack from '@/components/master/RebuildPack'
import { CARD, Note, plural } from '@/components/master/kit'
import { createdAnnexes } from '@/lib/masterSteps'
import { detailText } from '@/lib/loadError'
import { useDialogs } from '@/components/dialogs'

/** ДС раскладки ↔ выпущенный ДС пакета: основной (или «всё в одном») — первый основной, допы — ДС допов. */
function docOf(m, ds) {
  const list = m.docs?.ds || []
  return ds.kind === 'addons' ? list.find(x => x.kind === 'extra') : list.find(x => x.kind === 'base')
}

export default function MasterDealPage() {
  const router = useRouter()
  const { code } = router.query
  // Меню (владелец 18.11.2026: «остаётся дашборд аккаунтов, а не мастер-сделка №»): раздел — откуда пришли, объект — номер пакета.
  // Из реестра (?from=registry) — «Финансы · Мастер-сделки · M-…», иначе «Аккаунты · Дашборд · мастер-сделка M-…»; клик по
  // «Дашборд» / «Мастер-сделки» возвращает в список (дашборд — сразу в контур «Документы»).
  const fromRegistry = router.query.from === 'registry'
  const navPath = fromRegistry ? '/finance/master-deals' : '/accounts/deals'
  const navBack = useCallback(() => router.push(fromRegistry ? '/finance/master-deals' : '/accounts/deals?c=docs'), [router, fromRegistry])
  const bottomTone = contrastTone(useThemeKey())
  useNavObject(navPath, code ? (fromRegistry ? String(code) : `мастер-сделка ${code}`) : '', navBack)
  const [m, setM] = useState(null)
  const [draft, setDraft] = useState(null)
  const [preview, setPreview] = useState(null)
  const [flash, setFlash] = useState(false)
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const [mayEdit, setMayEdit] = useState(false)
  const { confirm } = useDialogs()
  const [refreshing, setRefreshing] = useState(false)  // окно «Обновить из сделки» с «было → станет»
  const [rebuild, setRebuild] = useState(false)        // «Пересобрать пакет» админом (03.12.2026)
  const [picked, setPicked] = useState(null)          // скан какого документа грузим: a<annex_id> | u<upd_no>
  const pickScan = (k) => { setPicked(k); document.querySelector('[data-scans]')?.scrollIntoView({ behavior: 'smooth', block: 'center' }) }     // право «Мастер-сделки · редактирование»; без него — только смотреть
  useEffect(() => { setMayEdit(can(getPermissions(), 'master_deals', 'edit')) }, [])
  const seq = useRef(0)

  const apply = (data) => { setM(data); setDraft(data.settings); setPreview(null) }
  const load = useCallback(() => {
    if (!code) return
    api.get(`/master-deals/${code}`, auth()).then(r => { apply(r.data); setErr('') })
      .catch(e => setErr(detailText(e, 'Не удалось загрузить мастер-сделку')))
  }, [code])
  useEffect(() => { load() }, [load])
  // Вернулись на вкладку — перечитываем (сверки сделок могли завершиться), но не поверх несохранённого черновика.
  useRefreshOnReturn(load, { enabled: !preview })

  // Черновик → серверный предпросмотр; любая смена зажигает рамки ДС на 700 мс.
  const changeDraft = async (next) => {
    setDraft(next)
    setFlash(true); setTimeout(() => setFlash(false), 700)
    const my = ++seq.current
    try {
      const r = await api.post(`/master-deals/${code}/preview`, next, auth())
      if (my === seq.current) setPreview(r.data)
    } catch (e) { setErr(detailText(e, 'Не удалось пересчитать раскладку')) }
  }
  const loadRefresh = useCallback(() => api.get(`/master-deals/${code}/refresh/preview`, auth()).then(r => r.data), [code])
  const call = async (fn) => {
    setBusy(true); setErr('')
    try { apply((await fn()).data); return true } catch (e) { setErr(detailText(e, 'Не удалось сохранить')); return false } finally { setBusy(false) }
  }

  if (!m || !draft) {
    return (<><Navbar asPath={navPath} /><div style={{ padding: 24, fontFamily: UI, color: err ? 'var(--danger-fg)' : 'var(--text-muted)' }}>{err || 'Загружаю…'}</div></>)
  }
  const lay = preview || m.layout
  const locked = !!m.issued_ds || m.status !== 'черновик'      // ДС созданы — раскладка только для чтения до «Вернуть в раскладку»
  // Причины считает сервер (`to_annex_why`); черновик раскладки, не сохранённый, — своя причина.
  const why = [...(m.to_annex_why || []), preview && 'раскладка не сохранена'].filter(Boolean)
  const toggleMove = (id) => changeDraft({ ...draft, moved: draft.moved.includes(id) ? draft.moved.filter(x => x !== id) : [...draft.moved, id] })

  const issueShown = ISSUE_SHOWN.has(m.status)
  const made = createdAnnexes(m)
  const docsRow = (
    <>
              {made.length ? (
                <>
                  <span style={{ fontSize: 12.5, color: 'var(--income-fg)' }}>ДС пакета созданы:</span>
                  {made.map(a => (
                    <Link key={a.id} href={`/directory/annexes/${a.id}`} style={{ fontWeight: 700, color: 'var(--accent)' }}>
                      {a.number}{a.confirmed ? ' ✓' : ' · черновик'}</Link>
                  ))}
                  {/* Подтвердить основной ДС и ДС допов одним действием: сначала проверка всех, потом номера по очереди. */}
                  {made.some(a => !a.confirmed) && (
                    <button type="button" data-step-target="confirm" disabled={busy} style={{ ...primaryBtn, marginLeft: 'auto' }}
                      onClick={async () => { if (await confirm('Подтвердить все ДС пакета? Номера будут заняты.')) call(() => api.post(`/master-deals/${m.code}/confirm-ds`, {}, auth())) }}>
                      Подтвердить ДС пакета</button>
                  )}
                  {/* после возврата на «согласование» ДС уже с номерами (12.11.2026); «Обновить» — в шапке карточки ДС (17.11.2026) */}
                  {mayEdit && m.status === 'согласование' && m.unconfirmed === 0 && (
                    <>
                      <button type="button" data-step-target="confirm" disabled={busy} style={{ ...primaryBtn, marginLeft: 'auto' }}
                        onClick={async () => { if (await confirm('ДС проверены — отправить пакет бухгалтеру в 1С?')) call(() => api.post(`/master-deals/${m.code}/agreed`, {}, auth())) }}>
                        ДС проверены → в 1С</button>
                    </>
                  )}
                  {!m.issued_ds && (
                    <button type="button" disabled={busy} style={{ ...primaryBtn, background: 'var(--bg-card)', color: 'var(--text-secondary)', border: '1px solid var(--border-card)' }}
                      onClick={async () => { if (await confirm('Удалить черновики ДС пакета и вернуться к правке раскладки?', { danger: true })) call(() => api.post(`/master-deals/${m.code}/revert`, {}, auth())) }}>
                      Вернуть в раскладку</button>
                  )}
                </>
              ) : (
                <>
                  {why.length ? (
                    <span style={{ fontSize: 12.5, color: 'var(--warning-text)' }}>Перейти нельзя: {why.join(', ')}</span>
                  ) : (
                    <span style={{ fontSize: 12.5, color: 'var(--income-fg)' }}>
                      Раскладка готова · {lay.ds.length} ДС, {lay.upd_count} {plural(lay.upd_count, ['комплект', 'комплекта', 'комплектов'])}, {rub2(lay.total_net)} до НДС</span>
                  )}
                  <span style={{ marginLeft: 'auto', fontSize: 11.5, color: 'var(--text-faint)' }}>Номер ДС занимается при подтверждении в конструкторе ДС.</span>
                  <button type="button" data-act="main" data-step-target="to-annex" disabled={!!why.length || busy} style={{ ...primaryBtn, opacity: why.length ? 0.5 : 1, cursor: why.length ? 'not-allowed' : 'pointer' }}
                    onClick={async () => {
                      setBusy(true); setErr('')
                      try {
                        const r = await api.post(`/master-deals/${m.code}/to-annex`, {}, auth())
                        apply(r.data)
                        if (r.data.annexes?.[0]) router.push(`/directory/annexes/${r.data.annexes[0].id}`)
                      } catch (e) { setErr(detailText(e, 'Не удалось создать ДС')) } finally { setBusy(false) }
                    }}>В конструктор ДС →</button>
                </>
              )}
    </>
  )

  return (
    <>
      <Head><title>{`Закрытие ${m.code}`} · Аккаунты | SIMB-AD ERP</title></Head>
      <Navbar asPath={navPath} />
      {/* .navy-scr — единый вид мастер-сделки в NAVY: карточка, реестр и «Документы» «Моих сделок» (navy.css, 18.11.2026) */}
      <div className="navy-scr md-card" style={{ minHeight: '100vh', background: 'var(--page-bg) fixed' }}>
      <div style={{ maxWidth: 1600, margin: '0 auto', padding: '18px 24px 40px', fontFamily: UI }}>
        <MasterHeader m={m} locked={locked} busy={busy}
          canEdit={mayEdit} onApply={apply}
          onScans={() => document.querySelector('[data-scans]')?.scrollIntoView({ behavior: 'smooth', block: 'center' })}
          onAdd={(c) => call(() => api.post(`/master-deals/${m.code}/deals`, { deal_id: c.id }, auth()))}
          onRebuild={() => setRebuild(true)}
          onDisband={async () => {
            // Пустой пакет уходит из реестра; ДС остаются документами договора с пометкой «расформирован».
            if (!await confirm(`Расформировать ${m.code}? Пустой пакет уйдёт из реестра, его ДС останутся в реестре с пометкой «расформирован». Номер ДС не освобождается — он в документе.`, { danger: true, confirmLabel: 'Расформировать' })) return
            setBusy(true); setErr('')
            try {
              await api.post(`/master-deals/${m.code}/disband`, {}, auth())
              window.location.assign('/finance/master-deals')
            } catch (e) { setErr(detailText(e, 'Не удалось расформировать')) } finally { setBusy(false) }
          }}
          onRemove={async (d) => { if (await confirm(`Убрать ${d.code} из пакета ${m.code}?`, { danger: true })) call(() => api.delete(`/master-deals/${m.code}/deals/${d.id}`, auth())) }} />
        {!!err && <div style={{ marginBottom: 12, fontSize: 12.5, color: 'var(--danger-fg)' }}>{err}</div>}
        <div style={{ display: 'grid', gridTemplateColumns: '330px minmax(0,1fr)', gap: 16, alignItems: 'start' }}>
          <LayoutPanel m={m} draft={draft} preview={preview} locked={locked} busy={busy}
            onDraft={changeDraft}
            onSave={() => call(() => api.put(`/master-deals/${m.code}/settings`, draft, auth()))}
            onRevert={() => { setDraft(m.settings); setPreview(null) }}
            onStartNo={(no, word) => call(() => api.put(`/master-deals/${m.code}/start-no`,
              word === undefined ? { no } : { no, annex_word: word }, auth()))}
            onTakePrev={() => changeDraft({ ...m.prev.settings, moved: [] })}
            onTakeDs={(annexId) => call(() => api.post(`/master-deals/${m.code}/take-ds`, { annex_id: annexId }, auth()))} />
          <div>
            {!m.deals.length ? (
              <div style={{ ...CARD, padding: 28, border: '1px dashed var(--border-hover)', boxShadow: 'none', color: 'var(--text-muted)', textAlign: 'center' }}>
                ДС пока не из чего собрать — добавьте сделку в пакет.</div>
            ) : !lay.lines ? (
              <div style={{ ...CARD, padding: 28, border: '1px dashed var(--border-hover)', boxShadow: 'none', color: 'var(--text-muted)', textAlign: 'center' }}>
                Нет позиций для ДС.</div>
            ) : (
              <>
                <div style={{ marginBottom: 14 }}><ScansPanel m={m} picked={picked} setPicked={setPicked} canEdit={mayEdit} onChanged={apply} /></div>
                {lay.ds.map(ds => (
                  <DsCard key={ds.kind} ds={ds} vat={lay.vat_rate} locked={locked} moved={draft.moved || []}
                    separate={draft.addons_mode === 'separate' && lay.has_paid_extras} flash={flash} onMove={toggleMove}
                    doc={docOf(m, ds)} code={m.code} onPick={pickScan} canEdit={mayEdit} onDone={apply} onRefresh={() => setRefreshing(true)} mayRefresh={!!m.may_refresh} atStart={!!m.issue?.start?.phase}
                    basis={(m.upds || []).filter(u => u.annex_id === docOf(m, ds)?.annex_id)} busy={busy} onBasis={apply} />
                ))}
              </>
            )}
            <IssuePanel m={m} footer={docsRow} />
            {refreshing && (
              <ChangesModal title="Обновить ДС и комплекты из сделки" applyLabel="Обновить" onClose={() => setRefreshing(false)}
                load={loadRefresh} apply={async (reason) => apply((await api.post(`/master-deals/${m.code}/refresh`, reason ? { reason } : {}, auth())).data)} />
            )}
            {rebuild && (
              <RebuildPack m={m} busy={busy} onClose={() => setRebuild(false)}
                onSave={async (ids, reason) => {
                  setBusy(true); setErr('')
                  try {
                    apply((await api.post(`/master-deals/${m.code}/rebuild`, { deal_ids: ids, reason }, auth())).data)
                    setRebuild(false)
                  } catch (e) { setErr(detailText(e, 'Не удалось пересобрать')) } finally { setBusy(false) }
                }} />
            )}
            {/* ДС на старте (02.11.2026): пакет одной сделки, раскладка по МП, после подтверждения ждёт итоговой сверки. */}
            {!!m.issue?.start?.phase && (
              <Note tone="info" style={{ marginBottom: 14 }}>
                <b>ДС на старте</b> — на план по медиаплану, одна сделка. После подтверждения пакет ждёт итоговой сверки; «Отправить в ДО»
                вернёт его сюда, и он закроется по факту: ДС, ещё не ушедший клиенту, пересоберётся с тем же номером.
              </Note>
            )}
            {/* Первичный ДС пакета (выпущен на старте на план, владелец 16.10.2026): не ушёл клиенту — пересоберём его по факту с тем же
                номером; подписан — не трогаем, закрываем по факту, расхождение видно. Подпись перепроверяется при нажатии. */}
            {!!m.primary && (
              m.primary.error ? <Note tone="bad" style={{ marginBottom: 14 }}>{m.primary.error}</Note>
                : m.primary.branch === 'signed' ? (
                  <Note tone="warn" style={{ marginBottom: 14 }}>
                    <b>Первичный {m.primary.number} подписан</b> ({m.primary.source}) на {rub2(m.primary.gross)} с НДС — ДС не трогаем.
                    Закрываем по факту {rub2(m.primary.closing_gross)}
                    {m.primary.diff < 0 ? `, недокрут ${rub2(m.primary.diff)}` : ''}. Комплекты УПД привяжутся к этому ДС.
                    {m.primary.conflict && <b> Источники подписи расходятся — проверьте.</b>}
                  </Note>
                ) : (
                  <Note tone="ok" style={{ marginBottom: 14 }}>
                    <b>Первичный {m.primary.number} не подписан</b> ({m.primary.source}) — важен только номер: при «В конструктор ДС» он
                    пересоберётся по факту ({rub2(m.primary.closing_gross)} с НДС), номер и дата сохранятся. Если он уже у клиента —
                    сначала отметьте подпись или отзовите его.
                  </Note>
                )
            )}
            {/* ДС пакета: с «выставления» — нижней строкой панели «Выставление» (владелец 19.10.2026: «эти 2 блока в один»), до — своей карточкой */}
            {/* NAVY: нижняя строка действия — контрастный блок, закрывает страницу так же, как полоса стадий открывает (README §2) */}
            {!issueShown && <div data-tone={bottomTone} data-acc-now="" style={{ ...CARD, display: 'flex', alignItems: 'center', gap: 14, padding: '14px 18px', flexWrap: 'wrap' }}>{docsRow}</div>}
          </div>
        </div>
      </div>
      </div>
    </>
  )
}

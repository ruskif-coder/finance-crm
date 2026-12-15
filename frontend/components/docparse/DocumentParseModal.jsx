// Модалка разбора документа для формы операции (владелец 15.12.2026).
// Показывает, что именно разобралось и какие поля операции будут заполнены; ничего не
// сохраняет — подтверждение только заполняет форму, сохраняет её человек кнопкой сохранения.
import { Modal, btn, primaryBtn, MONO, CAP, th, td } from '@/components/salesTableKit'
import { Cube } from '@/components/LogoLoader'
import { fmtFull, fmtDateFull } from '@/lib/salesFormat'
import { PLAN_STATUS } from '@/lib/docparse'

function Info({ label, children }) {
  return (
    <div style={{ minWidth: 0 }}>
      <div style={{ fontFamily: MONO, fontSize: 10, letterSpacing: '0.08em', textTransform: 'uppercase', color: 'var(--text-faint)', marginBottom: 3 }}>{label}</div>
      <div style={{ fontSize: 13, color: 'var(--text-primary)', lineHeight: 1.35, overflowWrap: 'anywhere' }}>{children}</div>
    </div>
  )
}

function Warnings({ items }) {
  if (!items || !items.length) return null
  return (
    <div style={{ border: '1px solid var(--warning-border)', background: 'var(--warning-bg)', borderRadius: 10, padding: '9px 12px', marginBottom: 12 }}>
      {items.map((w, i) => (
        <div key={i} style={{ fontSize: 12.5, color: 'var(--warning-fg)', lineHeight: 1.45 }}>• {w}</div>
      ))}
    </div>
  )
}

function ItemsTable({ items }) {
  if (!items || !items.length) return null
  return (
    <div style={{ border: '1px solid var(--border-card)', borderRadius: 10, overflow: 'hidden' }}>
      <div style={{ maxHeight: 190, overflowY: 'auto' }}>
        <table style={{ width: '100%', borderCollapse: 'collapse', tableLayout: 'fixed' }}>
          <thead>
            <tr style={{ background: 'var(--bg-subtle)' }}>
              <th style={{ ...th, width: 42 }}>№</th>
              <th style={th}>Позиция</th>
              <th style={{ ...th, width: 120, textAlign: 'right' }}>Сумма</th>
            </tr>
          </thead>
          <tbody>
            {items.map((it, i) => (
              <tr key={i}>
                <td style={{ ...td, fontFamily: MONO, color: 'var(--text-muted)' }}>{it.no || i + 1}</td>
                <td style={{ ...td, overflowWrap: 'anywhere' }}>{it.description || '—'}</td>
                <td style={{ ...td, fontFamily: MONO, textAlign: 'right', whiteSpace: 'nowrap' }}>{fmtFull(it.total ?? it.sum)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

function Ready({ data }) {
  const doc = data.document || {}
  const s = data.suggest || {}
  const items = doc.items || []
  const rows = [
    ['Статус', `${PLAN_STATUS} · дата и банк очистятся`],
    ['Списание', s.expense != null ? fmtFull(s.expense) : 'не распознано — останется как есть'],
    ['НДС', s.vat_rate != null ? `${s.vat_rate}%` : 'не распознан — останется как есть'],
    ['Контрагент', data.counterparty?.name || 'не найден — выбери вручную'],
    ['Статья', data.article?.name ? `${data.article.name} · по умолчанию` : 'не задана — выбери вручную'],
    ['№ счёта', s.invoice || '—'],
    ['Дата счёта', s.invoice_date ? fmtDateFull(s.invoice_date) : '—'],
    ['Период', s.period || 'не указан — выбери вручную'],
    ['Описание', s.description || '—'],
    ['Документ', 'ссылка/файл остаются в операции'],
  ]
  return (
    <>
      <Warnings items={data.warnings} />
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', gap: '12px 18px' }}>
        <Info label="Поставщик">
          {data.supplier?.name || '—'}
          {data.supplier?.inn ? <span style={{ color: 'var(--text-muted)' }}> · ИНН {data.supplier.inn}</span> : null}
        </Info>
        <Info label="Покупатель">{data.buyer?.name || '—'}</Info>
        <Info label="Документ">
          {doc.kind || '—'}{doc.number ? ` № ${doc.number}` : ''}{doc.date ? ` от ${fmtDateFull(doc.date)}` : ''}
          {doc.parse_status === 'partial' ? ' · разобран частично' : ''}
        </Info>
        <Info label="Сумма и НДС">
          {doc.total != null ? fmtFull(doc.total) : '—'}
          {doc.vat != null ? <span style={{ color: 'var(--text-muted)' }}> · НДС {fmtFull(doc.vat)}</span> : null}
        </Info>
      </div>
      {!!items.length && (
        <div style={{ marginTop: 14 }}>
          <div style={CAP}>Позиции счёта · {doc.items_count ?? items.length}</div>
          <ItemsTable items={items} />
          {doc.items_count > items.length && <div style={{ fontSize: 11.5, color: 'var(--text-faint)', marginTop: 5 }}>Показаны первые {items.length} из {doc.items_count}</div>}
        </div>
      )}
      <div style={{ marginTop: 14 }}>
        <div style={CAP}>Что будет в операции</div>
        <div style={{ border: '1px solid var(--border-card)', borderRadius: 10, overflow: 'hidden' }}>
          {rows.map(([k, v], i) => (
            <div key={k} style={{ display: 'grid', gridTemplateColumns: '150px minmax(0, 1fr)', gap: 10, padding: '7px 11px', borderTop: i ? '1px solid var(--border-row)' : 'none', fontSize: 12.5 }}>
              <span style={{ color: 'var(--text-muted)' }}>{k}</span>
              <span style={{ color: 'var(--text-primary)', overflowWrap: 'anywhere' }}>{v}</span>
            </div>
          ))}
        </div>
        <div style={{ fontSize: 11.5, color: 'var(--text-faint)', marginTop: 6 }}>Поля можно поправить в форме после подтверждения; операция сохранится только по кнопке сохранения.</div>
      </div>
    </>
  )
}

export default function DocumentParseModal({ state, onClose, onRetry, onConfirm }) {
  const status = state?.status || 'loading'
  const ready = status === 'ready' && state?.data
  let footer
  if (status === 'loading') {
    footer = <button type="button" onClick={onClose} style={btn(false)}>Отмена</button>
  } else if (!ready) {
    footer = <>
      {onRetry && <button type="button" onClick={onRetry} style={btn(false)}>Повторить</button>}
      <button type="button" onClick={onClose} style={{ ...btn(false), marginLeft: 'auto' }}>Закрыть</button>
    </>
  } else {
    footer = <>
      <button type="button" onClick={onConfirm} style={primaryBtn}>Заполнить операцию</button>
      <button type="button" onClick={onClose} style={btn(false)}>Отмена</button>
      <span style={{ marginLeft: 'auto', fontSize: 11.5, color: 'var(--text-muted)' }}>Поля можно поправить в форме</span>
    </>
  }
  return (
    <Modal title="Разобрать счёт" width={860} onClose={onClose} footer={footer}
      summary="Проверь, что разобралось, и подтверди — поля операции заполнятся только после этого">
      {state?.label && (
        <div style={{ fontFamily: MONO, fontSize: 11, color: 'var(--text-faint)', overflowWrap: 'anywhere', marginBottom: 10 }}>
          <span style={{ color: 'var(--text-muted)' }}>{state.source === 'file' ? 'Файл: ' : 'Ссылка: '}</span>{state.label}
        </div>
      )}
      {status === 'loading' && (
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '18px 4px', fontSize: 13, color: 'var(--text-secondary)' }}>
          <Cube variant="spinner" size={18} />
          Читаем и разбираем документ…
        </div>
      )}
      {status !== 'loading' && !ready && (
        <>
          <div style={{ border: '1px solid var(--danger-border)', background: 'var(--danger-tint)', color: 'var(--danger-fg)', borderRadius: 10, padding: '10px 12px', fontSize: 13, lineHeight: 1.45 }}>
            {state?.error || 'Не удалось разобрать документ'}
          </div>
          <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 8 }}>Поля операции не изменились.</div>
        </>
      )}
      {ready && <Ready data={state.data} />}
    </Modal>
  )
}

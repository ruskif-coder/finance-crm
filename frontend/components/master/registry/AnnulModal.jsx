/**
 * Аннулирование по API: скачать XML предложения, подписать его вне системы и отправить
 * подписанный XML + .sig через PostMessagePatch. Подпись в систему не попадает надолго.
 */
import { useEffect, useState } from 'react'
import { Modal, btn, btnSm, MONO } from '@/components/salesTableKit'
import { downloadFile } from '@/lib/download'
import api, { auth } from '@/lib/api'
import { detailText } from '@/lib/loadError'

const readB64 = (file) => new Promise((resolve, reject) => {
  const r = new FileReader()
  r.onload = () => resolve(String(r.result).split(',')[1] || '')
  r.onerror = reject
  r.readAsDataURL(file)
})

export default function AnnulModal({ m, onClose, onDone }) {
  const [docs, setDocs] = useState([])
  const [docId, setDocId] = useState('')
  const [loading, setLoading] = useState(true)
  const [xml, setXml] = useState(null)
  const [sig, setSig] = useState(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')

  useEffect(() => {
    // В реестре `m` — строка списка, а не полная карточка: `edo_docs` в ней нет.
    // Документы с EntityId берём тем же запросом, что и модалка выбора.
    api.get(`/master-deals/${m.code}/edo/annul/options`, auth())
      .then(r => {
        const ds = (r.data.documents || []).filter(d => d.entity_id)
        setDocs(ds)
        setDocId(ds[0]?.id || '')
        setLoading(false)
      })
      .catch(e => { setErr(detailText(e, 'Не удалось получить документы пакета')); setLoading(false) })
  }, [m.code])

  const download = () => {
    if (!docId) return
    downloadFile(`/master-deals/${m.code}/edo/annul/${docId}/xml`, null, setErr)
  }
  const send = async () => {
    if (!docId || !xml || !sig) { setErr('Нужны XML и файл подписи'); return }
    setBusy(true); setErr('')
    try {
      const [content, signature] = await Promise.all([readB64(xml), readB64(sig)])
      await api.post(`/master-deals/${m.code}/edo/annul/${docId}/patch`, { content, signature }, auth())
      await Promise.resolve(onDone?.())
      onClose()
    } catch (e) { setErr(detailText(e, 'Аннулирование не отправлено')) } finally { setBusy(false) }
  }

  return (
    <Modal title={`Аннулирование · ${m.code}`} width={640} onClose={onClose}
      summary="1) скачайте XML, 2) подпишите его своей ЭЦП, 3) загрузите XML и файл подписи"
      footer={<>
        <span style={{ marginRight: 'auto', fontSize: 11.5, color: 'var(--text-muted)' }}>Подпись делает владелец — в системе сертификата нет</span>
        <button style={btn(false)} disabled={busy} onClick={onClose}>Закрыть</button>
        <button style={{ ...btn(true), opacity: busy || !xml || !sig ? 0.6 : 1 }} disabled={busy || !xml || !sig} onClick={send}>
          {busy ? 'Отправляю…' : 'Отправить в Диадок'}
        </button>
      </>}>
      {loading && <div style={{ padding: 18, color: 'var(--text-faint)' }}>Загружаем документы пакета…</div>}
      {!loading && !docs.length && <div style={{ padding: 18, color: 'var(--text-faint)' }}>В сообщении нет документов с EntityId</div>}
      {!!docs.length && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <label style={{ fontSize: 12, color: 'var(--text-secondary)' }}>Документ
            <select value={docId} onChange={e => setDocId(e.target.value)} style={{ marginLeft: 8, ...btnSm(false), padding: '5px 8px' }}>
              {docs.map(d => <option key={d.id} value={d.id}>{d.kind} · {d.label} · {d.state}</option>)}
            </select>
          </label>
          <button style={btnSm(false)} onClick={download}>↓ Скачать XML предложения</button>
          <label style={{ fontSize: 12, color: 'var(--text-secondary)' }}>Подписанный XML
            <input type="file" accept=".xml,application/xml" onChange={e => setXml(e.target.files?.[0] || null)} style={{ marginLeft: 8 }} />
          </label>
          <label style={{ fontSize: 12, color: 'var(--text-secondary)' }}>Файл подписи .sig
            <input type="file" onChange={e => setSig(e.target.files?.[0] || null)} style={{ marginLeft: 8 }} />
          </label>
          {!!err && <div style={{ fontSize: 12, color: 'var(--danger-fg)' }}>⚠ {err}</div>}
        </div>
      )}
    </Modal>
  )
}

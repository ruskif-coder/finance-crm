// Справочник «Банки и счета» для экранов денег: один запрос и плоский список счетов для селектов.
import { useCallback, useEffect, useState } from 'react'
import api, { auth } from '@/lib/http'
import { detailText } from '@/lib/loadError'

export const flattenAccounts = (banks) => (banks || []).flatMap((b) => (b.accounts || [])
  .filter((a) => a.is_active !== false)
  .map((a) => ({ ...a, bank: b.name, bank_color: b.color, value: a.id, label: `${b.name} · ${a.name}` })))

export default function useBanks({ active = true } = {}) {
  const [banks, setBanks] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const load = useCallback(() => {
    setLoading(true); setError('')
    api.get(`/banks${active ? '?active=1' : ''}`, auth())
      .then((r) => setBanks(r.data.banks || []))
      .catch((e) => setError(detailText(e, 'Банки не загрузились')))
      .finally(() => setLoading(false))
  }, [active])
  useEffect(() => { load() }, [load])
  return { banks, loading, error, reload: load }
}

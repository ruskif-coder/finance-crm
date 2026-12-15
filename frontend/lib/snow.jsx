// Новогодний снегопад: общий флаг с сервера + личная видимость в браузере.
//
// Общий флаг (`company_settings.snow_enabled`) переключает администратор кнопкой «нг вкл» на
// «Статусе системы». Личный переключатель в меню профиля рядом с темами только прячет снег в
// этом браузере: сама возможность снега — общая. Без запроса к серверу снег не включается.
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import api, { auth } from '@/lib/http'

export const SNOW_KEY = 'snow'
const SNOW_EVENT = 'sim-snow'
const SNOW_POLL_MS = 60000

/** Личная настройка: снег показывается, пока её не выключили. */
export function readSnowPref() {
  try { return localStorage.getItem(SNOW_KEY) !== 'off' } catch { return true }
}

/** Личная настройка: сразу применяется ко всем подписанным компонентам и переживает перезагрузку. */
export function writeSnowPref(on) {
  try {
    if (on) localStorage.removeItem(SNOW_KEY)
    else localStorage.setItem(SNOW_KEY, 'off')
  } catch { /* приватный режим — до перезагрузки */ }
  if (typeof window !== 'undefined') window.dispatchEvent(new Event(SNOW_EVENT))
}

const NOOP = () => {}
const SnowCtx = createContext({
  globalOn: false, prefOn: true, ready: false, visible: false,
  setPrefOn: NOOP, setGlobalOn: () => Promise.resolve(false),
})

export function SnowProvider({ children }) {
  const [globalOn, setGlobalOnState] = useState(false)
  const [prefOn, setPrefOnState] = useState(true)
  const [ready, setReady] = useState(false)

  const refresh = useCallback(() => {
    if (typeof window === 'undefined') return
    api.get('/system/snow')
      .then(r => { setGlobalOnState(!!r.data?.on); setReady(true) })
      .catch(() => setReady(true))
  }, [])

  useEffect(() => {
    setPrefOnState(readSnowPref())
    // Печать и PDF-сайдкар: окно без пользовательской сессии, снег здесь не нужен.
    if (window.__PRINT__) { setReady(true); return undefined }
    refresh()
    const onPref = () => setPrefOnState(readSnowPref())
    const onStorage = (e) => { if (!e.key || e.key === SNOW_KEY) onPref() }
    const onFocus = () => refresh()
    const onVisible = () => { if (!document.hidden) refresh() }
    window.addEventListener(SNOW_EVENT, onPref)
    window.addEventListener('storage', onStorage)
    window.addEventListener('focus', onFocus)
    document.addEventListener('visibilitychange', onVisible)
    // Раз в минуту — чтобы включённый админом снег появился и у тех, кто не перезагружал страницу.
    const id = setInterval(() => { if (!document.hidden) refresh() }, SNOW_POLL_MS)
    return () => {
      clearInterval(id)
      window.removeEventListener(SNOW_EVENT, onPref)
      window.removeEventListener('storage', onStorage)
      window.removeEventListener('focus', onFocus)
      document.removeEventListener('visibilitychange', onVisible)
    }
  }, [refresh])

  // Новогодние логотипы в шапке: CSS читает data-ng на <html>. Флаг общий, личный тумблер снега
  // сюда не входит — лого меняется у всех, пока режим включён.
  useEffect(() => {
    const el = document.documentElement
    if (globalOn) el.setAttribute('data-ng', '1')
    else el.removeAttribute('data-ng')
    return () => el.removeAttribute('data-ng')
  }, [globalOn])

  const setPrefOn = useCallback((on) => {
    writeSnowPref(on)
    setPrefOnState(on)
  }, [])

  const setGlobalOn = useCallback(async (on) => {
    const r = await api.put('/system/snow', { on }, auth())
    const v = !!r.data?.on
    setGlobalOnState(v)
    setReady(true)
    return v
  }, [])

  const value = useMemo(() => ({
    globalOn, prefOn, ready, visible: globalOn && prefOn, setPrefOn, setGlobalOn,
  }), [globalOn, prefOn, ready, setPrefOn, setGlobalOn])

  return <SnowCtx.Provider value={value}>{children}</SnowCtx.Provider>
}

export function useSnow() {
  return useContext(SnowCtx)
}

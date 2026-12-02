import api, { auth } from './http'

// ── Скачивание файла: ОДНА точка на все экраны ───────────────────────────────
//
// Раньше каждый экран сам создавал <a download>, сам разбирал Content-Disposition и
// сам придумывал запасное имя. Копий набралось семь, и половина подставляла заглушку
// ПОВЕРХ правильного имени, которое прислал сервер: документ договора площадки уезжал
// на диск как «contract» — без расширения, то есть файл, который не открыть двойным
// щелчком.
//
// Правило имени одно и живёт здесь: явно переданное → имя от сервера → 'file'.

// Имя файла из Content-Disposition. Сначала `filename*` (UTF-8, кириллица), потом
// обычный `filename` — так его и отдаёт бэкенд (см. annexes.py, publishers.py).
export function filenameFromResponse(r) {
  const cd = r?.headers?.['content-disposition'] || ''
  const star = /filename\*=UTF-8''([^;]+)/i.exec(cd)
  if (star) { try { return decodeURIComponent(star[1]) } catch (e) { /* битая кодировка */ } }
  const plain = /filename="?([^";]+)"?/i.exec(cd)
  return plain ? plain[1] : ''
}

// Сохранить уже полученный blob под именем. Ссылку на объект обязательно освобождаем:
// без revokeObjectURL blob висит в памяти вкладки до перезагрузки страницы.
export function saveBlob(blob, name) {
  const href = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = href
  a.download = name || 'file'
  document.body.appendChild(a)     // часть браузеров не кликает по элементу вне дерева
  a.click()
  a.remove()
  URL.revokeObjectURL(href)
}

// Сохранить ответ axios (responseType:'blob'): имя берём у сервера, если своего нет.
export function saveResponse(r, name) {
  saveBlob(r.data, name || filenameFromResponse(r))
}

// Скачать по адресу. Возвращает true/false — вызывающий снимает свой индикатор.
// onError позволяет экрану показать отказ по-своему (плашка вместо alert).
export async function downloadFile(url, name, onError) {
  try {
    const r = await api.get(url, { ...auth(), responseType: 'blob' })
    saveResponse(r, name)
    return true
  } catch (e) {
    // Отказ приходит блобом, а не JSON, потому что запрос просил blob. Без чтения тела
    // на экране оказывается общее «не удалось», хотя сервер прислал, ЧЕГО не хватает —
    // так выгрузка ДС молчала бы о незаполненных реквизитах подписанта.
    let msg = 'Не удалось скачать файл'
    try { msg = JSON.parse(await e.response.data.text()).detail || msg } catch (_) { /* тело не JSON */ }
    if (onError) onError(msg); else console.error('Скачивание:', msg)
    return false
  }
}

// Скачать файл и попутно положить его в буфер обмена (02.12.2026, снимок РК).
//
// Почему копирование вызывается ДО ожидания загрузки: браузер считает жест клика
// израсходованным после первого await, и `navigator.clipboard.write` откажет. Поэтому
// пишем сразу, отдавая ClipboardItem промис на blob, — а скачивание стартует, как только
// blob придёт. Два действия друг от друга не зависят: не умеет копировать (Firefox) —
// файл всё равно скачается.
export async function downloadAndCopy(url, name, onError) {
  const p = api.get(url, { ...auth(), responseType: 'blob' })
  let copied = null
  try {
    const canCopy = typeof navigator !== 'undefined' && navigator.clipboard
      && typeof navigator.clipboard.write === 'function' && typeof ClipboardItem !== 'undefined'
    if (canCopy) {
      copied = navigator.clipboard.write([
        new ClipboardItem({ 'image/png': p.then(r => r.data) }),
      ]).catch(() => null)      // отказ буфера не должен всплывать ошибкой страницы
    }
  } catch (_) { copied = null }        // нет ClipboardItem или отказ политики — не беда

  try {
    const r = await p
    saveResponse(r, name)
    if (copied) await copied.catch(() => {})
    return true
  } catch (e) {
    let msg = 'Не удалось скачать файл'
    try { msg = JSON.parse(await e.response.data.text()).detail || msg } catch (_) { /* тело не JSON */ }
    if (onError) onError(msg); else console.error('Скачивание:', msg)
    return false
  }
}

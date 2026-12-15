// Новогодний снегопад поверх интерфейса. Включается общим флагом (см. lib/snow.jsx),
// рисуется одним canvas: без библиотек, без React-рендера на каждый кадр.
//
// Слой лежит выше контента, но ниже выпадашек и модалок: снег не мешает читать и не ловит клики.
// Размер холста ограничен по числу пикселей — на 4K-экране он не тянет 8K-буфер.
// «Меньше движения» в системе: кадры не запускаются; переключение настройки на лету тоже учтено.
import { useEffect, useRef } from 'react'
import { Z } from '@/components/salesTableKit'
import { useSnow } from '@/lib/snow'

const SPRITE = 64
const MAX_CANVAS_PX = 2600000
const MAX_DPR = 2
const SNOW_MIN = 26
const SNOW_MAX = 90

/** Цвет снега — токен темы: на светлых темах синеватый, на тёмных белый. */
function readSnowRgb() {
  const raw = getComputedStyle(document.documentElement).getPropertyValue('--snow-rgb')
  const nums = raw.match(/\d+/g)
  return nums && nums.length >= 3 ? nums.slice(0, 3).join(', ') : '120, 145, 200'
}

/** Мягкая круглая снежинка: центр ярче, края растворяются в прозрачность. */
function makeDot(rgb) {
  const c = document.createElement('canvas')
  c.width = SPRITE
  c.height = SPRITE
  const g = c.getContext('2d')
  const m = SPRITE / 2
  const grad = g.createRadialGradient(m, m, 0, m, m, m)
  grad.addColorStop(0, `rgba(${rgb}, .95)`)
  grad.addColorStop(.38, `rgba(${rgb}, .5)`)
  grad.addColorStop(1, `rgba(${rgb}, 0)`)
  g.fillStyle = grad
  g.beginPath()
  g.arc(m, m, m, 0, Math.PI * 2)
  g.fill()
  return c
}

/** Крупная снежинка-звёздочка с шестью лучами и веточками. */
function makeCrystal(rgb) {
  const c = document.createElement('canvas')
  c.width = SPRITE
  c.height = SPRITE
  const g = c.getContext('2d')
  const m = SPRITE / 2
  g.translate(m, m)
  g.strokeStyle = `rgba(${rgb}, .9)`
  g.lineWidth = 2.2
  g.lineCap = 'round'
  const r = SPRITE * 0.4
  for (let i = 0; i < 6; i++) {
    g.save()
    g.rotate(Math.PI / 3 * i)
    g.beginPath()
    g.moveTo(0, 0)
    g.lineTo(0, -r)
    g.stroke()
    g.beginPath()
    g.moveTo(0, -r * 0.55)
    g.lineTo(r * 0.2, -r * 0.78)
    g.stroke()
    g.beginPath()
    g.moveTo(0, -r * 0.55)
    g.lineTo(-r * 0.2, -r * 0.78)
    g.stroke()
    g.beginPath()
    g.moveTo(0, -r * 0.8)
    g.lineTo(r * 0.13, -r * 0.95)
    g.stroke()
    g.beginPath()
    g.moveTo(0, -r * 0.8)
    g.lineTo(-r * 0.13, -r * 0.95)
    g.stroke()
    g.restore()
  }
  g.fillStyle = `rgba(${rgb}, .95)`
  g.beginPath()
  g.arc(0, 0, 2, 0, Math.PI * 2)
  g.fill()
  return c
}

function makeFlake(w, h) {
  const depth = 0.35 + Math.random() * 0.65
  const crystal = Math.random() < 0.24
  return {
    x: Math.random() * w,
    y: Math.random() * h,
    size: crystal ? 7 + depth * 12 : 2.4 + depth * 5 + Math.random() * 2,
    speed: 14 + depth * 34,
    drift: (Math.random() - 0.5) * 14,
    sway: 3 + depth * 8,
    freq: 0.35 + Math.random() * 0.7,
    phase: Math.random() * Math.PI * 2,
    rot: Math.random() * Math.PI * 2,
    spin: crystal ? (Math.random() - 0.5) * 0.7 : 0,
    crystal,
    alpha: (crystal ? 0.28 : 0.2) + depth * (crystal ? 0.34 : 0.32),
  }
}

export default function Snowfall() {
  const ref = useRef(null)
  const { visible } = useSnow()

  useEffect(() => {
    const canvas = ref.current
    if (!visible || !canvas || window.__PRINT__) return undefined
    const ctx = canvas.getContext('2d')
    if (!ctx) return undefined

    const mq = window.matchMedia('(prefers-reduced-motion: reduce)')
    let dot = makeDot(readSnowRgb())
    let crystal = makeCrystal(readSnowRgb())
    let w = 0
    let h = 0
    let flakes = []
    let raf = 0
    let running = false
    let last = 0
    let resizeTimer = 0

    const resize = () => {
      w = window.innerWidth
      h = window.innerHeight
      if (!w || !h) return
      // Буфер холста ограничен площадью: на 4K снег мягкий, растяжка не видна.
      let dpr = Math.min(window.devicePixelRatio || 1, MAX_DPR)
      dpr = Math.max(0.4, Math.min(dpr, Math.sqrt(MAX_CANVAS_PX / (w * h))))
      canvas.width = Math.round(w * dpr)
      canvas.height = Math.round(h * dpr)
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
      const count = Math.min(SNOW_MAX, Math.max(SNOW_MIN, Math.round((w * h) / 24000)))
      flakes = Array.from({ length: count }, () => makeFlake(w, h))
    }

    const frame = (now) => {
      if (!running) return
      const dt = Math.min(0.05, Math.max(0, (now - last) / 1000))
      last = now
      const t = now / 1000
      ctx.clearRect(0, 0, w, h)
      for (const f of flakes) {
        f.y += f.speed * dt
        f.x += f.drift * dt
        f.rot += f.spin * dt
        if (f.y > h + f.size + 20) {
          f.y = -f.size - 20
          f.x = Math.random() * w
        }
        if (f.x < -40) f.x = w + 40
        else if (f.x > w + 40) f.x = -40
        const x = f.x + Math.sin(f.phase + t * f.freq) * f.sway
        ctx.save()
        ctx.globalAlpha = f.alpha
        ctx.translate(x, f.y)
        ctx.rotate(f.rot)
        ctx.drawImage(f.crystal ? crystal : dot, -f.size / 2, -f.size / 2, f.size, f.size)
        ctx.restore()
      }
      raf = requestAnimationFrame(frame)
    }

    const start = () => {
      if (running || mq.matches) return
      running = true
      last = performance.now()
      raf = requestAnimationFrame(frame)
    }

    const stop = () => {
      running = false
      cancelAnimationFrame(raf)
    }

    const onMotion = () => {
      if (mq.matches) {
        stop()
        ctx.clearRect(0, 0, w, h)
      } else start()
    }

    const onResize = () => {
      clearTimeout(resizeTimer)
      resizeTimer = setTimeout(resize, 120)
    }

    const onTheme = () => {
      const rgb = readSnowRgb()
      dot = makeDot(rgb)
      crystal = makeCrystal(rgb)
    }

    const themeObs = new MutationObserver(onTheme)
    themeObs.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] })

    resize()
    start()
    window.addEventListener('resize', onResize)
    mq.addEventListener('change', onMotion)

    return () => {
      stop()
      clearTimeout(resizeTimer)
      window.removeEventListener('resize', onResize)
      mq.removeEventListener('change', onMotion)
      themeObs.disconnect()
    }
  }, [visible])

  if (!visible) return null
  return (
    <canvas ref={ref} aria-hidden="true" data-snow="" style={{
      position: 'fixed', inset: 0, width: '100%', height: '100%',
      pointerEvents: 'none', zIndex: Z.dropdown - 1,
    }} />
  )
}

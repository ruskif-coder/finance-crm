// PDF-сайдкар: headless Chromium (Playwright) рендерит нашу же страницу медиаплана
// в НАТИВНЫЙ (текстовый) PDF — выделяемый текст, встроенные шрифты, кириллица, вёрстка 1:1.
// Данные плана инжектируются в страницу (window.__MP_PLAN__), поэтому браузеру не нужен ни
// /api, ни токен: доступ уже проверил бэкенд, который единственный ходит в этот сервис.
const express = require('express');
const { chromium } = require('playwright');
const dns = require('dns').promises;
const { safePath, privateIp } = require('./guards');

const FRONTEND = process.env.FRONTEND_URL || 'http://frontend:3000';
const PORT = process.env.PORT || 3001;

const app = express();
// /banner-check везёт файлы баннера в запросе (проверка на отправке, 16.11.2026) — ему свой предел, остальным прежний.
const jsonSmall = express.json({ limit: '8mb' });
const jsonBanner = express.json({ limit: '20mb' });
app.use((req, res, next) => (req.path === '/banner-check' ? jsonBanner : jsonSmall)(req, res, next));

let browser = null;
async function getBrowser() {
  if (browser && browser.isConnected()) return browser;
  browser = await chromium.launch({ args: ['--no-sandbox', '--disable-dev-shm-usage'] });
  return browser;
}

app.get('/health', (_req, res) => res.json({ ok: true }));

// Сайдкар печатает ЛЮБУЮ нашу страницу, а не только медиаплан (05.09.2026): под
// приложения к договору понадобился второй документ, и второй сервис ради этого заводить
// незачем — отличаются только адрес страницы и имя окна, куда кладутся данные.
//
// Старый вызов `{ plan }` продолжает работать как раньше: у медиаплана свои умолчания.
app.post('/render', async (req, res) => {
  const body = req.body || {};
  const plan = body.plan;
  const data = body.data !== undefined ? body.data : plan;
  if (data === undefined || data === null) return res.status(400).json({ error: 'data required' });
  const path = body.path || '/deals/mp/pdf/render';
  // Только свой относительный путь: «@хост/…» уводил браузер с нашего фронта на чужой хост (аудит 13.11.2026)
  if (!safePath(path)) return res.status(400).json({ error: 'path must be a relative path of our frontend' });
  const key = body.key || '__MP_PLAN__';
  const flag = body.flag || '__MP_RENDERED__';
  let ctx;
  try {
    const b = await getBrowser();
    ctx = await b.newContext();
    const page = await ctx.newPage();
    // инжектим данные ДО скриптов страницы — она читает их вместо API и токена
    await page.addInitScript(([k, d]) => { window.__PRINT__ = true; window[k] = d; }, [key, data]);
    await page.goto(`${FRONTEND}${path}`, { waitUntil: 'networkidle', timeout: 30000 });
    // Если флага нет — страница ушла на логин/не дождалась данных. Печатать её как документ нельзя.
    await page.waitForFunction((f) => window[f] === true, flag, { timeout: 15000 });
    await page.evaluate(() => (document.fonts ? document.fonts.ready : true));
    await page.waitForTimeout(400); // добить авто-подгонку zoom'ом
    // Колонтитул (21.10.2026: код мастер-сделки на каждом листе ДС) — колонтитулом принтера в нижнем поле страницы:
    // закреплённый элемент страницы ложится поверх текста. Только простой текст, экранируется здесь.
    const footer = typeof body.footer === 'string' ? body.footer.slice(0, 80) : '';
    const esc = (s) => s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const pdf = await page.pdf({
      format: 'A4', printBackground: true, preferCSSPageSize: true,
      margin: { top: '0', bottom: '0', left: '0', right: '0' },
      ...(footer ? {
        displayHeaderFooter: true, headerTemplate: '<span></span>',
        footerTemplate: `<div style="width:100%;padding:0 16mm;text-align:right;font-family:'Times New Roman',serif;font-size:8pt;color:#595959">${esc(footer)}</div>`,
      } : {}),
    });
    res.set('Content-Type', 'application/pdf').send(pdf);
  } catch (e) {
    console.error('render error:', e);
    res.status(500).json({ error: String(e && e.message || e) });
  } finally {
    if (ctx) await ctx.close().catch(() => {});
  }
});

// Снимок экрана в PNG (02.12.2026): владельцу нужен «скриншот расхлопа РК» из карточки сделки
// одного формата у всех. Механика та же, что у `/render`: данные инжектятся в страницу, она рисует
// макет без навигации, сайдкар снимает её целиком при фиксированной ширине.
// Ширина ограничена сверху: снимок шириной 4000 px весит мегабайты и не влезает в мессенджер.
app.post('/shot', async (req, res) => {
  const body = req.body || {};
  const data = body.data;
  if (data === undefined || data === null) return res.status(400).json({ error: 'data required' });
  const path = body.path || '/deals/__code__/campaign/render';
  if (!safePath(path)) return res.status(400).json({ error: 'path must be a relative path of our frontend' });
  const key = body.key || '__RK_SHOT__';
  const flag = body.flag || '__RK_SHOT_READY__';
  const width = Math.max(320, Math.min(2400, Number(body.width) || 1600));
  let ctx;
  try {
    const b = await getBrowser();
    ctx = await b.newContext({ viewport: { width, height: 900 }, deviceScaleFactor: 2 });
    const page = await ctx.newPage();
    await page.addInitScript(([k, d]) => { window.__PRINT__ = true; window[k] = d; }, [key, data]);
    await page.goto(`${FRONTEND}${path}`, { waitUntil: 'networkidle', timeout: 30000 });
    await page.waitForFunction((f) => window[f] === true, flag, { timeout: 15000 });
    await page.evaluate(() => (document.fonts ? document.fonts.ready : true));
    await page.waitForTimeout(400);
    // Снимок по содержимому: у страницы может остаться пустая полоса от min-height.
    const sel = typeof body.selector === 'string' && body.selector ? body.selector : '#shot';
    const el = await page.$(sel).catch(() => null);
    const png = el
      ? await el.screenshot({ type: 'png' })
      : await page.screenshot({ fullPage: true, type: 'png' });
    res.set('Content-Type', 'image/png').send(png);
  } catch (e) {
    console.error('shot error:', e);
    res.status(500).json({ error: String(e && e.message || e) });
  } finally {
    if (ctx) await ctx.close().catch(() => {});
  }
});

// Проверка доступности сайта настоящим браузером (владелец 30.09.2026): сайты с антиботом
// режут простой запрос бэкенда 401/403, а браузер проходит. Бэкенд зовёт сюда только
// адреса из своего списка площадок; принимаем лишь http(s). Внутренние адреса запрещены — и исходный, и любой запрос
// страницы после переадресаций (аудит 13.11.2026): адрес площадки правят люди, а сайдкар живёт в сети контейнеров.
async function hostIsPrivate(host) {
  try {
    const all = await dns.lookup(host, { all: true });
    return !all.length || all.some((a) => privateIp(a.address));
  } catch (e) {
    return true;
  }
}
const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36';
app.post('/probe', async (req, res) => {
  const { url, timeout_ms = 30000, wait_until = 'domcontentloaded' } = req.body || {};
  if (typeof url !== 'string' || !/^https?:\/\//i.test(url)) return res.status(400).json({ error: 'url http(s) required' });
  let u;
  try { u = new URL(url); } catch (e) { return res.status(400).json({ error: 'bad url' }); }
  if (u.username || u.password || await hostIsPrivate(u.hostname)) return res.status(400).json({ error: 'internal address refused' });
  let ctx;
  try {
    const b = await getBrowser();
    ctx = await b.newContext({ userAgent: UA, locale: 'ru-RU', ignoreHTTPSErrors: false });
    const page = await ctx.newPage();
    const seen = new Map();
    await page.route('**/*', async (route) => {
      let h;
      try { h = new URL(route.request().url()).hostname; } catch (e) { return route.abort(); }
      if (!seen.has(h)) seen.set(h, await hostIsPrivate(h));
      return seen.get(h) ? route.abort('blockedbyclient') : route.continue();
    });
    const resp = await page.goto(url, { waitUntil: wait_until, timeout: Math.min(Number(timeout_ms) || 30000, 60000) });
    res.json({ status: resp ? resp.status() : null, final_url: page.url(), title: (await page.title()).slice(0, 200) });
  } catch (e) {
    res.json({ status: null, error: String(e && e.message || e).slice(0, 300) });
  } finally {
    if (ctx) await ctx.close().catch(() => {});
  }
});

require('./banner_check').mount(app, getBrowser);   // проверка баннера из DSP (15.11.2026)

app.listen(PORT, () => console.log(`pdf-service listening on ${PORT}, frontend=${FRONTEND}`));

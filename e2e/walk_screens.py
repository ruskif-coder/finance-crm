# -*- coding: utf-8 -*-
"""Обход экранов браузером — ступень 1 автоматических проверок (владелец 27.10.2026).

Зачем: код собирается, сервер отдаёт 200, а страница падает в браузере при гидратации — ни pytest, ни сборка, ни curl этого
не видят (так уже падала карточка сделки 13.09.2026). Ручной прогон открывает только то, что правили; соседний экран, сломанный
общим компонентом, не открывает никто. Здесь — каждый экран карты `frontend/lib/nav.data.json`, вкладки настроек
(`components/SettingsTabs.js`) и образцы карточек с номером, под каждой переданной ролью, только тем, что роли разрешено.

Экран считается сломанным, если: упал JS (`pageerror`), в консоли ошибка, API ответил 5xx, на экране «Application error»,
обход выкинуло на страницу входа. Ничего не нажимает и не пишет — только открывает: данные стенда не трогаются.

Запуск — `bash e2e/run.sh [роли…]` (входы выпускает `backend/scripts/e2e_sessions.py`, браузер — образ Playwright)."""
import argparse
import json
import re
import sys
import time

from playwright.sync_api import sync_playwright

BASE = "https://localhost"
CRASH = ("Application error", "Unhandled Runtime Error", "This page could not be found")
# Шум, который не про наш код: отказ в доступе к необязательному запросу у роли без права — экран обязан пережить его сам
# Песочница баннеров — отдельный домен `sb.*` (sb.localhost / sb.simbad.pro), см. Caddyfile.
SANDBOX_RE = re.compile(r"https?://sb\.[^/\s]+/")
NOISE = (re.compile(r"status of 40[13]"), re.compile(r"favicon"), re.compile(r"Download the React DevTools"))
DETAIL = [("deal", "/sales/deals/{}", "sales_registry"), ("mp", "/accounts/mp/{}", "media_plans"),
          ("counterparty", "/directory/counterparties/{}", "counterparties"), ("publisher", "/publishers/{}", "dir_publishers"),
          ("annex", "/directory/annexes/{}", "annexes"), ("contract", "/directory/contracts/{}", "contracts"), ("campaign", "/traffic/campaign/{}", "traffic_dashboard"),
          ("master", "/accounts/master/{}", "master_deals")]


def screens(root: str, samples: dict) -> list:
    """[(адрес, право | None, только админу)] — карта навигации, вкладки настроек, карточки по образцам."""
    nav = json.load(open(f"{root}/frontend/lib/nav.data.json", encoding="utf-8"))
    out = [(it["href"], it.get("perm"), False) for s in nav["sections"] for it in s.get("items", [])]
    src = open(f"{root}/frontend/components/SettingsTabs.js", encoding="utf-8").read()
    for line in src.splitlines():
        m = re.search(r"href: '([^']+)'", line)
        if m:
            perm = re.search(r"perm: '([^']+)'", line)
            out.append((m.group(1), perm.group(1) if perm else None, "adminOnly: true" in line))
    out += [(path.format(samples[k]), perm, False) for k, path, perm in DETAIL if samples.get(k)]
    return list(dict.fromkeys(out))


def allowed(sess: dict, perm, admin_only: bool) -> bool:
    if sess["role"] == "admin":
        return True
    if admin_only:
        return False
    if not perm:
        return True
    return bool(json.loads(sess["storage"]["permissions"]).get(perm, {}).get("view"))


def visit(page, url: str, timeout: int) -> dict:
    errs = []
    notes = []

    def on_page(e):
        # Ошибка чужого баннера в рамке песочницы — не поломка экрана, а свойство креатива (на «Премодерации»
        # их показывают как раз затем, чтобы такое найти). Пишется заметкой, экран не краснеет.
        stack = getattr(e, "stack", "") or ""
        (notes if SANDBOX_RE.search(stack) else errs).append(f"JS: {e}")
    on_console = lambda m: (m.type == "error" and not any(n.search(m.text) for n in NOISE)              # noqa: E731
                            and errs.append(f"консоль: {m.text[:300]}"))
    on_resp = lambda r: ("/api/" in r.url and r.status >= 500 and errs.append(f"API {r.status}: {r.url[len(BASE):]}"))  # noqa: E731
    # Время каждого запроса к API (07.11.2026, владелец: «тесты страниц на скорость, что ещё подвисает»): от отправки до
    # конца ответа, по таймингу браузера. Экран целиком быстрее ~1,1 с не бывает — ждём затишья сети и паузу.
    api = []

    def on_done(req):
        t = req.timing or {}
        if "/api/" in req.url and t.get("responseEnd", -1) >= 0:
            api.append({"api": req.url[len(BASE):].split("?")[0], "ms": int(t["responseEnd"])})
    page.on("pageerror", on_page)
    page.on("console", on_console)
    page.on("response", on_resp)
    page.on("requestfinished", on_done)
    t0 = time.time()
    try:
        page.goto(BASE + url, wait_until="load", timeout=timeout)
        try:
            page.wait_for_load_state("networkidle", timeout=timeout)
        except Exception:
            # Playwright 1.48 не всегда получает lifecycle networkidle на экране с iframe srcdoc
            # («Подача актов в ОРД», 18.12.2026): запросов в полёте 0, макет уже отрисован.
            # В этом случае ждём готовности содержимого iframe, а не красим экран;
            # ошибки JS и ответы 5xx по-прежнему собираются.
            try:
                page.wait_for_function(
                    "() => { const f = document.querySelector('iframe[srcdoc]'); "
                    "const d = f && f.contentDocument; const h = d && d.querySelector('#panelHost'); "
                    "return !!(d && d.readyState === 'complete' && h && (h.innerText || '').trim()); }",
                    timeout=min(timeout, 10000))
                notes.append("networkidle не наступил (srcdoc-iframe) — дождались контента макета")
            except Exception:
                errs.append("не затихла сеть за отведённое время")
        page.wait_for_timeout(600)                     # эффекты после первых ответов
        text = page.inner_text("body")
        errs += [f"на экране: {c}" for c in CRASH if c in text]
        if page.url.split("?")[0].rstrip("/").endswith("/login") and not url.startswith("/login"):
            errs.append("выкинуло на страницу входа")
        size = len(text.strip())
    except Exception as e:
        errs.append(f"не открылась: {str(e).splitlines()[0][:200]}")
        size = 0
    finally:
        page.remove_listener("pageerror", on_page)
        page.remove_listener("console", on_console)
        page.remove_listener("response", on_resp)
        page.remove_listener("requestfinished", on_done)
    api.sort(key=lambda x: -x["ms"])
    return {"url": url, "ok": not errs, "errors": errs, "notes": notes, "ms": int((time.time() - t0) * 1000), "text": size,
            "api": api[:5]}


def walk(sess: dict, items: list, timeout: int, browser) -> list:
    ctx = browser.new_context(ignore_https_errors=True, viewport={"width": 1600, "height": 1000}, locale="ru-RU")
    # Только главное окно: init-скрипт исполняется и в рамках, а в песочнице баннера (`sandbox allow-scripts`,
    # без same-origin) обращение к localStorage бросает — обход записывал ошибку прибора как поломку экрана
    # («Премодерация», 07.11.2026: чистая загрузка того же снимка — без ошибок).
    ctx.add_init_script("(() => { if (window.top !== window) return; const s = %s; "
                        "for (const k in s) localStorage.setItem(k, s[k]) })()" % json.dumps(sess["storage"]))
    page = ctx.new_page()
    res = []
    for url, perm, admin_only in items:
        if allowed(sess, perm, admin_only):
            r = visit(page, url, timeout)
            res.append(r)
            slow = r["api"][0] if r["api"] else None
            print(f"  {'ok ' if r['ok'] else 'ОШИБКА'} {url} ({r['ms']} мс"
                  + (f"; медленнее всего API {slow['api']} — {slow['ms']} мс" if slow and slow["ms"] >= 500 else "") + ")"
                  + ("" if r["ok"] else "\n      " + "\n      ".join(r["errors"]))
                  + "".join(f"\n      баннер в песочнице: {n}" for n in r["notes"]), flush=True)
    ctx.close()
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="/work")
    ap.add_argument("--sessions", required=True)
    ap.add_argument("--report", required=True)
    ap.add_argument("--timeout", type=int, default=25000)
    a = ap.parse_args()
    data = json.load(open(a.sessions, encoding="utf-8"))
    items = screens(a.root, data["samples"])
    report, bad = [], 0
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for sess in data["sessions"]:
            print(f"\n== {sess['role_label']} ({sess['role']})", flush=True)
            res = walk(sess, items, a.timeout, browser)
            bad += sum(1 for r in res if not r["ok"])
            report.append({"role": sess["role"], "role_label": sess["role_label"], "results": res})
        browser.close()
    json.dump(report, open(a.report, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    total = sum(len(r["results"]) for r in report)
    print(f"\nИТОГО: открыто {total} экранов под {len(report)} ролями, сломано {bad}")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()

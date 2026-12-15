"""Контур «Траффики»: каталог площадок и блоков (справочник для DSP).

Экран-справочник в админ-кабинете трафиков. Первичное наполнение — импорт из
«Площадки и блоки.xlsx» (scripts.import_publisher_blocks), дальше правится здесь.

Модель переиспользует иерархию модуля паблишеров, а не плодит свою:
  · поверхность площадки — `sales_publisher_surfaces` (web|app). У web МС-реквизиты
    (`ms_publisher_id`, `default_ms_block_id`/«Block SIMB») лежат на ней; у app с 15.12.2026 —
    на платформах `sales_publisher_surface_platforms`, свои у Android и iOS;
  · рекламные блоки — `publisher_block`, вешаются на поверхность через `surface_id`.
Старые одиночные app-поля на поверхности перенесены в Android миграцией
`2026-12-15_surface_platform_ms.sql` (колонки оставлены, для web и совместимости).

Право — `traffic_catalog` (view/create/edit/delete), доступ по умолчанию мастера + админ.
Миграция `2026-09-01_traffic_catalog.sql`.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func as sa_func, text
from sqlalchemy.orm import Session

from app.ad.models import PublisherBlock
from app.audit import log_action
from app.database import get_db
# Ключи и чтение настроек обмена с DSP — в модуле DSP (`app.dsp.config`, 02.10.2026);
# имена здесь — для экрана и прежних импортёров.
from app.dsp import config as dsp_config
from app.ad import auto_external
from app.dsp.config import (PROD_PARTNER, SCRIPT_NO_CODE, SCRIPT_OUR_CODE,  # noqa: F401
                            SCRIPT_VIEWABILITY, TARGETING_CAMPAIGN, TARGETING_PARTNER, TEASER_ICON,
                            creative_script, targeting_cabinet, viewability_src)
from app.models import User
from app.permissions import require_any_permission, require_permission
from app.sales.models import (PUBLISHER_ARCHIVE_STATUS, SalesPublisher,
                              SalesPublisherSurface, SalesPublisherSurfacePlatform)

router = APIRouter()

VIEW = require_permission("traffic_catalog", "view")
# Состояние кампании нацеливания — часть КОНВЕЙЕРА: подсказка у ◎ и цвет «время
# истекло». Рядовой трафик каталога не настраивает и права на него не имеет — и получал
# 403, а подсказка показывала отказ (прод, 25.09.2026). Читать его может каждый, кто
# работает в конвейере; настраивать — по-прежнему только каталог.
CAMPAIGN_STATE_VIEW = require_any_permission((("traffic_catalog", "view"),
                                              ("traffic_queue", "view")))
CREATE = require_permission("traffic_catalog", "create")
EDIT = require_permission("traffic_catalog", "edit")
DELETE = require_permission("traffic_catalog", "delete")

SURFACE_KINDS = ("web", "app")
# Типовые разделы страниц — курируемая основа; накопитель пополняется фактически
# использованными значениями (кнопка «+ тип» на экране). Отдельную таблицу-справочник не
# заводим: значение хранится строкой на блоке, список собирается из употреблений.
# Базовая ставка площадки в DSP (владелец 16.11.2026): всем 100, Куперу 161; потолок — от опечатки в лишний ноль.
BASE_BID_DEFAULT = 100.0
BASE_BID_MAX = 100000.0

DEFAULT_PAGE_TYPES = ["главная", "каталог", "карточка товара", "корзина", "статьи", "акции", "лк"]


# ============================== схемы ==============================

class PlatformMS(BaseModel):
    ms_publisher_id: Optional[str] = None
    default_ms_block_id: Optional[str] = None


class SurfaceMS(BaseModel):
    ms_publisher_id: Optional[str] = None
    default_ms_block_id: Optional[str] = None
    base_bid: Optional[float] = None      # базовая ставка в DSP (16.11.2026); пусто — 100
    # Для поверхности app: свои id паблишера и Block SIMB у Android и iOS.
    platforms: Optional[dict[str, PlatformMS]] = None


class SurfaceNew(BaseModel):
    kind: str                       # web | app


class PublisherCode(BaseModel):
    code: Optional[str] = None


class BlockIn(BaseModel):
    ms_block_id: Optional[str] = None
    name: Optional[str] = None
    page_type: Optional[str] = None
    network: Optional[str] = None
    is_active: Optional[bool] = True
    platform: Optional[str] = None


PLATFORMS = ("android", "ios")


def _platform_for(surface: Optional[str], platform: Optional[str]) -> Optional[str]:
    """Платформа блока (владелец 02.10.2026): только у app и только android | ios."""
    p = (platform or "").strip().lower() or None
    if p is None:
        return None
    if surface != "app" or p not in PLATFORMS:
        raise HTTPException(400, "Платформа бывает только у блока приложения: android или ios")
    return p


def _block_out(b: PublisherBlock) -> dict:
    return dict(id=b.id, ms_block_id=b.ms_block_id, name=b.name, page_type=b.page_type,
               network=b.network, is_active=bool(b.is_active),
               platform=getattr(b, "platform", None))


def _surface_out(db: Session, s: SalesPublisherSurface) -> dict:
    blocks = (db.query(PublisherBlock)
              .filter(PublisherBlock.surface_id == s.id)
              .order_by(PublisherBlock.page_type, PublisherBlock.ms_block_id).all())
    legacy_ms = (s.ms_publisher_id or "").strip() or None
    legacy_def = (s.default_ms_block_id or "").strip() or None
    platforms = {}
    if s.kind == "app":
        rows = {p.kind: p for p in db.query(SalesPublisherSurfacePlatform)
                .filter(SalesPublisherSurfacePlatform.surface_id == s.id).all()}
        for pk in PLATFORMS:
            p = rows.get(pk)
            # Старое одиночное значение читаем как Android (перенос миграции); до миграции —
            # как общее для обеих платформ, чтобы экран не потерял уже заведённые id.
            pms = ((p.ms_publisher_id or "").strip() if p else "") or legacy_ms
            pdef = ((p.default_ms_block_id or "").strip() if p else "") or legacy_def
            platforms[pk] = {"ms_publisher_id": pms or None,
                             "default_ms_block_id": pdef or None}
    # Верхнеуровневые поля для app = Android: старые клиенты и выгрузки читают их как раньше.
    top_ms = platforms.get("android", {}).get("ms_publisher_id") if s.kind == "app" else legacy_ms
    top_def = platforms.get("android", {}).get("default_ms_block_id") if s.kind == "app" else legacy_def
    return dict(id=s.id, kind=s.kind, ms_publisher_id=top_ms,
               default_ms_block_id=top_def, platforms=platforms,
               base_bid=float(s.base_bid) if s.base_bid is not None else BASE_BID_DEFAULT,
               blocks=[_block_out(b) for b in blocks])


# ============================== чтение ==============================

@router.get("/publishers")
def list_publishers(db: Session = Depends(get_db), user: User = Depends(VIEW)):
    """Реестр площадок для левой колонки: код, домен, число поверхностей с МС и блоков."""
    surf = dict(db.execute(text("""
        SELECT s.publisher_id, count(DISTINCT s.id)
          FROM sales_publisher_surfaces s
         WHERE coalesce(s.ms_publisher_id, '') <> ''
            OR EXISTS (SELECT 1 FROM sales_publisher_surface_platforms sp
                        WHERE sp.surface_id = s.id AND coalesce(sp.ms_publisher_id, '') <> '')
         GROUP BY s.publisher_id
    """)).all())
    blk = dict(db.query(PublisherBlock.publisher_id, sa_func.count(PublisherBlock.id))
               .group_by(PublisherBlock.publisher_id).all())
    # Архивные площадки в админке трафика не показываем (решение владельца 02.09.2026).
    rows = (db.query(SalesPublisher)
            .filter(SalesPublisher.status != PUBLISHER_ARCHIVE_STATUS)
            .order_by(sa_func.lower(SalesPublisher.name)).all())
    return [dict(id=p.id, code=p.code, name=p.name, domain=p.domain,
                 ms_surfaces=surf.get(p.id, 0), blocks=blk.get(p.id, 0)) for p in rows]


@router.get("/page-types")
def page_types(db: Session = Depends(get_db), user: User = Depends(VIEW)):
    """Типовые разделы для выбора: курируемые дефолты + фактически использованные (накопитель)."""
    used = [r[0] for r in db.query(PublisherBlock.page_type).distinct().all() if r[0]]
    extra = sorted(set(used) - set(DEFAULT_PAGE_TYPES))
    return DEFAULT_PAGE_TYPES + extra


@router.get("/publisher/{publisher_id}")
def get_publisher(publisher_id: int, db: Session = Depends(get_db), user: User = Depends(VIEW)):
    p = db.query(SalesPublisher).get(publisher_id)
    if not p:
        raise HTTPException(404, "Площадка не найдена")
    surfaces = (db.query(SalesPublisherSurface)
                .filter(SalesPublisherSurface.publisher_id == publisher_id)
                .order_by(SalesPublisherSurface.kind).all())
    return dict(id=p.id, code=p.code, name=p.name, domain=p.domain,
               surfaces=[_surface_out(db, s) for s in surfaces])


# ============================== поверхность ==============================

@router.put("/publisher/{publisher_id}/code")
def edit_publisher_code(publisher_id: int, payload: PublisherCode,
                        db: Session = Depends(get_db), user: User = Depends(EDIT)):
    """Код площадки (`SalesPublisher.code`) — средняя часть кода пары размещения в DSP.
    Дубль настройки из реестра паблишеров; правится здесь под «карандашом». Уникален."""
    p = db.query(SalesPublisher).get(publisher_id)
    if not p:
        raise HTTPException(404, "Площадка не найдена")
    code = (payload.code or "").strip().upper() or None
    if code and len(code) > 8:
        raise HTTPException(400, "Код не длиннее 8 символов")
    if code:
        dup = (db.query(SalesPublisher)
               .filter(SalesPublisher.code == code, SalesPublisher.id != publisher_id).first())
        if dup:
            raise HTTPException(409, f"Код «{code}» уже у площадки {dup.name}")
    old = p.code
    p.code = code
    db.commit()
    log_action(db, user, "traffic_catalog_code_edit", "sales_publisher", p.id,
               f"код {old or '—'} → {code or '—'}")
    return {"id": p.id, "code": p.code}


@router.post("/publisher/{publisher_id}/surface")
def add_surface(publisher_id: int, payload: SurfaceNew,
                db: Session = Depends(get_db), user: User = Depends(CREATE)):
    if payload.kind not in SURFACE_KINDS:
        raise HTTPException(400, f"Поверхность бывает {SURFACE_KINDS}")
    if not db.query(SalesPublisher).get(publisher_id):
        raise HTTPException(404, "Площадка не найдена")
    exists = (db.query(SalesPublisherSurface)
              .filter_by(publisher_id=publisher_id, kind=payload.kind).first())
    if exists:
        raise HTTPException(409, "Поверхность уже есть")
    s = SalesPublisherSurface(publisher_id=publisher_id, kind=payload.kind)
    db.add(s)
    db.commit()
    log_action(db, user, "traffic_catalog_surface_add", "sales_publisher", publisher_id,
               f"поверхность {payload.kind}")
    return _surface_out(db, s)


@router.put("/surface/{surface_id}")
def edit_surface(surface_id: int, payload: SurfaceMS,
                 db: Session = Depends(get_db), user: User = Depends(EDIT)):
    """Правка МС-реквизитов поверхности. Для app — по платформам Android/iOS; для web — на
    поверхности. Другие поля поверхности — в модуле паблишеров."""
    s = db.query(SalesPublisherSurface).get(surface_id)
    if not s:
        raise HTTPException(404, "Поверхность не найдена")
    bid = BASE_BID_DEFAULT if payload.base_bid is None else payload.base_bid
    if not (0 < bid <= BASE_BID_MAX):
        raise HTTPException(400, f"Базовая ставка — число больше 0 и не больше {BASE_BID_MAX:g}; пусто — {BASE_BID_DEFAULT:g}")
    if s.kind == "app":
        # Старый клиент без platforms: одиночные поля относим к Android — как при миграции.
        by_platform = payload.platforms
        if by_platform is None:
            by_platform = {"android": PlatformMS(ms_publisher_id=payload.ms_publisher_id,
                                                 default_ms_block_id=payload.default_ms_block_id)}
        unknown = [pk for pk in by_platform if pk not in PLATFORMS]
        if unknown:
            raise HTTPException(400, "Платформа бывает только android или ios")
        rows = {p.kind: p for p in db.query(SalesPublisherSurfacePlatform)
                .filter(SalesPublisherSurfacePlatform.surface_id == s.id).all()}
        for pk, pdata in by_platform.items():
            ms = (pdata.ms_publisher_id or "").strip() or None
            default = (pdata.default_ms_block_id or "").strip() or None
            row = rows.get(pk)
            if not row:
                # Пустую платформу не заводим: у площадки может не быть iOS/Android вовсе,
                # а экран просто показывает обе строки для заполнения.
                if ms is None and default is None:
                    continue
                row = SalesPublisherSurfacePlatform(surface_id=s.id, kind=pk)
                db.add(row)
                rows[pk] = row
            row.ms_publisher_id = ms
            row.default_ms_block_id = default
        # Для app источник истины — платформы; одиночные поля на поверхности не держим.
        s.ms_publisher_id = None
        s.default_ms_block_id = None
    else:
        if payload.platforms:
            raise HTTPException(400, "Платформы бывают только у поверхности app (Android/iOS)")
        s.ms_publisher_id = (payload.ms_publisher_id or "").strip() or None
        s.default_ms_block_id = (payload.default_ms_block_id or "").strip() or None
    s.base_bid = round(bid, 2)
    db.commit()
    if s.kind == "app":
        parts = []
        for pk in PLATFORMS:
            row = (db.query(SalesPublisherSurfacePlatform)
                   .filter_by(surface_id=s.id, kind=pk).first())
            parts.append(f"{pk}: ms={row.ms_publisher_id if row else None} "
                         f"default={row.default_ms_block_id if row else None}")
        details = f"{s.kind}: " + "; ".join(parts) + f" ставка={float(s.base_bid):g}"
    else:
        details = f"{s.kind}: ms={s.ms_publisher_id} default={s.default_ms_block_id} ставка={float(s.base_bid):g}"
    log_action(db, user, "traffic_catalog_surface_edit", "sales_publisher", s.publisher_id,
               details)
    return _surface_out(db, s)


# ============================== блоки ==============================

@router.post("/surface/{surface_id}/block")
def add_block(surface_id: int, payload: BlockIn,
              db: Session = Depends(get_db), user: User = Depends(CREATE)):
    s = db.query(SalesPublisherSurface).get(surface_id)
    if not s:
        raise HTTPException(404, "Поверхность не найдена")
    if payload.ms_block_id and (db.query(PublisherBlock)
                                .filter_by(surface_id=surface_id,
                                           ms_block_id=payload.ms_block_id).first()):
        raise HTTPException(409, "Блок с таким id уже есть на поверхности")
    b = PublisherBlock(surface_id=surface_id, publisher_id=s.publisher_id, surface=s.kind,
                       ms_block_id=payload.ms_block_id, name=payload.name,
                       page_type=payload.page_type, network=payload.network,
                       is_active=bool(payload.is_active),
                       platform=_platform_for(s.kind, payload.platform))
    db.add(b)
    db.commit()
    log_action(db, user, "traffic_catalog_block_add", "sales_publisher", s.publisher_id,
               f"{s.kind}/{payload.ms_block_id}: {payload.name}")
    return _block_out(b)


@router.put("/block/{block_id}")
def edit_block(block_id: int, payload: BlockIn,
               db: Session = Depends(get_db), user: User = Depends(EDIT)):
    b = db.query(PublisherBlock).get(block_id)
    if not b:
        raise HTTPException(404, "Блок не найден")
    b.ms_block_id = payload.ms_block_id
    b.name = payload.name
    b.page_type = payload.page_type
    b.network = payload.network
    # Вид — с поверхности (источник истины), не с денормализованной `surface` (ревью
    # 02.10.2026); платформу не трогаем, если клиент её не прислал.
    if "platform" in payload.__fields_set__:
        surf = db.get(SalesPublisherSurface, b.surface_id) if b.surface_id else None
        b.platform = _platform_for(surf.kind if surf else b.surface, payload.platform)
    if payload.is_active is not None:
        b.is_active = bool(payload.is_active)
    db.commit()
    log_action(db, user, "traffic_catalog_block_edit", "sales_publisher", b.publisher_id,
               f"блок {b.ms_block_id}: {b.name}")
    return _block_out(b)


@router.delete("/block/{block_id}")
def delete_block(block_id: int, db: Session = Depends(get_db), user: User = Depends(DELETE)):
    b = db.query(PublisherBlock).get(block_id)
    if not b:
        raise HTTPException(404, "Блок не найден")
    pub_id, msid = b.publisher_id, b.ms_block_id
    db.delete(b)
    db.commit()
    log_action(db, user, "traffic_catalog_block_delete", "sales_publisher", pub_id,
               f"блок {msid}")
    return {"ok": True}


# ── Скрипт, вшиваемый в креатив ──────────────────────────────────────────────
#
# Уточнение владельца 06.09.2026: скрипт вшивается В КРЕАТИВ перед отправкой в DSP —
# внутрь его `<head>`, — а НЕ ставится площадкой на сайт. Первая версия этой вкладки
# понимала задачу наоборот.
#
# Скриптов ДВА: свой для площадок, где наш код на сайте уже стоит, и свой для тех, где
# его нет. Выбор делает `creative_script()` — одна точка на всю систему: если бы его
# делали и здесь, и в конвейере креатива, две ветки разошлись бы, и часть креативов
# уехала бы в DSP с чужим счётчиком.
#
# Признак «код стоит» — `sales_publishers.our_code`, тот же, что в карточке паблишера.
# Второго флага для того же факта нет и быть не должно.


# Скрипт видимости (viewability) — третье, что вшивается в тот же `<head>`. Его требует
# сам DSP, поэтому счётчиком колонок он не делится: адрес один на все креативы.
#
# В коде адреса НЕТ намеренно (09.09.2026): в имени хоста узнаётся поставщик, а
# репозиторий уходит на GitHub и история гита не переписывается. Пусто — обёртка идёт без
# скрипта, и демо-экран говорит об этом вслух, а не молчит.

# Куда заводится креатив НАЦЕЛИВАНИЯ (владелец и трафики 12.09.2026). Два значения, а
# не одно: в DSP нет сущности «клиент» со своим хешем — есть ПАРТНЁР (кабинет) и его
# кампании, а «клиент» это поле `advertiser_name` на креативе. Трафики для нацеливания
# используют отдельный кабинет-демоклиент и в нём одну запущенную демокампанию.
#
# Зачем отдельный кабинет вообще: показывать наш баннер надо ДО согласования, а боевой
# креатив попадает в DSP только после него (замер 12.09.2026: на стадии «у трафика» хеш
# есть у 0 креативов из 205). Заводить его раньше в боевой кампании нельзя — площадку
# ещё могут снять, а удалять в DSP нечем.
#
# В настройке, а не в коде: демокампанию меняют в кабинете, и смена не должна требовать
# выкладки. Пусто — кнопка честно скажет «не настроено».
# Кабинет БОЕВОГО клиента — по нему выгружаются РК (владелец 28.09.2026). Ключ — у
# клиента DSP, единственного, кто его читает.
# Аккаунт WCM — он адресует ВЕСЬ обмен с верификатором. Жил в двух местах и ни одно из
# них не было рабочим: переменная `WEBORAMA_DEMO_ACCOUNT_ID` — всего лишь подсказка в
# поле демо-экрана, а само поле вводится руками и никуда не сохраняется. Рабочий путь
# (кнопка «ПИКСЕЛЬ WR») читает настройку, и её негде было задать: на проде она пустая,
# на стенде стояла вписанной вручную в базу и едва не потерялась при перезаписи стенда
# копией прода (17.09.2026). Поле заведено здесь, рядом с остальными настройками обмена.
WEBORAMA_ACCOUNT = "weborama_account_id"

# Форма хеша — ИХ, не наша, но она устойчива: 16 шестнадцатеричных знаков во всех
# виденных значениях. Проверяем мягко, чтобы не спорить с чужим форматом, но не пускаем
# пробелы и разметку: такое значение уедет в запрос и сломает его молча.
HASH_FORBIDDEN = set(' \t\r\n<>"\'\\')

# Строка, которую владелец назвал 06.09.2026. К какой колонке она относится — решает он
# сам на экране: подставить её в обе значило бы вшить один счётчик всем, а это ровно то
# разделение, ради которого вкладка и заводилась.
SUGGESTED_SCRIPT = '<script src="https://simbtech.ru/afcar/qq.js"></script>'


def _setting(db: Session, key: str) -> str:
    from sqlalchemy import text as sa_text
    return (db.execute(sa_text("SELECT value FROM company_settings WHERE key = :k"),
                       {"k": key}).scalar() or "")








@router.get("/site-script")
def get_site_script(db: Session = Depends(get_db), user: User = Depends(VIEW)):
    """Два скрипта и разделение площадок: у кого наш код на сайте есть, у кого нет.

    Архивные площадки не показываем: вшивать счётчик под тех, с кем мы не работаем,
    незачем, а список из 41 строки вместо 26 делает вкладку нечитаемой.
    """
    rows = (db.query(SalesPublisher)
            .filter(SalesPublisher.status != PUBLISHER_ARCHIVE_STATUS)
            .order_by(SalesPublisher.name).all())
    out = lambda p: {"id": p.id, "name": p.name, "domain": p.domain,   # noqa: E731
                     "code": p.code, "status": p.status, "our_code": bool(p.our_code)}
    return {
        "with_code": {"script": _setting(db, SCRIPT_OUR_CODE),
                      "publishers": [out(p) for p in rows if p.our_code]},
        "without_code": {"script": _setting(db, SCRIPT_NO_CODE),
                         "publishers": [out(p) for p in rows if not p.our_code]},
        "viewability": _setting(db, SCRIPT_VIEWABILITY),
        "teaser_icon": _setting(db, TEASER_ICON),
        "prod_partner": _setting(db, PROD_PARTNER),
        # Пусто в настройке — выгрузка берёт клиента из окружения сервера. Значение
        # окружения не отдаём: экрану достаточно знать, что запасной путь есть.
        "prod_partner_env": dsp_config.env_present(PROD_PARTNER),
        "targeting_partner_env": dsp_config.env_present(TARGETING_PARTNER),
        "targeting_campaign_env": dsp_config.env_present(TARGETING_CAMPAIGN),
        "targeting_partner": _setting(db, TARGETING_PARTNER),
        "targeting_campaign": _setting(db, TARGETING_CAMPAIGN),
        "weborama_account": _setting(db, WEBORAMA_ACCOUNT),
        # Пиксель и DSP сами, по мере готовности площадок (19.11.2026, `app/ad/auto_external`)
        "auto_external": auto_external.enabled(db),
        "suggested": SUGGESTED_SCRIPT,
        "where": "<head> креатива, перед отправкой в DSP",
    }


@router.get("/targeting-campaign")
def get_targeting_campaign(db: Session = Depends(get_db),
                           user: User = Depends(CAMPAIGN_STATE_VIEW)):
    """Кампания нацеливания ЛИЦОМ: имя, статус, сроки — а не голый хеш.

    Настройка хранит хеш, и по нему человек не может сказать ничего: ни какая это
    кампания, ни жива ли она. 17.09.2026 это стоило дня разбора — кампания была
    остановлена и просрочена, ссылка выпускалась, а на площадке не показывалось ничего.

    Ходит в чужую систему на каждый вызов и намеренно НЕ кэшируется: статус меняют
    руками в кабинете DSP, и показывать вчерашний — то же самое, что не показывать.
    """
    from app.dsp import targeting_creative as tc
    return tc.campaign_state(db)


class SiteScriptIn(BaseModel):
    """Пусто — законное значение: «в эту колонку ничего не вшиваем»."""
    with_code: Optional[str] = None
    without_code: Optional[str] = None
    # Адрес, а не тег: тег собирает `wrap_html`, и хранить его дважды значило бы
    # позволить им разойтись.
    viewability: Optional[str] = None
    # Иконка тизера 80×80, одна на все тизеры: адрес картинки на CDN DSP (app/dsp/teaser.py).
    teaser_icon: Optional[str] = None
    # Кабинет боевого клиента — по нему идут РК.
    prod_partner: Optional[str] = None
    # Куда заводить креатив нацеливания — хеши, не адреса.
    targeting_partner: Optional[str] = None
    targeting_campaign: Optional[str] = None
    # Номер аккаунта WCM: цифры. Выдаёт Weborama списком, из кода не выводится.
    weborama_account: Optional[str] = None
    # Пиксель Weborama и выгрузка в DSP — сами, когда площадка готова; выключено — только кнопки.
    auto_external: Optional[bool] = None


@router.put("/site-script")
def set_site_script(payload: SiteScriptIn, db: Session = Depends(get_db),
                    user: User = Depends(EDIT)):
    """Сохранить скрипты колонок.

    Присланное непустым обязано быть тегом скрипта: строка вида «https://…/a.js» попадёт
    в `<head>` креатива как текст и молча ничего не сделает.
    """
    from sqlalchemy import text as sa_text
    pairs = ((SCRIPT_OUR_CODE, payload.with_code), (SCRIPT_NO_CODE, payload.without_code))
    for key, val in pairs:
        if val is None:
            continue
        v = val.strip()
        if v and "<script" not in v.lower():
            raise HTTPException(400, "Это не тег скрипта: ожидается <script …></script>")
        db.execute(sa_text(
            "INSERT INTO company_settings (key, value) VALUES (:k, :v) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value"), {"k": key, "v": v})
    if payload.viewability is not None:
        v = payload.viewability.strip()
        # Здесь ждём АДРЕС. Присланный тег попал бы в `src="<script …>"` — обёртка
        # соберётся, а скрипт не подгрузится, и увидим мы это по отсутствию данных.
        if v and not v.startswith("https://"):
            raise HTTPException(400, "Ожидается адрес скрипта, начинающийся с https://")
        if "<" in v:
            raise HTTPException(400, "Это адрес, а не тег: без <script …>")
        db.execute(sa_text(
            "INSERT INTO company_settings (key, value) VALUES (:k, :v) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value"),
            {"k": SCRIPT_VIEWABILITY, "v": v})
    if payload.teaser_icon is not None:
        v = payload.teaser_icon.strip()
        # Адрес картинки: уйдёт в тизер как есть (app/dsp/teaser.py), поэтому только https и без разметки.
        if v and not v.startswith("https://"):
            raise HTTPException(400, "Иконка тизера — адрес картинки, начинающийся с https://")
        if "<" in v or " " in v or len(v) > 1024:
            raise HTTPException(400, "Это не адрес картинки: без пробелов и разметки, до 1024 символов")
        db.execute(sa_text(
            "INSERT INTO company_settings (key, value) VALUES (:k, :v) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value"), {"k": TEASER_ICON, "v": v})
    # Боевой и демо-кабинет обязаны различаться: 28.09.2026 боевые РК ушли в кабинет
    # демоклиента, и разбирать это пришлось руками. Сверяем с тем, что станет после записи.
    new_prod = (payload.prod_partner if payload.prod_partner is not None
                else _setting(db, PROD_PARTNER)).strip()
    new_demo = (payload.targeting_partner if payload.targeting_partner is not None
                else _setting(db, TARGETING_PARTNER)).strip()
    # Пустое поле — действует значение из окружения: сверяем то, что реально пойдёт в DSP.
    new_prod = dsp_config.effective(db, PROD_PARTNER, new_prod)
    new_demo = dsp_config.effective(db, TARGETING_PARTNER, new_demo)
    # Отказываем, только когда МЕНЯЮТ хеши кабинетов: иначе уже сложившееся совпадение
    # (например, в .env) запирало бы сохранение любых скриптов на этом экране.
    touches = any(v is not None and v.strip() != _setting(db, k).strip()
                  for k, v in ((PROD_PARTNER, payload.prod_partner),
                               (TARGETING_PARTNER, payload.targeting_partner)))
    if touches and new_prod and new_prod.upper() == new_demo.upper():
        raise HTTPException(400, "Кабинет боевого клиента и кабинет демоклиента совпадают — "
                                 "РК и нацеливание ушли бы в один кабинет")
    for key, val in ((PROD_PARTNER, payload.prod_partner),
                     (TARGETING_PARTNER, payload.targeting_partner),
                     (TARGETING_CAMPAIGN, payload.targeting_campaign)):
        if val is None:
            continue
        v = val.strip()
        # Судить о чужом формате не беремся, но пробел или разметка уедут в запрос и
        # сломают его молча — такое отсекаем здесь.
        if v and (len(v) > 32 or any(c in HASH_FORBIDDEN for c in v)):
            raise HTTPException(400, "Это не хеш: пробелы и разметка в нём недопустимы")
        db.execute(sa_text(
            "INSERT INTO company_settings (key, value) VALUES (:k, :v) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value"), {"k": key, "v": v})
    if payload.weborama_account is not None:
        v = payload.weborama_account.strip()
        # Только цифры: подставленный с пробелом или с «№» уедет в адрес запроса и
        # вернёт 404, который читается как «Weborama не отвечает».
        if v and not v.isdigit():
            raise HTTPException(400, "Аккаунт WCM — это номер, только цифры")
        db.execute(sa_text(
            "INSERT INTO company_settings (key, value) VALUES (:k, :v) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value"),
            {"k": WEBORAMA_ACCOUNT, "v": v})
    toggled = payload.auto_external is not None and payload.auto_external != auto_external.enabled(db)
    if toggled:
        auto_external.set_enabled(db, payload.auto_external)
    db.commit()
    if toggled:
        log_action(db, user, "traffic_auto_external_toggle", "settings", None,
                   "Пиксель и DSP — " + ("сами, по мере готовности площадок" if payload.auto_external else "только кнопками"))
    log_action(db, user, "traffic_creative_script", "settings", None,
               f"с кодом: {(payload.with_code or '')[:80]} | без: {(payload.without_code or '')[:80]}"
               f" | видимость: {(payload.viewability or '')[:80]}"
               f" | иконка тизера: {'задана' if (payload.teaser_icon or '').strip() else 'не менялась'}"
               f" | нацеливание: {(payload.targeting_partner or '')[:40]}"
               f"/{(payload.targeting_campaign or '')[:40]}"
               f" | аккаунт WCM: {(payload.weborama_account or '')[:20]}")
    return get_site_script(db, user)

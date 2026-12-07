# -*- coding: utf-8 -*-
"""Креатив НАЦЕЛИВАНИЯ в DSP: чтобы трафик увидел наш баннер на живом сайте до старта.

НЕ ПУТАТЬ С ПРЕДПРОСМОТРОМ. Это разные функции, обращающиеся к одному и тому же архиву
креатива (владелец 12.09.2026):

  · **предпросмотр** — посмотреть баннер у нас, в песочнице (`launch_prep/sandbox.py`,
    компонент `CreativePreview`, иконка глаза в очереди). Ничего наружу не уходит;
  · **нацеливание** — увидеть тот же баннер НА САЙТЕ ПЛОЩАДКИ, в настоящей выдаче, до
    того как размещение запущено. Для этого баннер обязан существовать в DSP, а браузер
    трафика — быть привязан к нему ссылкой нацеливания (`app/dsp/targeting_link.py`).

Этот модуль отвечает за вторую половину: он заводит в DSP тот самый креатив, на который
потом выпускается ссылка.

ЗАЧЕМ ОТДЕЛЬНЫЙ КРЕАТИВ, А НЕ БОЕВОЙ. Боевой попадает в DSP только после согласования
площадки — раньше нельзя, площадку ещё могут снять, а удалять в DSP нечем (замер
12.09.2026: на стадии «у трафика» хеш есть у 0 креативов из 205). Нацеливание же нужно
ДО согласования, поэтому на отправку трафику заводится второй, отдельный креатив — в
кабинете демоклиента, где такие и живут.

ГДЕ ИМЕННО. Кабинет и кампания заданы настройкой (`Трафики → Каталог → Скрипты сайта`),
а не зашиты: их меняют в кабинете DSP, и смена не должна требовать выкладки. В DSP нет
сущности «клиент» со своим хешем — есть партнёр (кабинет) и его кампании, поэтому
демоклиент это ДРУГОЙ `partner_xxhash`, а не поле.

ЧЕГО В ЭТОМ КРЕАТИВЕ НЕТ НАМЕРЕННО:

  · **счётчиков площадки** — они отправляют данные о показе, а показ нацеливания это
    проверка, а не открутка;
  · **пикселя Weborama** — то есть поля `pixel` у креатива DSP: это одно и то же, тег
    верификатора кладётся именно туда. Его показы попали бы в сверку с верификатором и
    испортили бы её. Пометка «обязателен для ротации» в их доке относится к боевой
    выдаче: **на демо пиксель не нужен** (владелец 12.09.2026);
  · **заглушки ЕРИД там, где маркер есть.** Нацеливание боевое и попадает на скриншоты
    запуска, поэтому маркер — ЕРИД своего комплекта (`erid_of`, владелец 01.10.2026).
    На отправке трафику маркера ещё нет: он выпускается после согласования площадки, и
    до тех пор стоит общая заглушка `TEST_ERID` — без маркера DSP не запускает креатив.
    Копия, заведённая с заглушкой, получает ЕРИД при старте размещения (`ensure_live`).
    ЧУЖОЙ маркер не подставляется никогда — только ЕРИД этого же комплекта.

Скрипт видимости оставлен: его требует сам DSP, и на внешний вид он не влияет.

ИДЕМПОТЕНТНОСТЬ. Повторная отправка комплекта не должна заводить второй такой же креатив.
Защита та же трёхступенчатая, что у боевого заведения: сохранённый хеш → хеш в журнале по
нашему `local_ref` (DSP создал, наш коммит не дошёл) → только тогда `Creative.add`.
"""
import logging
import os
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.dsp import assemble
from app.dsp import creatives as cr
from app.dsp import client as ds
from app.dsp.client import MsClient, MsError
from app.files_safe import inside_uploads
from app.dsp.targeting_link import ENV_ADMIN_URL
from app.ord import readiness
from app.launch_prep.models import LaunchPrepCreativeFile, LaunchPrepCreativeSet

log = logging.getLogger("finance.dsp")

UPLOADS_ROOT = "/app/uploads"

# Приставка к имени: наши креативы лежат в чужом кабинете вперемешку с чужими, и отличить
# их с одного взгляда должно быть можно без нашей базы.
TITLE_PREFIX = "НАЦЕЛИВАНИЕ · "

# Куда ведёт креатив, когда вести некуда. Поле `link` в API обязательное, а посадочной
# страницы на отправке трафику обычно ещё нет — и это НЕ повод не выдать нацеливание.
# Наш сайт честнее выдуманного адреса: по такому баннеру не кликают, а если кликнут,
# будет видно, чей это тест.
FALLBACK_LINK = cr.OWN_SITE.rstrip("/")

# Конечный URL креатива (`adomain`) — «обязателен для ротации» по документации DSP: без
# него креатив запущен, но не крутится, и кабинет DSP ругается на отсутствие конечного URL
# (владелец 25.09.2026). У нацеливания это всегда наш сайт: баннер показывается только
# нам, рекламодатель тут ни при чём. Полный URL, как в их примере, не голый домен.
TARGETING_ADOMAIN = cr.OWN_SITE

# МАРКЕР-ЗАГЛУШКА ДЛЯ НАЦЕЛИВАНИЯ (владелец 18.09.2026).
#
# На отправке трафику настоящего ЕРИД ещё нет и быть не может: маркер выпускается после
# согласования площадки. А DSP без маркера креатив не запускает — и проверка,
# ради которой всё затевалось, не состоится вовсе.
#
# Поэтому здесь стоит ОДИН И ТОТ ЖЕ выдуманный маркер на все креативы нацеливания:
#
#   · один на всех — чтобы его нельзя было спутать с настоящим ни глазом, ни поиском:
#     увидев его дважды в разных кампаниях, человек сразу понимает, что это заглушка;
#   · той же длины и формы, что настоящий (9 знаков, буквы и цифры) — иначе DSP
#     отвергнет его форматом, а мы будем искать причину не там;
#   · только в кабинете демоклиента. В боевой креатив он не попадает НИКОГДА: там стоит
#     отдельный заслон `dsp.provision._blocker`, который отказывает при пустом маркере,
#     и подменять его заглушкой нельзя — это была бы реклама без маркировки.
TEST_ERID = "TEST00000"


# Когда маркер готов — единое правило `app.ord.readiness` (владелец 01.10 и 02.10.2026).
ERID_READY_STATUSES = readiness.READY_STATUSES


def title_of(s) -> str:
    """Имя копии нацеливания в DSP — одна формула на заведение и на сверку."""
    return f"{TITLE_PREFIX}{s.no} · {s.title or s.deal_id}"


def erid_of(s: LaunchPrepCreativeSet) -> str:
    """Маркер копии нацеливания: ЕРИД комплекта, когда ОРД его выдал, иначе заглушка.
    Маркер не нашего ОРД (саморекламу маркирует площадка) нашего статуса не имеет и
    готов сразу."""
    return readiness.ready_erid(s) or TEST_ERID


class TargetingCreativeError(RuntimeError):
    """Креатив нацеливания завести нельзя, и причина называется человеку."""


# ГДЕ НАЦЕЛИВАНИЕ НЕ ПОКАЖЕТ (владелец 24.09.2026). Ссылка ставит куку БРАУЗЕРУ, и
# ставит её наша DSP. Отсюда два случая, когда баннер на площадке не появится, а
# страница ссылки всё равно выглядит как успех — и трафик ищет поломку в баннере:
#   · площадка без нашего кода крутится в другой DSP (`sales_publishers.our_code`);
#   · поверхность — приложение: у него своё хранилище, браузерную куку оно не видит.
# Признак «код наш» стоит на площадке, а не на поверхности; единственное исключение —
# Максавит (веб чужой, приложение наше), — нацеливанию не мешает: приложение не годится
# всё равно.
BLIND_TEXT = ("Нацеливание этого креатива не покажет: его площадки не в нашей DSP или это "
              "приложения. Проверяйте баннер предпросмотром")

MISS_APP = "приложение"
MISS_NOT_OURS = "не в нашей DSP"


def targeting_miss(surface_kind: Optional[str], our_code: Optional[bool]) -> Optional[str]:
    """Почему нацеливание на этой паре не покажет баннер. Пусто — покажет.

    Одна точка на систему: из неё же собирается отметка креатива (`blind_sets`), и
    строка конвейера называет ту же причину, что отказ кнопки.
    """
    if surface_kind != "web":
        return MISS_APP
    if not our_code:
        return MISS_NOT_OURS
    return None


def for_our_web_dsp(db: Session, set_id: int) -> bool:
    """Идёт ли баннер креатива в нашу DSP на веб: есть ли в его СОСТАВЕ веб-площадка с
    нашим кодом. Правило то же, что у нацеливания (`targeting_miss`), но по составу, а не
    по парам: при загрузке файла пар ещё нет.

    Нужна подготовке архива (`sandbox.prepare_for_dsp`, владелец 25.09.2026): баннер под
    чужую DSP несёт её макросы, и подменять их нельзя — сломается клик там.
    """
    # Состав, а если его строк нет — пары: у креативов, заведённых демо-скриптом, пары
    # есть, а состава нет.
    rows = db.execute(text(
        "SELECT t.surface_kind, p.our_code FROM launch_prep_target t "
        "JOIN sales_publishers p ON p.id = t.publisher_id "
        "WHERE t.state NOT IN ('отказ площадки', 'архив') AND t.id IN ("
        "  SELECT target_id FROM launch_prep_set_target WHERE set_id = :s "
        "  UNION SELECT target_id FROM launch_prep_pair WHERE set_id = :s)"),
        {"s": set_id}).all()
    return any(targeting_miss(surface, our) is None for surface, our in rows)


def blind_sets(db: Session, set_ids) -> set:
    """Комплекты, у которых пары есть и НИ НА ОДНОЙ нацеливание не покажет.

    Читают кнопка (через `ensure`), отправка трафику и конвейер. Комплект без пар
    слепым не считается — «ещё не знаем» не равно «не покажет». Отказавшиеся и ушедшие
    в архив площадки в расчёт не входят: крутить будут оставшиеся (ревью 24.09.2026).
    """
    ids = [int(i) for i in set_ids if i is not None]
    if not ids:
        return set()
    rows = db.execute(text(
        "SELECT pr.set_id, t.surface_kind, p.our_code FROM launch_prep_pair pr "
        "JOIN launch_prep_target t ON t.id = pr.target_id "
        "JOIN sales_publishers p ON p.id = t.publisher_id "
        "WHERE pr.set_id = ANY(:ids) "
        "AND t.state NOT IN ('отказ площадки', 'архив')"), {"ids": ids}).all()
    seen, reachable = set(), set()
    for set_id, surface, our in rows:
        seen.add(set_id)
        if targeting_miss(surface, our) is None:
            reachable.add(set_id)
    return seen - reachable


NO_AGREED_TEXT = "Нет согласованного креатива на наших площадках — нацеливать пока нечего"


def aim_gate(db: Session, set_ids) -> dict:
    """{комплект: причина, по которой кнопка «нацелить» заперта; None — открыта}.

    Кнопка активна, когда у комплекта есть НАША веб-площадка (нацеливание её покажет), на
    которой креатив СОГЛАСОВАН (пара с `agreed_at`, не отозванная) и маркер ЕРИД ГОТОВ
    (`ord.readiness`) — владелец 09.10.2026. Одна функция на экран и ручку: раньше экран
    рисовал кнопку по одному признаку, а сервер отказывал по другому.
    Первичная проверка баннера (`first_check`) в очереди согласования этим правилом НЕ
    пользуется — там креатив ещё не согласован и маркера нет по определению."""
    from app.launch_prep.models import LaunchPrepCreativeSet
    from app.ord import readiness
    ids = sorted({int(i) for i in set_ids if i is not None})
    out = {i: None for i in ids}
    if not ids:
        return out
    rows = db.execute(text(
        "SELECT pr.set_id, t.surface_kind, p.our_code, "
        "       (pr.agreed_at IS NOT NULL AND pr.withdrawn_at IS NULL) AS agreed "
        "FROM launch_prep_pair pr "
        "JOIN launch_prep_target t ON t.id = pr.target_id "
        "JOIN sales_publishers p ON p.id = t.publisher_id "
        "WHERE pr.set_id = ANY(:ids) AND t.state NOT IN ('отказ площадки', 'архив')"),
        {"ids": ids}).all()
    ours, agreed = set(), set()
    for set_id, surface, our, ok in rows:
        if targeting_miss(surface, our) is None:
            ours.add(set_id)
            if ok:
                agreed.add(set_id)
    sets = {x.id: x for x in db.query(LaunchPrepCreativeSet)
            .filter(LaunchPrepCreativeSet.id.in_(ids)).all()}
    for i in ids:
        if i not in ours:
            out[i] = BLIND_TEXT
        elif i not in agreed:
            out[i] = NO_AGREED_TEXT
        elif i in sets and not readiness.ready_erid(sets[i]):
            out[i] = ("Ждём ЕРИД: " + readiness.waiting_text(sets[i]) + ". Загляните позже"
                      if (sets[i].erid or "").strip() else "Ждём ЕРИД: маркер ещё не выдан. Загляните позже")
    return out


def _client(partner: str) -> MsClient:
    return MsClient(partner_xxhash=partner)


def _archive(db: Session, s: LaunchPrepCreativeSet) -> LaunchPrepCreativeFile:
    """Архив креатива — тот же самый, что показывает предпросмотр.

    Загрузчик DSP принимает ZIP, и это ограничение ЕГО, а не наше: картинка тем же путём
    не поедет. Сказать об этом надо прямо, иначе кнопка просто «не работает».
    """
    f = (db.query(LaunchPrepCreativeFile)
         .filter(LaunchPrepCreativeFile.set_id == s.id,
                 LaunchPrepCreativeFile.is_archive.is_(True))
         .order_by(LaunchPrepCreativeFile.id).first())
    if not f:
        raise TargetingCreativeError(
            "В комплекте нет HTML5-архива — загрузчик DSP принимает только zip")
    return f


def _landing(db: Session, s: LaunchPrepCreativeSet) -> str:
    """Ссылка перехода у креатива. Поле обязательное в API, но НЕ предмет проверки.

    **Задача модуля — выдать нацеливание, а не проверить готовность размещения**
    (владелец 12.09.2026: «мы не должны проверять вызов на посадочной, наша задача только
    получить нацеливание, остальное работа трафика»). Посадочную запрашивают у площадки
    отдельным ходом, и на отправке трафику её обычно ещё нет; отказывать из-за неё значило
    бы, что кнопка не работает ровно тогда, когда нужна.

    Поэтому здесь нет ни одной ветки отказа: лестница предпочтений, последняя ступень
    которой всегда даёт адрес. Держит это прибор, проверяющий отсутствие `raise`.
    """
    # Посадочные — у пары «креатив × площадка» (с 25.09.2026): сперва этого креатива,
    # потом любого креатива той же сделки.
    url = db.execute(text("""
        SELECT st.advertiser_url FROM launch_prep_set_target st
         WHERE st.set_id = :s AND coalesce(st.advertiser_url, '') <> ''
         ORDER BY st.id LIMIT 1"""), {"s": s.id}).scalar()
    if not url:
        url = db.execute(text("""
            SELECT st.advertiser_url FROM launch_prep_set_target st
              JOIN launch_prep_creative_set cs ON cs.id = st.set_id
             WHERE cs.deal_id = :d AND coalesce(st.advertiser_url, '') <> ''
             ORDER BY st.id LIMIT 1"""), {"d": s.deal_id}).scalar()
    if not url:
        url = db.execute(text("""
            SELECT a.website FROM sales_deals d
              JOIN sales_advertisers a ON a.id = d.advertiser_id
             WHERE d.id = :d AND coalesce(a.website, '') <> ''"""),
            {"d": s.deal_id}).scalar()
    from app.launch_prep.pub_rules import web_url
    url = web_url(url) or FALLBACK_LINK          # диплинк SDK → его веб-адрес (02.10.2026)
    if not url.lower().startswith(("http://", "https://")):
        url = "https://" + url
    return url


def _read(f: LaunchPrepCreativeFile) -> bytes:
    path = inside_uploads(f.path, root=UPLOADS_ROOT)
    if path is None:
        raise TargetingCreativeError(f"некорректный путь файла в базе: {f.path}")
    if not os.path.exists(path):
        raise TargetingCreativeError(f"файл не найден в хранилище: {f.path}")
    with open(path, "rb") as fh:
        return fh.read()


# Проверка «код на месте» общая с выгрузкой РК — одно правило в одном месте.
_html_state = cr.html_state


def _html_of(db: Session, s: LaunchPrepCreativeSet, c: MsClient, ref: str) -> str:
    """HTML баннера: архив заливается загрузчиком, он же и отдаёт код."""
    f = _archive(db, s)
    up = cr.upload_zip(c, _read(f), filename=(f.original_name or "creative.zip"),
                       local_ref=ref)
    return up["html"]


def _copy_core(c: MsClient, campaign: str, *, ref: str, known: Optional[str], title: str,
               link: str, erid: str, get_zip, viewability_src) -> str:
    """Завести копию нацеливания в кабинете демоклиента — ОДНО ядро на комплект сделки и на
    страницу «Проверка креатива» (07.10.2026): второе выражение разошлось бы с первым на первой
    же правке. Возвращает хеш креатива; сохранять его — дело вызывающего.

    `get_zip` — вызывается лениво и возвращает `(байты архива, имя файла)`: архив нужен только
    там, где копию надо завести или дошить, а отказ «нет архива» стоит после проверки зависших
    попыток, как и раньше.
    """
    # Сборка — в app/dsp/assemble.py (одна на выгрузку РК и копии нацеливания, 13.10.2026): там же
    # проверка «код на месте» (объект создаётся одним вызовом, а HTML вшивается вторым, и между ними
    # связь может оборваться — владелец 17.09.2026: «а как убедиться, что баннер загружен?») и
    # отказ при зависшей прошлой попытке (аудит 01.10.2026, В-5). Маркер идёт и в ТЕЛО креатива, не
    # только в поле: DSP показывает плашку по разметке.
    def _unknown() -> None:
        raise TargetingCreativeError(
            "прошлая попытка завести копию нацеливания осталась без ответа — она могла "
            "создаться. Сверьтесь с кабинетом нацеливания DSP и отметьте результат: "
            "дашборд трафика → кнопка «В DSP» у РК → блок зависших попыток")

    try:
        built = assemble.ensure(c, campaign, assemble.Spec(
            ref=ref, known=known, title=title, link=link, adomain=TARGETING_ADOMAIN, erid=erid,
            load=get_zip, viewability_src=viewability_src, on_unknown=_unknown))
    except (cr.CreativeError, MsError, ValueError) as e:
        raise TargetingCreativeError(str(e))
    log.info("DSP: креатив нацеливания %s заведён как %s", ref, built.xxhash)
    return built.xxhash


def ensure(db: Session, s: LaunchPrepCreativeSet, *,
           client: Optional[MsClient] = None, wake: bool = True) -> str:
    """Хеш креатива нацеливания для комплекта; заводит его, если ещё нет.

    ОДИН ПРОХОД НА КОМПЛЕКТ (02.10.2026). Копию заводят три пути — отправка трафику,
    просьба о ссылке и запуск РК; без замка два одновременных видели «копии нет» и
    заводили две, а удалить лишнюю по API нечем. Второй получает «уже заводится»."""
    from app.ext_lock import DSP_TARGETING_COPY, only_one
    with only_one(DSP_TARGETING_COPY, s.id, TargetingCreativeError,
                  "Заведение копии нацеливания", where="по этому комплекту"):
        return _ensure(db, s, client=client, wake=wake)


def _ensure(db: Session, s: LaunchPrepCreativeSet, *,
            client: Optional[MsClient] = None, wake: bool = True) -> str:
    from app.dsp.config import targeting_cabinet, viewability_src

    # Раньше кабинета и кампании: слепому комплекту в DSP ходить незачем вовсе, ни за
    # копией, ни будить кампанию — и уже заведённая копия тоже ничего не покажет.
    if s.id in blind_sets(db, [s.id]):
        raise TargetingCreativeError(BLIND_TEXT)

    partner, campaign = targeting_cabinet(db)
    if not partner or not campaign:
        raise TargetingCreativeError(
            "Не задан кабинет или кампания нацеливания: Трафики → Каталог → Скрипты сайта")

    c = client or _client(partner)
    ref = f"tgt{s.id}"

    # КАМПАНИЮ ГОТОВИМ ПО ХОДУ ДЕЛА, а не требуем готовой. Полигон нацеливания живёт
    # ровно столько, сколько нужно проверке, и продлевается в момент получения — так
    # решил владелец 17.09.2026.
    # Будит ТОЛЬКО просьба о ссылке. Тихое заведение при отправке трафику кампанию не
    # трогает: проснувшаяся крутится людям двое суток, а ссылку по этому комплекту могут
    # и не попросить (аудит 23.09.2026, 4.M7).
    if wake:
        wake_campaign(db, client=c)

    # Уже заведённый креатив ПРОВЕРЯЕМ, а не берём на веру. Причина конкретная: объект
    # создаётся одним вызовом, а HTML вшивается вторым, и между ними связь может
    # оборваться. Тогда в кабинете остаётся креатив БЕЗ КОДА — ссылка на него
    # выпускается, открывается и показывает пустую страницу, по которой человек делает
    # вывод «баннер не загрузился» и идёт искать причину не там (владелец 17.09.2026:
    # «а как убедиться, что баннер загружен?»).
    known = s.ms_targeting_creative_xxhash or c.last_ok_xxhash("Creative.add", "creative", ref)

    def get_zip():
        f = _archive(db, s)
        return _read(f), (f.original_name or "creative.zip")

    xxhash = _copy_core(c, campaign, ref=ref, known=known, title=title_of(s),
                        link=_landing(db, s), erid=erid_of(s), get_zip=get_zip,
                        viewability_src=viewability_src(db))
    return _persist(db, s, xxhash)


def ensure_live(db: Session, s: LaunchPrepCreativeSet, *,
                client: Optional[MsClient] = None) -> dict:
    """Креатив нацеливания заведён, ЗАПУЩЕН и кампания его крутит — для просьбы о ссылке.

    ЗАЧЕМ (владелец 25.09.2026). Креатив в DSP заводится со статусом STOPPED. Кампанию
    мы будили, а креатив — нет: кука ставилась на то, что не крутится, страница ссылки
    выглядела успешной, а на сайте было пусто. Теперь креатив запускается здесь же.

    «Активно» говорим ТОЛЬКО по перечитанному статусу, а не по отправленной команде:
    вызов, который не упал, ещё не значит, что статус поменялся.
    Тихое заведение при отправке трафику (`ensure_quietly`) креатив не запускает — как и
    кампанию не будит.
    """
    from app.dsp.config import targeting_cabinet

    partner, campaign = targeting_cabinet(db)
    c = client or _client(partner or "")
    # Кампанию будим ЗДЕСЬ, а не внутри `ensure`: нам нужно знать, будили ли. Живёт она
    # 48 часов; истёкшую перезапускаем, и DSP раскачивается до десяти минут — человеку
    # надо сказать «поймайте через 10 минут», а не оставить гадать (владелец 25.09.2026).
    woke = wake_campaign(db, client=c) if (partner and campaign) else {"changed": []}
    xxhash = ensure(db, s, client=c, wake=False)
    ref = f"tgt{s.id}"
    return _make_live(c, campaign, xxhash, ref, woke=woke,
                      upgrade=lambda info: _upgrade_erid(c, xxhash, s, info, ref))


def _make_live(c: MsClient, campaign: str, xxhash: str, ref: str, *, woke: dict, upgrade=None) -> dict:
    """Креатив запущен и кампания его крутит — общая часть `ensure_live` и страницы
    «Проверка креатива». `upgrade(info)` — необязательная правка маркера до запуска."""
    launched = False

    def read():
        info = c.creative_get_info(xxhash) or {}
        return (info.get("status") or "").upper(), (info.get("adomain") or "").strip(), info

    st, adomain, info = read()
    # Конечный URL — ДО запуска: без него запущенный креатив не крутится. У креативов,
    # заведённых до 25.09.2026, поле пустое; правка принимает одно поле.
    if not adomain:
        c.creative_edit(xxhash, {"adomain": TARGETING_ADOMAIN}, local_ref=ref)
    if upgrade:
        upgrade(info)
    if st != RUNNING:
        c.creative_set_status(xxhash, RUNNING, local_ref=ref)
        launched = True
    st, adomain, _ = read()
    camp = ((c.campaign_get_info(campaign) or {}).get("status") or "").upper()

    reason = None
    if not adomain:
        reason = "у креатива в DSP пустой конечный URL (adomain) — без него он не крутится"
    elif st != RUNNING:
        reason = (f"креатив в DSP не запустился — статус {STATUS_RU.get(st, st or 'не прочитан')} "
                  f"({st or '—'})")
    elif camp != RUNNING:
        reason = (f"кампания нацеливания {STATUS_RU.get(camp, camp or 'не прочитана')} "
                  f"({camp or '—'})")
    # `restarted` — кампанию или креатив только что запустили: DSP раскачивается до десяти
    # минут, и баннер появится не сразу.
    return {"xxhash": xxhash, "creative_status": st or None, "campaign_status": camp or None,
            "active": reason is None, "reason": reason,
            "restarted": bool(woke.get("changed")) or launched}


def _upgrade_erid(c: MsClient, xxhash: str, s: LaunchPrepCreativeSet, info: dict,
                  ref: str) -> bool:
    """Копия с заглушкой получает ЕРИД комплекта — до запуска, чтобы первый же показ шёл
    с боевым маркером (владелец 01.10.2026). Маркер живёт в поле и в разметке (метатег и
    надпись «Реклама»), поэтому правятся оба; в разметке меняется только прежний маркер
    (заглушка или сменённый ЕРИД), остальной код баннера не трогается. Нет ЕРИД у комплекта — оставляем как есть."""
    erid = erid_of(s)
    if erid == TEST_ERID:
        return False
    html = ((info.get("data") or {}).get("html_code") or "")
    have = (info.get("erid") or "").strip()
    edit = {}
    if have != erid:
        edit["erid"] = erid
    # В разметке меняется прежний маркер копии: заглушка или сменённый ЕРИД комплекта.
    new_html = html
    for old in {TEST_ERID, have} - {"", erid}:
        new_html = new_html.replace(old, erid)
    if new_html != html:
        edit["data"] = {"html_code": new_html}
    if not edit:
        return False
    c.creative_edit(xxhash, edit, local_ref=ref)
    log.info("DSP: копия нацеливания %s получила ЕРИД комплекта %s", xxhash, s.id)
    return True


def _persist(db: Session, s: LaunchPrepCreativeSet, xxhash: str) -> str:
    """Хеш коммитится СРАЗУ: объект в чужой системе уже есть, и потерять его нельзя."""
    s.ms_targeting_creative_xxhash = xxhash
    s.ms_targeting_at = datetime.utcnow()
    db.commit()
    return xxhash


# Насколько кампания нацеливания живёт после каждого получения. Двое суток — решение
# владельца 17.09.2026, и это ровно срок жизни самой ссылки нацеливания: кампания,
# пережившая свою ссылку, крутилась бы впустую, а умершая раньше — сорвала бы проверку
# на середине.
LIVE_DAYS = 2

# Не чаще раза в 10 минут: каждое открытие дашборда трафика и сборки запуска «будило»
# кампанию заново, и правки шли по 27–42 в день — каждая с риском таймаута на стороне DSP
# (04.12.2026: 111 из 204 правок оборвались по ReadTimeout). Уже продлённое живёт: срок и
# бюджет перечитываются из `getInfo` при следующем заходе, доливка считается от потраченного.
WAKE_EVERY_MIN = 10


def wake_campaign(db: Session, *, client: Optional[MsClient] = None) -> dict:
    """Продлить срок кампании нацеливания и запустить её — В МОМЕНТ ПОЛУЧЕНИЯ.

    ПОЧЕМУ НЕ ЗАРАНЕЕ И НЕ НАВСЕГДА. Запущенная кампания крутится настоящим людям в
    пределах своих лимитов, и держать полигон открытым месяцами — платить за показы,
    которые никто не смотрит. Поэтому она спит, а просыпается ровно тогда, когда трафик
    нажал «нацелить на себя», и на два дня.

    ПОЧЕМУ НЕ ОТКАЗ. Первая редакция этой проверки (утро 17.09.2026) отказывала: «не
    запущена — покажется ничего». Отказ верен по факту, но перекладывает на человека ход,
    который система делает сама двумя вызовами.

    СРОК ТОЛЬКО ВПЕРЁД. Если кампания уже живёт дольше — не трогаем: укоротить чужой срок
    своей проверкой значит однажды погасить кампанию под чьей-то рукой.

    ЛИМИТЫ ПЕРЕНОСИМ ЦЕЛИКОМ. `Campaign.edit` принимает `limits` объектом, и посылка без
    них обнулила бы показы и бюджет — то есть тихо сняла бы потолок, ради которого они и
    стоят (замер 17.09.2026: показы 200 000, бюджет 1000).
    """
    from app.dsp.config import targeting_cabinet

    partner, campaign = targeting_cabinet(db)
    if not (partner and campaign):
        raise TargetingCreativeError(
            "Не задан кабинет или кампания нацеливания: Трафики → Каталог → Скрипты сайта")
    c = client or _client(partner)
    try:
        info = c.campaign_get_info(campaign) or {}
    except MsError as e:
        raise TargetingCreativeError(f"DSP не ответил про кампанию нацеливания: {e}")

    status = (info.get("status") or "").upper()
    # Удалённую и архивную поднять НЕЛЬЗЯ, и делать вид, что можно, — хуже отказа:
    # человек ждал бы показов от того, чего в кабинете уже нет.
    if status in ds.GONE_STATUSES:
        raise TargetingCreativeError(
            f"Кампания нацеливания «{info.get('title') or campaign}» {STATUS_RU.get(status, status)} "
            f"в кабинете DSP — нужна другая: Трафики → Каталог → Скрипты сайта")

    want_end = (datetime.utcnow() + timedelta(days=LIVE_DAYS)).date()
    end = _moment(info.get("date_end"))
    start = _moment(info.get("date_start"))
    changed = []
    limits = info.get("limits") or {}
    topped = _budget_topped_up(c, campaign, limits, start)
    extend = not end or end.date() < want_end

    # Возраст прошлой правки спрашиваем у журнала; у подменного клиента в тестах метода нет —
    # тогда не троттлим (getattr, а не try/except: отсутствие метода это не сбой).
    recent = getattr(c, "last_call_age_min", lambda *a: None)("Campaign.edit", campaign)
    if (extend or topped is not None) and (recent is None or recent >= WAKE_EVERY_MIN):
        params = {"limits": topped if topped is not None else limits,
                  "date_end": (want_end if extend else end.date()).isoformat()}
        # Начало двигаем назад, только если оно в будущем: иначе кампания «запущена», а
        # показов нет — и это ровно тот вид поломки, который выглядит как работа.
        if start and start > datetime.utcnow():
            params["date_start"] = datetime.utcnow().date().isoformat()
        elif start:
            params["date_start"] = start.date().isoformat()
        c.campaign_edit(campaign, params, local_ref=campaign)
        if extend:
            changed.append(f"срок до {want_end:%d.%m.%Y}")
        if topped is not None:
            changed.append(f"бюджет до {topped['budget']['total']}")

    if status != RUNNING:
        c.campaign_set_status(campaign, RUNNING, local_ref=campaign)
        changed.append("запущена")

    if changed:
        log.info("DSP: кампания нацеливания %s — %s", campaign, ", ".join(changed))
    return {"campaign_xxhash": campaign, "changed": changed,
            "date_end": want_end.isoformat()}


# Остаток общего бюджета кампании нацеливания, до которого его доводит каждое пробуждение (владелец 02.11.2026:
# «при добавлении креатива добивал бы до 500»). Потолок 1000 кончился к концу октября, DSP перестал выставлять кампанию
# на торги (02.11 — ноль ставок), и ссылка нацеливания открывалась, а баннера на сайте не было.
BUDGET_HEADROOM = 500


def _budget_topped_up(c, campaign: str, limits: dict, start) -> Optional[dict]:
    """Новые лимиты с общим бюджетом «потрачено + 500», если остаток меньше 500; иначе None. Остальные лимиты — как были
    (`Campaign.edit` принимает их объектом целиком). Бюджет 0 — «без ограничения»: потолка, которого не было, не ставим."""
    import math
    total = ((limits or {}).get("budget") or {}).get("total") or 0
    if not total:
        return None
    since = (start or datetime.utcnow()).date().isoformat()
    try:
        stat = c.statistic_get_period([campaign], since, datetime.utcnow().date().isoformat()) or {}
    except MsError as e:
        # Статистика не ответила — бюджет не трогаем, но будим: срок и запуск важнее доливки (ревью 02.11.2026).
        log.warning("DSP: остаток бюджета кампании нацеливания %s не посчитан: %s", campaign, e)
        return None
    spent = float((stat.get(campaign) or {}).get("spent") or 0)
    if total - spent >= BUDGET_HEADROOM:
        return None
    budget = {**(limits.get("budget") or {}), "total": math.ceil(spent + BUDGET_HEADROOM)}
    return {**limits, "budget": budget}


# ── состояние кампании нацеливания ───────────────────────────────────────────

# Кампания, в которой лежат креативы нацеливания, — ЧУЖАЯ: её заводят и останавливают
# руками в кабинете DSP, а не мы. Поэтому её состояние не хранится, а спрашивается.
RUNNING = ds.LAUNCHED
STOPPED = ds.STOPPED

# Их словарь статусов по-русски. Нужен в текстах отказа: человек читает наше сообщение,
# а видит в кабинете английское слово — поэтому в отказе стоят оба.
STATUS_RU = {ds.LAUNCHED: "запущена", ds.STOPPED: "остановлена",
             ds.DELETED: "удалена", ds.ARCHIVE: "в архиве"}


def _moment(v):
    """Их дата приходит объектом `{'date': '...', 'timezone': ...}`, а не строкой."""
    if isinstance(v, dict):
        v = v.get("date")
    if not v:
        return None
    try:
        return datetime.strptime(str(v)[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def campaign_state(db: Session, *, client: Optional[MsClient] = None) -> dict:
    """Карточка кампании нацеливания: имя, статус, сроки — и годна ли она показывать.

    ЗАЧЕМ. До 17.09.2026 в настройке стоял голый хеш, и по нему нельзя было понять
    ничего: ни какая это кампания, ни жива ли она. Кампания при этом была ОСТАНОВЛЕНА и
    закончилась 13.09 — ссылка нацеливания выпускалась, открывалась и не показывала
    ничего. Отказ молчал, потому что спросить было некому.

    Ошибка обмена возвращается полем `error`, а не исключением: это карточка для экрана,
    и недоступность DSP на ней — такая же новость, как остановленная кампания.
    """
    from app.dsp.config import targeting_cabinet

    partner, campaign = targeting_cabinet(db)
    out = {"partner_xxhash": partner, "campaign_xxhash": campaign,
           "title": None, "status": None, "date_start": None, "date_end": None,
           "running": False, "asleep": False, "reason": None, "error": None,
           # Адрес не отдаём — в нём имя поставщика (аудит 01.10.2026, К-2).
           "admin_url_set": bool((os.getenv(ENV_ADMIN_URL) or "").strip())}
    if not (partner and campaign):
        out["reason"] = ("Не задан кабинет или кампания нацеливания: "
                         "Трафики → Каталог → Скрипты сайта")
        return out

    c = client or _client(partner)
    try:
        info = c.campaign_get_info(campaign) or {}
    except MsError as e:
        out["error"] = str(e)
        out["reason"] = f"DSP не ответил про кампанию: {e}"
        return out
    if not isinstance(info, dict):
        out["reason"] = "DSP вернул не карточку кампании"
        return out

    out["title"] = info.get("title") or None
    out["status"] = info.get("status") or None
    start, end = _moment(info.get("date_start")), _moment(info.get("date_end"))
    out["date_start"] = start.isoformat() if start else None
    out["date_end"] = end.isoformat() if end else None

    # Два РАЗНЫХ отказа, и различать их обязательно: остановленную запускают одной
    # кнопкой, просроченной надо двигать даты. «Не работает» на оба случая отправляет
    # человека искать причину не там.
    now = datetime.utcnow()
    st = (out["status"] or "").upper()
    if st in ds.GONE_STATUSES:
        # Единственный настоящий отказ: поднять такую кампанию нечем.
        out["reason"] = (f"Кампания {STATUS_RU.get(st, st)} в кабинете DSP — нужна другая: "
                         f"Трафики → Каталог → Скрипты сайта")
    elif st != RUNNING or (end and end < now):
        # Спит — это НОРМА, а не поломка: полигон просыпается в момент получения
        # нацеливания и живёт двое суток (владелец 17.09.2026). Писать здесь «не
        # работает» значило бы пугать человека штатным состоянием.
        out["asleep"] = True
        out["reason"] = (f"Кампания спит: при получении нацеливания она запустится "
                         f"сама и будет жить {LIVE_DAYS} дня")
    elif start and start > now:
        out["reason"] = (f"Начало {start:%d.%m.%Y} — до этой даты показов не будет")
        out["running"] = True
    else:
        out["running"] = True
        out["reason"] = None
    return out


def ensure_quietly(db: Session, s: LaunchPrepCreativeSet, *,
                   client: Optional[MsClient] = None) -> Optional[str]:
    """При отправке креатива на согласование — завести копию И ЗАПУСТИТЬ её, без исключений.

    ПОЧЕМУ ЗАПУСК ЗДЕСЬ (владелец 25.09.2026). У DSP лаг запуска — до десяти минут. Если
    запускать по кнопке, трафик ждёт у экрана; если при отправке — к тому времени, как он
    дойдёт до креатива, всё уже крутится, и кнопка только выпускает куку. Прежнее правило
    «отправка не будит кампанию» отменено этим решением.

    Отправка на согласование по-прежнему НЕ зависит от DSP: любой сбой здесь — запись в
    лог и None, креатив всё равно уходит, а довести его сможет кнопка.
    """
    if s.id in blind_sets(db, [s.id]):
        return None
    try:
        return ensure_live(db, s, client=client)["xxhash"]
    except (TargetingCreativeError, MsError, cr.CreativeError, ValueError) as e:
        log.info("Нацеливание для комплекта %s не запущено при отправке: %s", s.id, e)
        db.rollback()
        return None


def stop_when_done(db: Session, set_id: int, *, client: Optional[MsClient] = None) -> bool:
    """Креатив ушёл из конвейера — остановить его копию нацеливания. True — остановили.

    «Ушёл» — трафик ответил по ВСЕМ площадкам креатива (нет строки «трафики» без
    вердикта). Дальше копию крутить незачем: кука трафику больше не нужна, а показы идут
    настоящим людям (владелец 25.09.2026).

    Решение трафика к этому моменту уже записано, поэтому любой сбой DSP здесь — лог, а
    не ошибка: откатывать вердикт из-за чужой системы нельзя.
    """
    row = db.query(LaunchPrepCreativeSet).filter(LaunchPrepCreativeSet.id == set_id).first()
    if not row or not row.ms_targeting_creative_xxhash:
        return False
    waiting = db.execute(text(
        "SELECT count(*) FROM launch_prep_review WHERE set_id = :s AND kind = 'трафики' "
        "AND verdict IS NULL"), {"s": set_id}).scalar()
    if waiting:
        return False
    try:
        from app.dsp.config import targeting_cabinet
        partner, _campaign = targeting_cabinet(db)
        c = client or _client(partner or "")
        c.creative_set_status(row.ms_targeting_creative_xxhash, STOPPED,
                              local_ref=f"tgt{set_id}")
    except (MsError, TargetingCreativeError, ValueError) as e:
        log.info("Нацеливание комплекта %s не остановлено: %s", set_id, e)
        return False
    return True


__all__ = ["aim_gate", "ensure", "ensure_quietly", "campaign_state", "wake_campaign",
           "TargetingCreativeError", "TITLE_PREFIX", "FALLBACK_LINK", "TEST_ERID",
           "RUNNING", "LIVE_DAYS"]

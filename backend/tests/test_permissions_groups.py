"""Группы прав должны совпадать с контурами меню, а ключи — не меняться никогда.

Ключ права — это то, чем в базе записан доступ конкретного человека. Переименование
ключа молча отнимает доступ у всех, у кого он был: строка в role_permissions
перестаёт совпадать. Поэтому список ключей зафиксирован здесь дословно.
"""
from app.permissions import SECTIONS

CONTOURS = {"Финансы", "Продажи", "Аккаунты", "Паблишеры", "Трафики",
            "Справочники", "Ядро"}

EXPECTED_KEYS = {
    "dashboard", "pl", "balance", "planfact", "receivables",
    # Добавлен 2026-08-17: у «Фин. отчёта» появилось своё право (был на pl).
    "finreport",
    "sales_dashboard", "sales_registry", "sales_analytics", "year_plan",
    # Добавлен 2026-10-22: «Статусы продаж» — своё право (владелец), бэкфилл по реестру сделок.
    "sales_status",
    "sales_plan",
    "sk_terms",
    "sk_special",
    # Добавлен 2026-08-17 вместе с дашбордом аккаунта (очередь «Что делать»).
    "accounts_dashboard",
    # Добавлены 2026-08-25 вместе с обвязкой ОРД. `ord` — зеркало справочников,
    # `ord_submit` отделён потому, что запись в ЕРИР необратима: маркер, ушедший
    # в реестр, не отменяется нажатием «отмена».
    "ord", "ord_submit",
    # Добавлен 2026-08-26 вместе с модулем креативов (сбор запуска). Выпуск ЕРИД остался
    # под `ord_submit`: за одним правом — одна необратимость.
    "creatives",
    # Добавлен 2026-10-07: страница «Проверка креатива» (аккаунты), своя секция.
    "creative_check",
    "media_plans", "media_plans_editor",
    "operations", "import",
    "counterparties", "contracts", "annexes", "annex_templates", "legal_requests", "master_deals", "master_deals_finance", "master_deals_revert", "onec_desk", "dir_advertisers", "dir_agencies", "dir_publishers",
    # Добавлен 2026-08-20: экран «Заполнение» отделён от реестра площадок (только view).
    "dir_publishers_bulk",
    # Добавлен 2026-08-28 вместе с контуром кабинета паблишера: учётки внешних лиц.
    "dir_publishers_cabinets",
    # Добавлен 2026-09-29: матрица согласований площадка × РК, только view.
    "dir_publishers_approvals",
    # Добавлен 2026-10-09: «Аудитория» — заявленное площадкой рядом с измеренным нами; без бэкфилла.
    "dir_publishers_audience",
    "dir_publishers_interaction",
    # Добавлен 2026-09-29: особенности площадок для трафика («трафик админ»).
    "traffic_publisher_rules",
    # Добавлен 2026-11-07: премодерация внешней рекламы SSP; бэкфилл «Админ Трафик» и «Трафик».
    "traffic_premod",
    # Добавлен 2026-12-01: кнопка «Обновить» на экране премодерации — ОТДЕЛЬНОЕ право
    # («отдельная настройка на доступ к ней»), чтобы выдавать сбор очереди не всем, кто решает.
    "traffic_premod_sync",
    # Добавлен 2026-09-06: экран «Добавить данные». Только view — см. комментарий в SECTIONS.
    "directory_add",
    # Добавлен 2026-08-28 вместе с контуром «Трафики»: очередь проверки материала.
    "traffic_queue",
    # Добавлен 2026-09-01 вместе с экраном «Каталог площадок»: МС-реквизиты + блоки.
    "traffic_catalog",
    # Добавлен 2026-10-03 вместе со страницей «Трафики → Статистика».
    "traffic_stats",
    # Добавлен 2026-10-05 вместе со страницей «Трафики → Биддер».
    "bidder",
    # Добавлен 2026-10-11: экран «Проверка РК»; без бэкфилла.
    "traffic_check",
    # Добавлен 2026-10-13: экран «Отчёт по РК»; бэкфилл — ролям с просмотром дашборда трафика.
    "rk_report",
    # Добавлен 2026-09-02 вместе с дашбордом открутки РК (этап 3b).
    "traffic_dashboard",
    # dsp_demo / weborama_demo сняты 02.10.2026 вместе с демо-экранами.
    "settings_balances", "settings_articles", "settings_pipelines",
    "settings_services", "settings_audit",
    # Добавлен 2026-08-16 вместе с разделом «Бэклог отладки» (routers/backlog.py).
    "settings_backlog",
    "settings_bugs",
    "settings_mail",
}


def test_groups_are_contours():
    """Сравнение строгое, а не «подмножество»: иначе тест останется зелёным, когда
    все права схлопнутся в один контур — а такая раскладка бессмысленна, хотя
    формально ничего лишнего в ней нет."""
    groups = {s["group"] for s in SECTIONS}
    assert groups == CONTOURS, (
        f"Лишние группы: {groups - CONTOURS}; опустевшие контуры: {CONTOURS - groups}"
    )


def test_permission_keys_unchanged():
    keys = {s["key"] for s in SECTIONS}
    assert keys == EXPECTED_KEYS, (
        f"Пропали: {EXPECTED_KEYS - keys}; появились: {keys - EXPECTED_KEYS}"
    )


def test_every_section_has_view():
    for s in SECTIONS:
        assert "view" in s["actions"], f"У раздела {s['key']} нет действия view"


def test_registry_and_usage_match():
    """Реестр секций и то, чем реально закрыты ручки, — одно и то же множество.

    Две молчаливые ошибки ловятся здесь и больше нигде:

    · **опечатка в имени секции.** `require_permission("creativs", …)` не падает: секция
      просто не находится в `role_permissions`, и ручка отказывает ВСЕМ, кроме админа.
      Со стороны это выглядит как «у меня нет прав», а не как ошибка в коде — и чинят
      это раздачей прав на несуществующую секцию;

    · **осиротевшая секция.** Ключ остался в реестре, а последняя ручка, которой он
      закрывал, переименована или удалена. В конструкторе ролей появляется галочка,
      которая ничего не открывает, — и однажды кто-то на неё положится.

    Читается через метку `_perm_sections` на замыкании: снаружи зависимость неотличима
    от любой другой, и обойти ручки было бы нечем.
    """
    from fastapi.routing import APIRoute

    import app.main as main_module

    def walk(dep, acc):
        for sub in dep.dependencies:
            if sub.call is not None:
                acc.append(sub.call)
            walk(sub, acc)

    used = set()
    for route in main_module.app.routes:
        if not isinstance(route, APIRoute):
            continue
        found = []
        walk(route.dependant, found)
        for call in found:
            used.update(getattr(call, '_perm_sections', ()) or ())

    registered = {s['key'] for s in SECTIONS}
    assert not (used - registered), (
        f"ручки закрыты несуществующими секциями: {sorted(used - registered)} — "
        "такая ручка отказывает всем, кроме админа, и выглядит как нехватка прав"
    )
    assert not (registered - used), (
        f"секции есть в реестре, но ничего не закрывают: {sorted(registered - used)} — "
        "в конструкторе ролей появляется галочка, которая ничего не открывает"
    )

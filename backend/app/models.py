from sqlalchemy import Column, Integer, String, Float, Date, DateTime, ForeignKey, Text, Boolean, Numeric
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship, validates
from sqlalchemy.sql import func
from datetime import datetime
from app.database import Base

class Role(Base):
    __tablename__ = "roles"
    id = Column(Integer, primary_key=True)
    key = Column(String, unique=True, nullable=False)
    label = Column(String, nullable=False)
    is_system = Column(Integer, default=0)  # 1 — системная роль (admin/manager/viewer), нельзя изменить/удалить
    created_at = Column(DateTime, server_default=func.now())
    # Рабочая группа роли (для конструктора МП): 'seller' / 'account' / 'traffic' / None.
    # Пользователи наследуют её через свою роль — это классификация «кто продавец/аккаунт»,
    # отдельная от прав доступа. is_master — «мастер группы» (помечается ★ в пикерах МП).
    staff_group = Column(String)
    is_master = Column(Boolean, nullable=False, default=False)
    permissions = relationship("RolePermission", back_populates="role", cascade="all, delete-orphan")

class RolePermission(Base):
    __tablename__ = "role_permissions"
    id = Column(Integer, primary_key=True)
    role_id = Column(Integer, ForeignKey("roles.id"), nullable=False)
    section = Column(String, nullable=False)  # dashboard / pl / balance / planfact / operations / import / settings_balances
    can_view = Column(Integer, default=0)
    can_create = Column(Integer, default=0)
    can_edit = Column(Integer, default=0)
    can_delete = Column(Integer, default=0)
    can_view_operations = Column(Integer, default=0)  # counterparties: показывать операции в карточке
    can_approve = Column(Integer, default=0)          # согласование: креативы и очередь трафика (не МП — стейт-машина снята 30.08.2026)
    # Кнопка «Обновить» на экране премодерации (01.12.2026): дополнительная функция внутри раздела,
    # в конструкторе ролей — отдельный ромб ◆. Миграция `2026-12-01_role_permissions_can_sync.sql`.
    can_sync = Column(Integer, default=0)
    # Видимость сделок: 'all' — все, 'own' — только свои (где пользователь сейлз/аккаунт
    # через SalesRep.user_id). Осмысленно для секции sales_dashboard.
    deals_scope = Column(String, default="all")
    role = relationship("Role", back_populates="permissions")

class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    email = Column(String, unique=True, nullable=False)
    hashed_password = Column(String, nullable=False)
    role_id = Column(Integer, ForeignKey("roles.id"), nullable=False)
    is_active = Column(Integer, default=1)
    # Счётчик отзыва токенов: растёт при каждой смене активности (выключил/включил), входит в отпечаток
    # токена `pwv`. Без него возврат `is_active = 1` оживлял токены, выданные до выключения, а учётку
    # удалить нельзя (на неё ссылается журнал). Миграция 2026-10-07_users_token_epoch.sql.
    token_epoch = Column(Integer, nullable=False, default=0, server_default="0")
    created_at = Column(DateTime, server_default=func.now())
    consent_accepted_at = Column(DateTime, nullable=True)  # 152-ФЗ: момент принятия согласия на обработку ПДн
    bitrix_user_id = Column(String, nullable=True)  # привязка к сотруднику в Битрикс24 (ручной выбор в настройках)
    # Профиль уведомлений (app/notify). NULL = профиль по умолчанию (is_default).
    # Сознательно отдельно от роли: роль = «что можно видеть», профиль = «что касается».
    notification_profile_id = Column(Integer, ForeignKey("notification_profiles.id"), nullable=True)
    # Тема интерфейса: light / dark / graphite / pink / japandi, пусто — Navy день (с 19.11.2026; миграции 2026-10-22_user_theme*.sql).
    theme = Column(String(12), nullable=True)
    role = relationship("Role")

class AuditLog(Base):
    __tablename__ = "audit_log"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    user_name = Column(String)  # денормализовано — видно даже если пользователя удалят/деактивируют
    action = Column(String, nullable=False)  # login_success / login_failed / create_user / update_user / create_operation / ...
    entity_type = Column(String, nullable=True)  # user / operation / ...
    entity_id = Column(Integer, nullable=True)
    details = Column(Text, nullable=True)
    created_at = Column(DateTime, server_default=func.now())

class Article(Base):
    __tablename__ = "articles"
    id = Column(Integer, primary_key=True)
    name = Column(String, unique=True, nullable=False)
    group = Column(String)
    subgroup = Column(String)
    type = Column(String)  # income / expense
    sort_order = Column(Integer, default=0)  # порядок вывода в справочнике статей и в выпадающих списках
    # Строка финансового отчёта — единственный источник отнесения статьи к строке P&L.
    # Заведена миграцией 2026-08-18_article_pl_line.sql, там же список значений и причина,
    # почему это отдельное поле, а не group (одна группа законно собирает статьи с разной
    # судьбой в отчёте — например, НАЛОГИ). NULL — не размечена: суммы не теряются, а
    # показываются строкой «Требует разметки».
    pl_line = Column(String, nullable=True)
    operations = relationship("Operation", back_populates="article")

class ArticleGroup(Base):
    __tablename__ = "article_groups"
    # Справочник групп статей верхнего уровня. Группа у статьи (Article.group) хранится как строка
    # (денормализовано, чтобы reports.py читал её напрямую), а эта таблица — канонический список
    # допустимых имён групп для строгого выпадающего списка и для пустых, ещё не заполненных групп.
    # Сидируется из существующих Article.group при старте (seed_article_groups в main.py).
    id = Column(Integer, primary_key=True)
    name = Column(String, unique=True, nullable=False)
    sort_order = Column(Integer, default=0)

class Counterparty(Base):
    __tablename__ = "counterparties"
    id = Column(Integer, primary_key=True)
    name = Column(String, unique=True, nullable=False)
    vat_rate = Column(Float, default=0)  # УСТАРЕЛО (2026-07-16): одна ставка на контрагента не покрывает случай
    # «по доходным НДС 22%, по расходным (премии за объём) 0%» — см. vat_rate_income/vat_rate_expense ниже.
    # Колонка не удалена (см. CLAUDE.md про осторожность с деструктивными изменениями), но больше
    # не читается/не пишется через API/UI — оставлена для истории.
    # НДС и статья по умолчанию раздельно по направлениям (2026-07-16, add_vat_article_defaults.sql).
    # NULL = не задано (автоподстановка в форме операций просто не сработает). Заполняются бэкфиллом
    # scripts/backfill_vat_articles.py (НДС — из самой свежей операции направления, чтобы не тянуть 20%
    # из эпохи до перехода 20→22%; статья — самая частая) и далее редактируются в карточке контрагента.
    vat_rate_income = Column(Float, nullable=True)
    vat_rate_expense = Column(Float, nullable=True)
    default_article_income_id = Column(Integer, ForeignKey("articles.id"), nullable=True)
    default_article_expense_id = Column(Integer, ForeignKey("articles.id"), nullable=True)
    inn = Column(String, nullable=True)
    kpp = Column(String, nullable=True)
    ogrn = Column(String, nullable=True)
    okpo = Column(String, nullable=True)
    address = Column(Text, nullable=True)
    phone = Column(String, nullable=True)
    email = Column(String, nullable=True)
    edo_id = Column(String, nullable=True)
    director_name = Column(String, nullable=True)
    # Как сторона представляется в шапке приложения: «в лице Генерального директора
    # Кинчикова Павла Сергеевича, действующего на основании Устава». ФИО было и раньше,
    # должности и основания полномочий не было ни одного (миграция 2026-09-05).
    signer_position = Column(String(200), nullable=True)   # «Генеральный директор»
    signer_basis = Column(String(300), nullable=True)      # «Устава», «Доверенности № … от …»
    # Место подписания. На контрагенте, а не константой в коде: у нашего юрлица это
    # «г. Москва», и когда юрлиц станет несколько, город поедет вместе с ними.
    signed_place = Column(String(200), nullable=True)
    # Форма организации (2026-11-05_counterparty_legal_form.sql): значения — app/legal_form.FORMS; ОРД берёт её отсюда.
    legal_form = Column(String(32), nullable=True)
    website = Column(String, nullable=True)
    address_fact = Column(Text, nullable=True)
    status = Column(String, nullable=False, default="действующий")  # действующий / виртуальный — скрытый параметр, пока без отображения в UI
    group_override = Column(String, nullable=True)  # ручная "Группа" в реестре — приоритетнее авто-вычисленной самой частой статьи
    contract_number = Column(String, nullable=True)  # УСТАРЕЛО: дублировало 1:N таблицу Contract под видом 1:1 поля. Заменено
    # привязкой Contract.counterparty_id (см. ниже) + Counterparty.contracts. Колонка не удалена и не трогается существующими
    # значениями (см. CLAUDE.md про осторожность с деструктивными изменениями), но больше не читается/не пишется через
    # API/UI (routers/counterparties.py, directories.js) — оставлена для истории.
    contract_date = Column(Date, nullable=True)  # УСТАРЕЛО — см. комментарий к contract_number выше.
    note = Column(Text, nullable=True)  # примечание (например, по дебиторке) — свободный текст
    term_days = Column(Integer, nullable=True)  # отсрочка платежа в днях; NULL = берётся DEFAULT_TERM_DAYS (см. reports.py)
    is_own_company = Column(Boolean, default=False, nullable=False)  # наше юрлицо — используется как плательщик/получатель
    ord_client_id = Column(String, nullable=True)  # id юрлица в зеркале ОРД (backend/migrations/2026-08-25_ord_mirror_v2.sql).
    # Контур, выдавший ord_client_id (demo|prod), и когда сверялись. Правило то же,
    # что у договоров: идентификатор без контура неотличим от боевого.
    ord_env = Column(String(8))
    ord_synced_at = Column(DateTime)
    # СК (агентская комиссия, владелец 14.10.2026; миграция 2026-10-14_sk_mode.sql): способ выплаты и базовый %.
    # На закрытии сделки значения копируются и правятся там (app/final_recon) — смена здесь закрытые сделки не двигает.
    sk_mode = Column(String(16))          # постоплата | скидка в счёт | NULL — не задано
    sk_percent = Column(Float)            # базовый % СК; NULL — СК нет
    # Настоящий id приходит только из API ОРД (этап 2, ещё не реализован) — в выгрузке кабинета его нет вовсе,
    # только ИНН и название. До этапа 2 колонка остаётся пустой: до 2026-08-25 сюда писался суррогат
    # 'xlsx:<ИНН>' под условием «если пусто», из-за чего настоящий id уже никогда не смог бы сюда попасть
    # (находка ревью I2). app/ord/importer.py факт «контрагент встретился в выгрузке ОРД» теперь только
    # СЧИТАЕТ (stat['clients']), не пишет — контрагент этим импортом не заводится и не помечается.
    operations = relationship("Operation", back_populates="counterparty",
                             foreign_keys="Operation.counterparty_id")
    contracts = relationship("Contract", back_populates="counterparty",
                             foreign_keys="Contract.counterparty_id")
    own_contracts = relationship("Contract", back_populates="own_company",
                                 foreign_keys="Contract.own_company_id")
    bank_accounts = relationship("CounterpartyBankAccount", back_populates="counterparty",
                                 cascade="all, delete-orphan", order_by="CounterpartyBankAccount.sort_order")


class CounterpartyBankAccount(Base):
    __tablename__ = "counterparty_bank_accounts"
    id = Column(Integer, primary_key=True)
    counterparty_id = Column(Integer, ForeignKey("counterparties.id"), nullable=False)
    bank_name = Column(String, nullable=True)   # краткое наименование банка (ПолучательБанк1)
    bank_city = Column(String, nullable=True)   # город банка (ПолучательБанк2)
    rs = Column(String, nullable=True)          # расчётный счёт (ПолучательСчет)
    ks = Column(String, nullable=True)          # корреспондентский счёт (ПолучательКорсчет)
    bik = Column(String, nullable=True)         # БИК банка (ПолучательБИК)
    sort_order = Column(Integer, default=0)
    counterparty = relationship("Counterparty", back_populates="bank_accounts")

class Contract(Base):
    __tablename__ = "contracts"
    id = Column(Integer, primary_key=True)
    contract_number = Column(String, nullable=True)  # № договора — в файле встречаются и строки, и числа, храним как текст
    contract_date = Column(Date, nullable=True)  # дата договора
    inn = Column(String, nullable=True)
    counterparty_name = Column(String, nullable=True)  # ООО КОНТРАГЕНТ — текстовое поле. Раньше это был единственный способ
    # связать договор с контрагентом (без FK). Теперь это денормализованный снимок, синхронизируемый с Counterparty.name
    # на сервере при наличии counterparty_id (см. routers/contracts.py) — не редактируется напрямую для привязанных строк.
    # Для строк без привязки (counterparty_id is NULL, не успели сопоставить — см. link_contracts_to_counterparties.py)
    # остаётся обычным свободным текстом, как раньше.
    counterparty_id = Column(Integer, ForeignKey("counterparties.id"), nullable=True)  # FK на единый реестр контрагентов
    # ("единый источник данных для всех полей контрагент в системе" — см. CLAUDE.md). NULL = историческая строка, ещё не
    # сопоставленная с реестром (см. link_contracts_to_counterparties.py); обязателен при создании НОВОГО договора
    # (проверяется в create_contract, не на уровне Pydantic-модели, т.к. она общая с update_contract).
    own_company_id = Column(Integer, ForeignKey("counterparties.id"), nullable=True)  # наше юрлицо — сторона договора
    # Последний номер приложения, выданный ВНЕ системы. Нумерация ведётся внутри договора
    # (владелец 05.09.2026), и почти у всех договоров приложения уже есть: у «Уайт Бокс
    # Медиа» дошли до 73. Взять максимум автоматически из `operations.ds_num` нельзя —
    # там встречается мусор вроде 590425, поэтому число ставит человек, один раз.
    # Следующий номер = max(annex_start_no, максимум наших) + 1.
    annex_start_no = Column(Integer, nullable=True)
    counterparty = relationship("Counterparty", back_populates="contracts",
                                foreign_keys=[counterparty_id])
    own_company   = relationship("Counterparty", back_populates="own_contracts",
                                 foreign_keys=[own_company_id])
    marketing_name = Column(String, nullable=True)  # НАЗВАНИЕ МАРКЕТИНГОВОЕ
    cooperation_format = Column(String, nullable=True)  # ФОРМАТ СОТРУДНИЧЕСТВА
    # Каким словом называется ДС по этому договору: 'приложение' | 'дс'. NULL = «приложение».
    # Тумблер у ДОГОВОРА (владелец 31.10.2026), формы слова — app/annex_tpl/doc_kind.py.
    # Миграция 2026-10-31_annex_doc_kind_and_legal_name.sql.
    annex_word = Column(Text, nullable=True)
    services = Column(Text, nullable=True)  # УСЛУГИ
    end_date_text = Column(String, nullable=True)  # ДАТА ОКОНЧАНИЯ ДОГОВОРА — текст, формат в исходнике непостоянный
    prolongation = Column(String, nullable=True)  # ПРОЛОНГАЦИЯ — свободный текст в БД, фронт ограничивает списком (PROLONGATION_OPTIONS в settings.js)
    payment_form = Column(String, nullable=True)  # ФОРМА ОПЛАТЫ
    payment_term = Column(String, nullable=True)  # УСТАРЕЛО: старое текстовое "срок оплаты". Заменено на payment_term_days/payment_term_condition (см. migrate_payment_term.py). Колонка не удалена (см. CLAUDE.md про осторожность с деструктивными изменениями) и не используется в API/UI — оставлена для истории.
    payment_term_days = Column(Integer, nullable=True)  # срок оплаты, кол-во дней
    issue_channel = Column(String(10), nullable=True)  # как выставляем закрывающие: 'ЭДО' | 'бумага'; NULL — не задан (2026-10-19_contract_issue_channel.sql)
    payment_term_condition = Column(String, nullable=True)  # срок оплаты, условие: С даты УПД / С даты АКТ / По периоду — свободный текст в БД, фронт ограничивает списком
    note = Column(Text, nullable=True)
    document_link = Column(String, nullable=True)   # URL на документ в ЭДО или другой системе — открывается по кнопке 🔗
    attached_filename = Column(String, nullable=True)  # имя файла, сохранённого на сервере в /app/uploads/contracts/; NULL = файл не прикреплён
    # Пометка ОРД (backend/migrations/2026-08-25_ord_mirror_v2.sql, app/ord/importer.py) — договор не заводится
    # импортом, только помечается, когда находится по номеру (со сведением кириллицы/латиницы) или по ИНН контрагента.
    ord_contract_id = Column(String, nullable=True)  # id договора/ДС в ОРД; уникален среди непустых (ux_contracts_ord_contract)
    # Контур, выдавший ord_contract_id (demo|prod). Пусто — идентификатора ещё нет.
    ord_env = Column(String(8))
    ord_kind = Column(String, nullable=True)  # 'final' доходный (заказчик платит нам) | 'outer' расходный (платим мы площадке)
    ord_status = Column(String, nullable=True)  # статус регистрации в ЕРИР на момент последней сверки
    ord_synced_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, server_default=func.now())

# Словарь статусов операции — ОДИН на систему (перенесён из routers/operations.py 09.11.2026). Отчёты, дебиторка, карточки и
# напоминания сравнивают статус буквально: строка мимо словаря выпадает из всех сводок, оставаясь в журнале. Так и случилось:
# мост мастер-сделки писал «план поступлений» строчными (прод, 21 операция за октябрь). Модель статус не отвергает намеренно:
# ручки проверяют его сами (`routers/operations._operation_problem`) и собирают проблемы импорта построчно, исключение в модели
# превратило бы их в 500. Код, создающий операции сам, берёт статус ОТСЮДА.
OPERATION_STATUSES = ("ОПЛАЧЕНО", "ПЛАН ПОСТУПЛЕНИЙ", "ПЛАН ОПЛАТ")
PAID, PLAN_INCOME, PLAN_EXPENSE = OPERATION_STATUSES


class Operation(Base):
    __tablename__ = "operations"
    id = Column(Integer, primary_key=True)
    date = Column(Date, nullable=False)
    status = Column(String, nullable=False)  # оплачено / план оплат / план поступлений
    income = Column(Float, default=0)
    expense = Column(Float, default=0)
    bank = Column(String)
    bank_account_id = Column(Integer, ForeignKey("bank_accounts.id", ondelete="SET NULL"), nullable=True, index=True)
    period = Column(String)
    vat_rate = Column(Float, default=0)
    vat_fact = Column(Float, default=0)
    article_id = Column(Integer, ForeignKey("articles.id"))
    counterparty_id = Column(Integer, ForeignKey("counterparties.id"))
    ds_num = Column(String)
    invoice = Column(String)
    invoice_date = Column(Date)
    description = Column(String)
    document_link = Column(String)
    own_company_id = Column(Integer, ForeignKey("counterparties.id"), nullable=True)  # наше юрлицо-плательщик/получатель
    # Мост из мастер-сделки: операция = счёт комплекта УПД (2026-10-20_master_deal_operation_bridge.sql; app/master_deal/bridge.py)
    master_deal_upd_id = Column(Integer, ForeignKey("master_deal_upds.id", ondelete="SET NULL"), nullable=True)
    # Материнская операция: эта — отделённая от неё часть (частичная оплата). Ссылка всегда
    # на корень цепочки. Миграция 2026-09-23_operation_parent.sql, там же смысл и правила.
    parent_operation_id = Column(Integer, ForeignKey("operations.id", ondelete="SET NULL"),
                                 nullable=True, index=True)
    # План оплат — отметка «платим в это окно», не статус (2026-11-02_operation_pay_plan.sql).
    pay_plan_at = Column(DateTime, nullable=True)
    pay_plan_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, server_default=func.now())
    created_by = Column(Integer, ForeignKey("users.id"))
    article = relationship("Article", back_populates="operations")
    counterparty = relationship("Counterparty", back_populates="operations",
                                foreign_keys="Operation.counterparty_id")
    own_company  = relationship("Counterparty", foreign_keys="Operation.own_company_id")
    files = relationship("OperationFile", back_populates="operation",
                         cascade="all, delete-orphan", order_by="OperationFile.id")

    @validates("status")
    def _paid_leaves_pay_plan(self, key, value):
        """Оплаченное уходит из плана оплат (решение владельца 02.11.2026). Здесь, а не в ручках:
        в «ОПЛАЧЕНО» ведут форма, массовая правка, частичная оплата и импорт."""
        if value == PAID:
            self.pay_plan_at = None
            self.pay_plan_by = None
        return value

    @validates("period")
    def _store_period_in_one_form(self, key, value):
        """Квартал в любом написании (`2025-Q1`, «1 квартал 2025») пишется как `Q1 2025`: так его хранят 124
        операции и так его ждут отчёты и сортировка. Здесь, а не в каждой ручке: период пишут создание,
        правка, массовая правка и импорт (решение владельца 07.10.2026, см. `app/periods.py`)."""
        from app.periods import normalize_period
        return normalize_period(value)

    @validates("ds_num")
    def _store_ds_num_short(self, key, value):
        """Номер ДС / приложения — коротко, «ДС № 12» / «ПР № 64», в любом входящем написании (правило владельца 18.11.2026,
        `app/ds_label.py`). Здесь, а не в ручках: номер пишут форма, массовая правка, импорт и мост мастер-сделки."""
        from app.ds_label import short
        return short(value)


class CreditLine(Base):
    """Кредитная линия (миграции 2026-11-02_credit_lines.sql, 2026-11-10_credit_line_counterparty.sql). Свободно = лимит − выбрано.
    С 10.11.2026 «выбрано» считается по оплаченным операциям тела кредита (разметка `loan_body`) с банком-контрагентом линии
    (`app.credit_lines`); ручное `used_amount` заморожено — только у линий без контрагента. Закрытую линию выключают, не удаляют."""
    __tablename__ = "credit_lines"
    id = Column(Integer, primary_key=True)
    bank = Column(String, nullable=False)
    bank_id = Column(Integer, ForeignKey("banks.id", ondelete="SET NULL"), nullable=True, index=True)
    limit_amount = Column(Numeric(15, 2, asdecimal=False), nullable=False)
    used_amount = Column(Numeric(15, 2, asdecimal=False), nullable=False, default=0)
    counterparty_id = Column(Integer, ForeignKey("counterparties.id", ondelete="SET NULL"))   # банк — по его операциям «выбрано»
    as_of = Column(Date)
    note = Column(Text)
    is_active = Column(Boolean, nullable=False, default=True)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"))


class OperationFile(Base):
    """Скан документа, приложенный к операции. Создаётся миграцией
    2026-08-24_operation_files.sql, там же причина отдельной таблицы.

    Часть первички живёт только на бумаге: в реестр Диадока она не попадает, а
    `document_link` указывает наружу. Файлов на операцию бывает несколько — счёт,
    акт, УПД, — поэтому таблица, а не колонки.
    """
    __tablename__ = "operation_files"
    id = Column(Integer, primary_key=True)
    operation_id = Column(Integer, ForeignKey("operations.id", ondelete="CASCADE"),
                          nullable=False, index=True)
    # Относительный ключ от корня хранилища ('operations/op12_ab34_akt.pdf'), а не
    # абсолютный путь и не голое имя: только он переживает и смену тома, и переезд
    # в S3. Соглашение — docs/TASK_единый_стандарт_хранения_документов.md.
    path = Column(String, nullable=False)
    original_name = Column(String, nullable=False)
    size_bytes = Column(Integer)
    uploaded_at = Column(DateTime, server_default=func.now())
    uploaded_by = Column(Integer, ForeignKey("users.id"))
    # Снимок имени, как в audit_log: кто приложил, видно и после отключения учётки.
    uploaded_by_name = Column(String)
    operation = relationship("Operation", back_populates="files")


class LoginAttempt(Base):
    """Хранит счётчик неудачных попыток входа и время разблокировки для каждого email.
    Одна строка на email — при успешном входе сбрасывается (не удаляется).
    Таблица создаётся автоматически через Base.metadata.create_all() при старте backend.
    Преимущество перед in-memory dict (_LOGIN_ATTEMPTS): переживает перезапуск контейнера."""
    __tablename__ = "login_attempts"
    id = Column(Integer, primary_key=True)
    email = Column(String(255), nullable=False, unique=True, index=True)
    failed_count = Column(Integer, default=0, nullable=False)
    locked_until = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class Notification(Base):
    """In-app уведомление пользователю (общее, переиспользуемое). Создаётся при событиях
    (напр. смена статуса медиаплана). Таблица создаётся через create_all() при старте."""
    __tablename__ = "notifications"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String(40))                 # напр. 'mp_status'
    title = Column(String(300), nullable=False)
    body = Column(Text)
    link = Column(String(300))                # куда вести по клику, напр. /accounts/mp/123
    entity_type = Column(String(40))
    entity_id = Column(Integer)
    # Схлопывание, тон сработки и гашение (миграция 2026-09-14_notification_dedup.sql).
    # Уведомление — СОСТОЯНИЕ объекта, а не след события: повтор обновляет строку,
    # ухудшение тона делает её снова непрочитанной, исчезнувшая причина — гасит.
    dedup_key = Column(String(120), index=True)
    tone = Column(String(8))
    # Плашки фактов и метка объекта (миграция 2026-09-14_notification_facts.sql).
    # Числа приходят готовыми строками от события — панель, почта и телеграм
    # отрисовывают одно и то же, а не считают каждый своё.
    facts = Column(JSONB, nullable=False, default=list)
    # ЗАМОРОЖЕНО 14.09.2026 аудитом: строка панели код не показывает — он и так стоит
    # в «где» («7E2JWE · Эспумизан 09»). Колонка остаётся (правило проекта: не дропаем),
    # но не пишется и не отдаётся. Код объекта в ПИСЬМЕ живёт своей колонкой —
    # `notification_deliveries.code`, и там он читается досылкой.
    code = Column(String(20))
    resolved_at = Column(DateTime)
    is_read = Column(Boolean, nullable=False, default=False, index=True)
    created_at = Column(DateTime, server_default=func.now(), index=True)

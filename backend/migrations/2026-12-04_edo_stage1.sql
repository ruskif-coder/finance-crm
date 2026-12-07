-- ЭДО, этап 1: исходящие документы (04.12.2026, план `docs/ПЛАН_ЭДО_этап1.md`, версия 3).
--
-- Шесть таблиц: конверт, документы конверта, сырые события, курсор синхронизации, заявки, доп. документы.
-- Существующие таблицы не меняются. Накат повторный: все объекты создаются с IF NOT EXISTS.
--
-- Конверт — транспортная упаковка. Виды: `старт` (только ДС стартового пакета), `пакет` (ДС + комплекты + отчёты),
-- `перевыпуск` (только исправленные документы), `доп` (прочие документы). На пакет — один активный черновик.

CREATE TABLE IF NOT EXISTS edo_messages (
    id              serial PRIMARY KEY,
    master_deal_id  integer NOT NULL REFERENCES master_deals(id) ON DELETE CASCADE,
    kind            varchar(16) NOT NULL,
    message_id      varchar(80),
    state           varchar(16) NOT NULL DEFAULT 'черновик',
    meta            jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_by      integer REFERENCES users(id),
    created_at      timestamp NOT NULL DEFAULT now(),
    sent_at         timestamp,
    CONSTRAINT edo_messages_kind_chk  CHECK (kind IN ('старт', 'пакет', 'перевыпуск', 'доп')),
    CONSTRAINT edo_messages_state_chk CHECK (state IN ('черновик', 'отправлен', 'удалён'))
);
CREATE INDEX IF NOT EXISTS ix_edo_messages_deal ON edo_messages(master_deal_id);
CREATE UNIQUE INDEX IF NOT EXISTS ux_edo_messages_draft ON edo_messages(master_deal_id) WHERE state = 'черновик';
CREATE UNIQUE INDEX IF NOT EXISTS ux_edo_messages_message_id ON edo_messages(message_id) WHERE message_id IS NOT NULL;

-- Документ в конверте: ДС (annex_id) или УПД/счёт (upd_id). Счёт — отдельная сущность Диадока, но часть комплекта.
CREATE TABLE IF NOT EXISTS edo_documents (
    id              serial PRIMARY KEY,
    message_id      integer NOT NULL REFERENCES edo_messages(id) ON DELETE CASCADE,
    kind            varchar(8) NOT NULL,
    annex_id        integer REFERENCES sales_annexes(id) ON DELETE CASCADE,
    upd_id          integer REFERENCES master_deal_upds(id) ON DELETE CASCADE,
    content_hash    varchar(64),
    state           varchar(24) NOT NULL DEFAULT 'в сообщении',
    sent_at         timestamp,
    signed_at       timestamp,
    reject_reason   text,
    reject_at       timestamp,
    reject_signer   varchar(200),
    annul_state     varchar(24),
    source          varchar(16) NOT NULL DEFAULT 'поллер',
    created_at      timestamp NOT NULL DEFAULT now(),
    CONSTRAINT edo_documents_kind_chk CHECK (kind IN ('ДС', 'УПД', 'счёт')),
    CONSTRAINT edo_documents_owner_chk CHECK (
        (kind = 'ДС'  AND annex_id IS NOT NULL AND upd_id IS NULL) OR
        (kind IN ('УПД', 'счёт') AND upd_id IS NOT NULL AND annex_id IS NULL)
    ),
    CONSTRAINT edo_documents_state_chk CHECK (state IN ('в сообщении', 'доставлен', 'подписан', 'отклонён',
                                                        'аннулирован', 'аннулирование ждёт')),
    CONSTRAINT edo_documents_source_chk CHECK (source IN ('поллер', 'вручную', 'история'))
);
CREATE INDEX IF NOT EXISTS ix_edo_documents_message ON edo_documents(message_id);
CREATE INDEX IF NOT EXISTS ix_edo_documents_annex ON edo_documents(annex_id) WHERE annex_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_edo_documents_upd ON edo_documents(upd_id) WHERE upd_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ux_edo_documents_message_annex ON edo_documents(message_id, annex_id)
    WHERE annex_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ux_edo_documents_message_upd_kind ON edo_documents(message_id, upd_id, kind)
    WHERE upd_id IS NOT NULL;

-- Сырые события Диадока: журнал для разбора и аудита; id события уникален, повтор не пишется.
CREATE TABLE IF NOT EXISTS edo_events (
    id              serial PRIMARY KEY,
    event_id        varchar(80) NOT NULL UNIQUE,
    type            varchar(40) NOT NULL,
    message_id      varchar(80),
    document_id     integer REFERENCES edo_documents(id) ON DELETE SET NULL,
    payload         jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at      timestamp NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_edo_events_document ON edo_events(document_id);
CREATE INDEX IF NOT EXISTS ix_edo_events_created ON edo_events(created_at);

-- Курсор синхронизации по ящику: один прогон по кнопке, крон позже.
CREATE TABLE IF NOT EXISTS edo_sync_state (
    id              serial PRIMARY KEY,
    box_id          varchar(80) NOT NULL UNIQUE,
    after_index_key varchar(200),
    last_run_at     timestamp,
    last_error      text,
    pages           integer NOT NULL DEFAULT 0,
    updated_at      timestamp NOT NULL DEFAULT now()
);

-- Заявки на подпись: отправить конверт, аннулировать документ, отправить доп. документы.
CREATE TABLE IF NOT EXISTS edo_requests (
    id              serial PRIMARY KEY,
    kind            varchar(16) NOT NULL,
    master_deal_id  integer NOT NULL REFERENCES master_deals(id) ON DELETE CASCADE,
    message_id      integer REFERENCES edo_messages(id) ON DELETE CASCADE,
    document_id     integer REFERENCES edo_documents(id) ON DELETE CASCADE,
    reason          text,
    state           varchar(40) NOT NULL DEFAULT 'ждёт подписи',
    created_by      integer REFERENCES users(id),
    created_at      timestamp NOT NULL DEFAULT now(),
    closed_at       timestamp,
    closed_by       integer REFERENCES users(id),
    CONSTRAINT edo_requests_kind_chk CHECK (kind IN ('отправить', 'аннулировать', 'доп')),
    CONSTRAINT edo_requests_state_chk CHECK (state IN ('ждёт подписи', 'подписано, ждём подтверждения',
                                                       'закрыта', 'отклонена', 'не удалась'))
);
CREATE INDEX IF NOT EXISTS ix_edo_requests_deal ON edo_requests(master_deal_id);
CREATE INDEX IF NOT EXISTS ix_edo_requests_state ON edo_requests(state);
CREATE UNIQUE INDEX IF NOT EXISTS ux_edo_requests_active_doc ON edo_requests(document_id)
    WHERE document_id IS NOT NULL AND state IN ('ждёт подписи', 'подписано, ждём подтверждения');
CREATE UNIQUE INDEX IF NOT EXISTS ux_edo_requests_active_message ON edo_requests(message_id)
    WHERE message_id IS NOT NULL AND kind <> 'аннулировать'
      AND state IN ('ждёт подписи', 'подписано, ждём подтверждения');

-- Доп. документы пакета: клиентские отчёты (в конверт) и прочее (конвертом `доп`).
CREATE TABLE IF NOT EXISTS edo_attachments (
    id              serial PRIMARY KEY,
    master_deal_id  integer NOT NULL REFERENCES master_deals(id) ON DELETE CASCADE,
    kind            varchar(32) NOT NULL DEFAULT 'отчёт по РК',
    filename        varchar(300) NOT NULL,
    path            varchar(500) NOT NULL,
    size            integer,
    content_type    varchar(120),
    message_id      integer REFERENCES edo_messages(id) ON DELETE SET NULL,
    state           varchar(16) NOT NULL DEFAULT 'ждёт',
    created_by      integer REFERENCES users(id),
    created_at      timestamp NOT NULL DEFAULT now(),
    CONSTRAINT edo_attachments_state_chk CHECK (state IN ('ждёт', 'в пакете', 'отправлен'))
);
CREATE INDEX IF NOT EXISTS ix_edo_attachments_deal ON edo_attachments(master_deal_id);
CREATE INDEX IF NOT EXISTS ix_edo_attachments_message ON edo_attachments(message_id);

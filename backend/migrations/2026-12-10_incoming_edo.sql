-- Входящие ЭДО: пакет (сообщение/набор) → документы → позиции.
-- Накатывается до старта кода; старые diadoc_documents остаются, поля расширяются.
CREATE TABLE IF NOT EXISTS incoming_packages (
    id              serial PRIMARY KEY,
    message_id      varchar(80) UNIQUE,
    letter_id       varchar(80),
    box_id          varchar(200),
    source          varchar(16) NOT NULL DEFAULT 'diadoc',
    supplier_inn    varchar(12),
    supplier_kpp    varchar(9),
    supplier_name   varchar(500),
    supplier_id     integer REFERENCES counterparties(id) ON DELETE SET NULL,
    service_month   varchar(7),
    service_month_source varchar(24),
    group_evidence  jsonb NOT NULL DEFAULT '{}'::jsonb,
    status          varchar(24) NOT NULL DEFAULT 'получен',
    total           numeric(14,2),
    vat             numeric(14,2),
    currency        varchar(3) NOT NULL DEFAULT 'RUB',
    received_at     timestamp NOT NULL DEFAULT now(),
    approved_at     timestamp,
    approved_by     integer REFERENCES users(id) ON DELETE SET NULL,
    comment         text,
    created_at      timestamp NOT NULL DEFAULT now(),
    updated_at      timestamp NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_incoming_packages_status ON incoming_packages(status, received_at DESC);
CREATE INDEX IF NOT EXISTS ix_incoming_packages_supplier ON incoming_packages(supplier_inn);
CREATE INDEX IF NOT EXISTS ix_incoming_packages_month ON incoming_packages(service_month);

CREATE TABLE IF NOT EXISTS incoming_sync_state (
    box_id          varchar(200) PRIMARY KEY,
    after_index_key text,
    last_run_at     timestamp,
    last_error      text,
    pages           integer NOT NULL DEFAULT 0
);

ALTER TABLE diadoc_documents
    ADD COLUMN IF NOT EXISTS package_id integer REFERENCES incoming_packages(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS entity_id varchar(80),
    ADD COLUMN IF NOT EXISTS source varchar(16) NOT NULL DEFAULT 'legacy',
    ADD COLUMN IF NOT EXISTS document_kind varchar(16),
    ADD COLUMN IF NOT EXISTS parse_status varchar(16) NOT NULL DEFAULT 'ожидает',
    ADD COLUMN IF NOT EXISTS parse_confidence numeric(4,3),
    ADD COLUMN IF NOT EXISTS review_status varchar(16) NOT NULL DEFAULT 'ожидает',
    ADD COLUMN IF NOT EXISTS file_path text,
    ADD COLUMN IF NOT EXISTS raw_text text,
    ADD COLUMN IF NOT EXISTS metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS approved_at timestamp,
    ADD COLUMN IF NOT EXISTS approved_by integer REFERENCES users(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS ix_diadoc_documents_package ON diadoc_documents(package_id);
CREATE INDEX IF NOT EXISTS ix_diadoc_documents_review ON diadoc_documents(review_status);
CREATE UNIQUE INDEX IF NOT EXISTS ux_diadoc_documents_entity
    ON diadoc_documents(entity_id) WHERE entity_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS incoming_document_items (
    id          serial PRIMARY KEY,
    document_id integer NOT NULL REFERENCES diadoc_documents(id) ON DELETE CASCADE,
    no          integer,
    description text NOT NULL,
    qty         numeric(14,3),
    unit        varchar(32),
    price       numeric(14,2),
    sum         numeric(14,2),
    vat         numeric(14,2),
    total       numeric(14,2),
    vat_rate    varchar(12),
    confidence  numeric(4,3),
    raw         jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at  timestamp NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_incoming_document_items_doc ON incoming_document_items(document_id);

ALTER TABLE operation_documents
    ADD COLUMN IF NOT EXISTS role varchar(16);

-- Старые входящие документы не теряем: источник и тип заполняем, статус — по наличию связи.
UPDATE diadoc_documents
   SET source = COALESCE(NULLIF(source, ''), 'legacy'),
       document_kind = COALESCE(document_kind, doc_type),
       review_status = CASE WHEN EXISTS (
           SELECT 1 FROM operation_documents od WHERE od.document_id = diadoc_documents.id
       ) THEN 'связан' ELSE 'ожидает' END
 WHERE direction = 'incoming';

INSERT INTO schema_migrations (filename)
VALUES ('2026-12-10_incoming_edo.sql')
ON CONFLICT DO NOTHING;

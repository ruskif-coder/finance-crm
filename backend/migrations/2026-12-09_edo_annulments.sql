-- Аннулирования по выбранным документам: один пакет может отозвать ДС, один УПД или всё.
CREATE TABLE IF NOT EXISTS edo_annulments (
    id              SERIAL PRIMARY KEY,
    master_deal_id  INTEGER NOT NULL REFERENCES master_deals(id) ON DELETE CASCADE,
    message_id      INTEGER REFERENCES edo_messages(id) ON DELETE SET NULL,
    document_ids    JSONB NOT NULL DEFAULT '[]'::jsonb,
    mode            VARCHAR(16) NOT NULL DEFAULT 'only',     -- only | return_1c
    state           VARCHAR(24) NOT NULL DEFAULT 'ждёт подписи',
    reason          TEXT,
    agreement       BOOLEAN NOT NULL DEFAULT FALSE,          -- R3: контрагент уже подписал
    created_by      INTEGER REFERENCES users(id),
    created_at      TIMESTAMP NOT NULL DEFAULT now(),
    confirmed_at    TIMESTAMP,
    error           TEXT
);
CREATE INDEX IF NOT EXISTS ix_edo_annulments_deal ON edo_annulments (master_deal_id, id DESC);
CREATE INDEX IF NOT EXISTS ix_edo_annulments_state ON edo_annulments (state);

ALTER TABLE edo_documents ADD COLUMN IF NOT EXISTS annul_initiator VARCHAR(16);
ALTER TABLE edo_documents ADD COLUMN IF NOT EXISTS annulled_at TIMESTAMP;

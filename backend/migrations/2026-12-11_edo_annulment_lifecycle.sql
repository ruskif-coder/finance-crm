-- Единый жизненный цикл аннулирования: заявка ↔ документы ↔ пакет.
-- Заявка `edo_requests` теперь знает своё аннулирование и конкретный документ;
-- у аннулирования появляются служебные отметки для истории.
ALTER TABLE edo_requests
    ADD COLUMN IF NOT EXISTS annulment_id INTEGER REFERENCES edo_annulments(id) ON DELETE SET NULL;

ALTER TABLE edo_annulments
    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP NOT NULL DEFAULT now(),
    ADD COLUMN IF NOT EXISTS confirmed_by INTEGER REFERENCES users(id),
    ADD COLUMN IF NOT EXISTS closed_at TIMESTAMP;

ALTER TABLE edo_documents
    ADD COLUMN IF NOT EXISTS web_link TEXT;

CREATE INDEX IF NOT EXISTS ix_edo_requests_annulment
    ON edo_requests (annulment_id);
CREATE INDEX IF NOT EXISTS ix_edo_requests_active
    ON edo_requests (master_deal_id, state);
CREATE INDEX IF NOT EXISTS ix_edo_annulments_active
    ON edo_annulments (master_deal_id, state);

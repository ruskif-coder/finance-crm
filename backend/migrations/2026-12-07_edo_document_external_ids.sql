-- Внешние идентификаторы документа Диадока (07.12.2026): без них синхронизация статусов не может сопоставить
-- ответ API с нашими строками. `custom_id` — наш CustomDocumentId из PostMessage, `entity_id` — EntityId Диадока.
ALTER TABLE edo_documents ADD COLUMN IF NOT EXISTS custom_id varchar(200);
ALTER TABLE edo_documents ADD COLUMN IF NOT EXISTS entity_id varchar(80);
CREATE UNIQUE INDEX IF NOT EXISTS ux_edo_documents_custom ON edo_documents(message_id, custom_id)
    WHERE custom_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ux_edo_documents_entity ON edo_documents(entity_id)
    WHERE entity_id IS NOT NULL;

-- Разметка документа ЭДО (05.12.2026): тип, номер, дата, сумма, договор — то, что Диадок показывает
-- в карточке неформализованного документа. Для XML УПД/счёта поля-подсказки (type_named_id/function/version).
ALTER TABLE edo_documents ADD COLUMN IF NOT EXISTS markup JSONB NOT NULL DEFAULT '{}'::jsonb;

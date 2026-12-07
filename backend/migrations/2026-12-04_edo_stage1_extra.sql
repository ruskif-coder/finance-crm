-- Конверт ЭДО: доп. документ (отчёт сделки) — тоже документ конверта (04.12.2026, шаг 3).
-- У отчёта нет annex_id/upd_id: он приходит из карточки сделки; вид `доп` разрешаем отдельной ветвью.
DO $$
BEGIN
    ALTER TABLE edo_documents DROP CONSTRAINT IF EXISTS edo_documents_kind_chk;
    ALTER TABLE edo_documents ADD CONSTRAINT edo_documents_kind_chk
        CHECK (kind IN ('ДС', 'УПД', 'счёт', 'доп'));
    ALTER TABLE edo_documents DROP CONSTRAINT IF EXISTS edo_documents_owner_chk;
    ALTER TABLE edo_documents ADD CONSTRAINT edo_documents_owner_chk CHECK (
        (kind = 'ДС'  AND annex_id IS NOT NULL AND upd_id IS NULL) OR
        (kind IN ('УПД', 'счёт') AND upd_id IS NOT NULL AND annex_id IS NULL) OR
        (kind = 'доп' AND annex_id IS NULL AND upd_id IS NULL)
    );
END $$;

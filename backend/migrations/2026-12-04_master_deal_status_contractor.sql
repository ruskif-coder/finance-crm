-- Статус «ждём контрагента» (04.12.2026, план ЭДО, этап 1): документы ушли клиенту в Диадок, ждём подпись.
-- Ограничение статусов одно на таблицу; старую редакцию снимаем и ставим полную. Повтор безопасен.
DO $$
BEGIN
    ALTER TABLE master_deals DROP CONSTRAINT IF EXISTS master_deals_status_check;
    ALTER TABLE master_deals ADD CONSTRAINT master_deals_status_check
        CHECK (status IN ('черновик', 'согласование', 'ждём закрытия', 'ждём 1С', 'выставление',
                          'ждём контрагента', 'ждём сканы', 'ждём оплату', 'архив'));
END $$;

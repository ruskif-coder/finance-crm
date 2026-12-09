-- «Ждём перевыпуска» (09.12.2026): часть ДС/УПД аннулирована, пакет нельзя двигать дальше.
DO $$
BEGIN
    ALTER TABLE master_deals DROP CONSTRAINT IF EXISTS master_deals_status_check;
    ALTER TABLE master_deals ADD CONSTRAINT master_deals_status_check
        CHECK (status IN ('черновик', 'согласование', 'ждём закрытия', 'ждём 1С', 'выставление',
                          'ждём контрагента', 'ждём перевыпуска', 'ждём сканы', 'ждём оплату', 'архив'));
END $$;

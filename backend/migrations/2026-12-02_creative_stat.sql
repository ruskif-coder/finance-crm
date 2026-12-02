-- Суточный отчёт ПЛОЩАДКИ по креативам (02.12.2026).
--
-- Зачем своя таблица. Отчёт по РК показывает креативы из сырья DSP (`dsp_stat_raw`), а у площадки,
-- которая крутится вне нашей DSP (Купер), сырья нет вовсе: в `ad_campaign_stat` разрез только
-- «площадка × день», разбивки по креативам там нет по устройству. Купер присылает файл именно
-- по креативам (`G3FTLM-KPR-cr4` и т.д.), и без этой таблицы его показы видны в шапке и в строке
-- площадки, но не в блоках «Креатив №N» — сумма блоков переставала сходиться с фактом.
--
-- Почему не `adfox_creative_stat`. Там разбивка ОДНОГО источника (Adfox) и колонки источника нет:
-- строки Купера стали бы неотличимы от Adfox и уехали бы в «Отчёт клиенту» как боевой факт Adfox.
-- Здесь источник — колонка, как в `ad_campaign_stat`.
--
-- Правило чтения (в коде, не в схеме): строка площадки за креатив × день ЗАМЕНЯЕТ показы DSP-сырья
-- за ту же пару, а не складывается с ними — иначе один показ посчитался бы дважды (27.11.2026,
-- cr9: 1 784 в DSP против 337 у Купера).

CREATE TABLE IF NOT EXISTS ad_creative_stat (
    id          serial PRIMARY KEY,
    creative_id integer NOT NULL REFERENCES ad_campaign_creative(id) ON DELETE CASCADE,
    date        date    NOT NULL,
    -- Значения — `app/ad/stat_sources.KNOWN`; сейчас пишется только ручной отчёт площадки (`manual`).
    source      varchar(16) NOT NULL DEFAULT 'manual',
    shows       integer NOT NULL DEFAULT 0,
    clicks      integer NOT NULL DEFAULT 0,
    uniques     integer,
    imported_at timestamp NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_ad_creative_stat
    ON ad_creative_stat (creative_id, date, source);

CREATE INDEX IF NOT EXISTS ix_ad_creative_stat_date
    ON ad_creative_stat (date);

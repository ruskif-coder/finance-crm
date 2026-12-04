-- Возврат витрины приоритезации к явному закрытию (владелец 04.12.2026, к правке 2026-12-04_prio_status_by_dates.sql).
--
-- Почему откат. Владелец: «блок сверки должен быть недоступен, пока кампании по этим услугам не отжали „Завершить“,
-- как с приоритезацией у Полисорба». Дата в прошлом — не закрытие: она открывала сверку до кнопки. «Завершить»
-- (кнопка аккаунта, `final_recon/launch.py`) двигает СДЕЛКУ на «Итоговую сверку», а статус площадки приоритезации
-- остаётся «идёт»; поэтому закрытие считается не в витрине, а в сборке сверки (`publisher_recon.board._MONTH_SQL`
-- и `assemble`: размещение окончено, если сделка уже прошла «Итоговую сверку»). Здесь возвращается дословный вид
-- 2026-11-16: порядок ветвей прежний, дата снова НЕ закрывает строку.
--
-- Колонки, их порядок и типы — прежние. Повторно накатываемая.

CREATE OR REPLACE VIEW publisher_prio_placement_v AS
WITH fact AS (
    SELECT s.campaign_id, s.placement_id, sum(s.shows) AS shows
      FROM ad_campaign_stat s
     -- источники нашего счётчика — тем же списком, что publisher_placement_v (прибор test_stat_sources): у строки площадки
     -- в РК приоритезации по факту только 'prio' (сбор сервиса и итог файлом), но новый источник не должен молча выпасть
     WHERE s.source IN ('adfox', 'demo', 'dsp', 'manual', 'ms', 'prio') AND s.placement_id IS NOT NULL
     GROUP BY s.campaign_id, s.placement_id
)
SELECT pp.id AS placement_id,
       pp.publisher_id,
       pb.domain AS site,
       COALESCE(adv.short_name, adv.name, '—')::text || COALESCE(' · ' || NULLIF(br.name::text, ''), '') AS brand,
       d.product AS service,
       'web'::varchar(8) AS surface,      -- крутится на веб-версии аптеки (prio_site_id = ID веба площадки)
       COALESCE(r.date_start, d.period_from) AS date_from,
       COALESCE(r.date_end, d.period_to) AS date_to,
       COALESCE(pp.goal_imp, 0)::bigint AS plan,
       COALESCE(f.shows, 0)::bigint AS fact,
       COALESCE(pb.cpm_contract, 0)::numeric AS cpm,
       COALESCE(pp.erid, '')::varchar AS erid,
       CASE
           WHEN pp.status = 'отказ' THEN 'отказ'
           WHEN pp.status = 'идёт' THEN 'в размещении'
           WHEN pp.status = 'остановлено' AND pp.goal_reached_at IS NULL
                AND COALESCE(r.date_end, d.period_to) >= CURRENT_DATE THEN 'пауза'
           WHEN pp.status = 'остановлено' THEN 'завершён'
           WHEN COALESCE(r.date_end, d.period_to) < CURRENT_DATE THEN 'завершён'
           WHEN pp.status = 'согласовано' THEN 'ждёт старта'
           ELSE 'ждёт согласования'
       END AS status,
       EXISTS (SELECT 1 FROM publisher_request q
                WHERE q.kind = 'сверка' AND q.verdict IS NOT NULL AND q.publisher_id = pp.publisher_id
                  AND (q.deal_id IS NULL OR q.deal_id = r.deal_id)
                  AND q.period = to_char(COALESCE(r.date_start, d.period_from), 'YYYY-MM')) AS reconciled,
       NULL::timestamp AS archived_at,
       r.deal_id
  FROM prio_placements pp
  JOIN prio_requests r ON r.id = pp.request_id
  JOIN sales_deals d ON d.id = r.deal_id
  JOIN sales_publishers pb ON pb.id = pp.publisher_id
  LEFT JOIN sales_advertisers adv ON adv.id = d.advertiser_id
  LEFT JOIN sales_brands br ON br.id = d.brand_id
  LEFT JOIN LATERAL (SELECT c.id FROM ad_campaign c WHERE c.deal_id = d.id ORDER BY c.id DESC LIMIT 1) c ON true
  LEFT JOIN ad_campaign_placement pl ON pl.campaign_id = c.id AND pl.publisher_id = pp.publisher_id
  LEFT JOIN fact f ON f.campaign_id = c.id AND f.placement_id = pl.id
 -- черновик площадке не уходил — это ещё не размещение
 WHERE pp.status <> 'черновик';

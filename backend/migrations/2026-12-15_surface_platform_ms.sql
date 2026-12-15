-- 2026-12-15: id паблишера в МС и «Block SIMB» — свои у Android и iOS (владелец 15.12.2026).
--
-- До сих пор у поверхности app был один ms_publisher_id/default_ms_block_id на обе платформы,
-- хотя в DSP у приложения два паблишера. Переносим реквизиты на строки платформ
-- `sales_publisher_surface_platforms`; на поверхности остаются web и старые колонки (не удаляем).
-- Старые одиночные app-значения переносим в Android (у всех таких поверхностей есть
-- android-строка), затем очищаем их на поверхности app: повторный накат ничего не перезапишет.
--
-- Идемпотентно.

ALTER TABLE sales_publisher_surface_platforms ADD COLUMN IF NOT EXISTS ms_publisher_id VARCHAR;
ALTER TABLE sales_publisher_surface_platforms ADD COLUMN IF NOT EXISTS default_ms_block_id VARCHAR;

-- У app-поверхности со старыми реквизитами может не быть android-строки — заводим.
INSERT INTO sales_publisher_surface_platforms (surface_id, kind, integration_status, is_active)
SELECT s.id, 'android', 'НЕТ', false
  FROM sales_publisher_surfaces s
 WHERE s.kind = 'app'
   AND (coalesce(s.ms_publisher_id, '') <> '' OR coalesce(s.default_ms_block_id, '') <> '')
   AND NOT EXISTS (SELECT 1 FROM sales_publisher_surface_platforms sp
                    WHERE sp.surface_id = s.id AND sp.kind = 'android');

-- Перенос: старые значения поверхности app → Android; iOS остаётся пустой до заполнения.
UPDATE sales_publisher_surface_platforms sp
   SET ms_publisher_id = COALESCE(sp.ms_publisher_id, s.ms_publisher_id),
       default_ms_block_id = COALESCE(sp.default_ms_block_id, s.default_ms_block_id)
  FROM sales_publisher_surfaces s
 WHERE sp.surface_id = s.id AND s.kind = 'app' AND sp.kind = 'android';

-- Источник истины для app — платформы; на поверхности app старые поля больше не держим.
UPDATE sales_publisher_surfaces
   SET ms_publisher_id = NULL, default_ms_block_id = NULL
 WHERE kind = 'app'
   AND (ms_publisher_id IS NOT NULL OR default_ms_block_id IS NOT NULL);

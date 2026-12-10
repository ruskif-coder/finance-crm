-- Входящие ЭДО: бухгалтер готовит, владелец утверждает.
-- admin/manager/accountant видят и правят; approve — только admin (владелец).
INSERT INTO role_permissions (role_id, section, can_view, can_create, can_edit, can_delete, can_approve)
SELECT r.id, 'edo_incoming', 1, 0, 1, 0, CASE WHEN r.key = 'admin' THEN 1 ELSE 0 END
  FROM roles r
 WHERE r.key IN ('admin', 'manager', 'accountant')
ON CONFLICT (role_id, section) DO NOTHING;

INSERT INTO schema_migrations (filename)
VALUES ('2026-12-10_incoming_permissions.sql')
ON CONFLICT DO NOTHING;

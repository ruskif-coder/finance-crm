-- Права ЭДО, этап 1 (владелец 04.12.2026): выгрузка/отправка/ручные отметки — только финансы; заявки на подпись —
-- отдельное право. Ключи `master_deals_sign` и `edo_requests` неизменяемы. Admin в role_permissions не представлен
-- (видит всё всегда). Бэкфилл: Фин Менеджер и Бухгалтер; аккаунты отправлять не должны.
--
-- Один раз, пока у права нет ни одной строки: повтор не вернёт доступ тем, у кого его отобрали.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM role_permissions WHERE section = 'master_deals_sign') THEN
        INSERT INTO role_permissions (role_id, section, can_view, can_create, can_edit, can_delete,
                                      can_view_operations, can_approve, deals_scope)
        SELECT r.id, 'master_deals_sign', 1, 0, 1, 0, 0, 0, 'all'
          FROM roles r
         WHERE r.key IN ('manager', 'accountant');
    END IF;

    IF NOT EXISTS (SELECT 1 FROM role_permissions WHERE section = 'edo_requests') THEN
        INSERT INTO role_permissions (role_id, section, can_view, can_create, can_edit, can_delete,
                                      can_view_operations, can_approve, deals_scope)
        SELECT r.id, 'edo_requests', 1, 0, 1, 0, 0, 0, 'all'
          FROM roles r
         WHERE r.key IN ('manager', 'accountant');
    END IF;
END $$;

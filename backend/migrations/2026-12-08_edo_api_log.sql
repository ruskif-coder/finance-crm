-- Сырой журнал обмена с Диадоком (09.12.2026): без него вкладка «Лог Диадока» показывала
-- бизнес-события, но не сами HTTP-запросы и их 4xx/5xx. Пишется из `edo/client._call`.
CREATE TABLE IF NOT EXISTS edo_api_log (
    id serial PRIMARY KEY,
    at timestamp NOT NULL DEFAULT now(),
    method varchar(8) NOT NULL,
    path varchar(200) NOT NULL,
    status integer,
    ok boolean NOT NULL DEFAULT true,
    duration_ms integer,
    message_id varchar(80),
    deal_code varchar(40),
    request text,
    response text,
    error text
);
CREATE INDEX IF NOT EXISTS ix_edo_api_log_at ON edo_api_log (at DESC);
CREATE INDEX IF NOT EXISTS ix_edo_api_log_ok ON edo_api_log (ok, at DESC);

-- Банки и банковские счета: один банк — несколько счетов (владелец 09.12.2026).
-- Повторный накат безопасен. bank_balances остаётся архивом и кодом больше не читается.

CREATE TABLE IF NOT EXISTS banks (
    id          SERIAL PRIMARY KEY,
    name        VARCHAR(120) NOT NULL UNIQUE,
    kind        VARCHAR(8) NOT NULL DEFAULT 'bank' CHECK (kind IN ('bank', 'cash')),
    color       VARCHAR(7) NOT NULL DEFAULT '#8B93A6' CHECK (color ~ '^#[0-9A-Fa-f]{6}$'),
    sort_order  INTEGER NOT NULL DEFAULT 100,
    is_active   BOOLEAN NOT NULL DEFAULT TRUE,
    created_at  TIMESTAMP NOT NULL DEFAULT now(),
    updated_at  TIMESTAMP
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_banks_name_lower ON banks (lower(name));

CREATE TABLE IF NOT EXISTS bank_accounts (
    id              SERIAL PRIMARY KEY,
    bank_id         INTEGER NOT NULL REFERENCES banks(id) ON DELETE RESTRICT,
    name            VARCHAR(120) NOT NULL,
    kind            VARCHAR(8) NOT NULL DEFAULT 'calc' CHECK (kind IN ('calc', 'cash')),
    currency        VARCHAR(3) NOT NULL DEFAULT 'RUB' CHECK (currency IN ('RUB', 'USD', 'EUR', 'CNY')),
    own_company_id  INTEGER REFERENCES counterparties(id) ON DELETE SET NULL,
    opening_balance DOUBLE PRECISION NOT NULL DEFAULT 0,
    rs              VARCHAR(20),
    bik             VARCHAR(9),
    bank_full_name  VARCHAR(255),
    bank_city       VARCHAR(255),
    ks              VARCHAR(20),
    comment         TEXT,
    is_primary      BOOLEAN NOT NULL DEFAULT FALSE,
    export_payments BOOLEAN NOT NULL DEFAULT TRUE,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    sort_order      INTEGER NOT NULL DEFAULT 100,
    created_at      TIMESTAMP NOT NULL DEFAULT now(),
    updated_at      TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_bank_accounts_bank ON bank_accounts (bank_id, sort_order, id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_bank_accounts_rs ON bank_accounts (rs) WHERE rs IS NOT NULL AND rs <> '';
CREATE UNIQUE INDEX IF NOT EXISTS uq_bank_accounts_primary ON bank_accounts (bank_id) WHERE is_primary;

-- Четыре исторических банка; если в bank_balances есть другой банк, он тоже попадёт в справочник.
INSERT INTO banks (name, kind, color, sort_order) VALUES
    ('АльфаБанк', 'bank', '#E8453F', 10),
    ('ОПТ Банк', 'bank', '#2FB8A8', 20),
    ('Совкомбанк', 'bank', '#8B93A6', 30),
    ('Наличные', 'cash', '#8B7BE8', 40)
ON CONFLICT (name) DO NOTHING;

INSERT INTO banks (name, kind, color, sort_order)
SELECT DISTINCT bb.bank, CASE WHEN bb.bank = 'Наличные' THEN 'cash' ELSE 'bank' END, '#8B93A6', 100
  FROM bank_balances bb
 WHERE bb.bank IS NOT NULL AND bb.bank <> ''
ON CONFLICT (name) DO NOTHING;

-- Один «Основной» счёт на каждый банк: данные старой bank_balances переезжают в счёт.
INSERT INTO bank_accounts (bank_id, name, kind, currency, own_company_id, opening_balance,
                           rs, bik, bank_full_name, bank_city, ks, comment, is_primary, export_payments, is_active)
SELECT b.id,
       CASE WHEN b.kind = 'cash' THEN 'Наличные' ELSE 'Основной расчётный' END,
       CASE WHEN b.kind = 'cash' THEN 'cash' ELSE 'calc' END,
       'RUB', bb.own_company_id, coalesce(bb.opening_balance, 0),
       CASE WHEN b.kind = 'cash' THEN NULL ELSE NULLIF(bb.rs, '') END,
       CASE WHEN b.kind = 'cash' THEN NULL ELSE NULLIF(bb.bik, '') END,
       CASE WHEN b.kind = 'cash' THEN NULL ELSE NULLIF(bb.bank_full_name, '') END,
       CASE WHEN b.kind = 'cash' THEN NULL ELSE NULLIF(bb.bank_city, '') END,
       CASE WHEN b.kind = 'cash' THEN NULL ELSE NULLIF(bb.ks, '') END,
       NULL, TRUE, (b.kind <> 'cash'), TRUE
  FROM banks b
  LEFT JOIN bank_balances bb ON bb.bank = b.name
 WHERE NOT EXISTS (SELECT 1 FROM bank_accounts a WHERE a.bank_id = b.id);

ALTER TABLE operations ADD COLUMN IF NOT EXISTS bank_account_id INTEGER REFERENCES bank_accounts(id) ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS ix_operations_bank_account ON operations (bank_account_id);

UPDATE operations o
   SET bank_account_id = a.id
  FROM bank_accounts a
  JOIN banks b ON b.id = a.bank_id
 WHERE o.bank_account_id IS NULL
   AND a.is_primary
   AND o.bank = b.name;

ALTER TABLE credit_lines ADD COLUMN IF NOT EXISTS bank_id INTEGER REFERENCES banks(id) ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS ix_credit_lines_bank ON credit_lines (bank_id);

UPDATE credit_lines cl
   SET bank_id = b.id
  FROM banks b
 WHERE cl.bank_id IS NULL
   AND cl.bank = b.name;

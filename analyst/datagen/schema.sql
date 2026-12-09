-- Pagare: a fictional Brazilian payments company (the same one as incident-investigator).
-- Traps on purpose, because they separate SQL that RUNS from SQL that is RIGHT:
--   * money is in integer CENTS (amount_cents), never in reais;
--   * timestamps are UTC (timestamptz) but the business reports in America/Sao_Paulo (UTC-3), so
--     "November" must be computed in local time: late-night sales cross the month boundary in UTC;
--   * test merchants (is_test) and soft-deleted merchants (deleted_at) live in the same table;
--   * PIX payments have no card (card_id is NULL) and cannot have chargebacks;
--   * similar names: gross_cents / fee_cents / net_cents, created_at / captured_at, mdr_cents / acquirer_fee_cents.

DROP TABLE IF EXISTS fraud_alerts, chargebacks, refunds, transaction_fees, payouts, transactions, cards, customers,
    merchants, acquirers CASCADE;

CREATE TABLE acquirers (
    id          smallint PRIMARY KEY,
    name        text NOT NULL UNIQUE,
    country     char(2) NOT NULL
);

CREATE TABLE merchants (
    id           integer PRIMARY KEY,
    name         text NOT NULL,
    legal_name   text NOT NULL,
    category     text NOT NULL,
    city         text NOT NULL,
    state        char(2) NOT NULL,
    plan         text NOT NULL,                  -- basic | pro | enterprise (sets the MDR rate)
    acquirer_id  smallint NOT NULL REFERENCES acquirers(id),   -- primary acquirer
    is_test      boolean NOT NULL DEFAULT false, -- internal QA stores: exclude from every business metric
    created_at   timestamptz NOT NULL,
    deleted_at   timestamptz                     -- churned (soft delete); history stays
);

CREATE TABLE customers (
    id          integer PRIMARY KEY,
    full_name   text NOT NULL,                   -- PII
    email       text NOT NULL,                   -- PII
    cpf         char(11) NOT NULL,               -- PII
    phone       text NOT NULL,                   -- PII
    birth_date  date NOT NULL,                   -- PII
    city        text NOT NULL,
    state       char(2) NOT NULL,
    created_at  timestamptz NOT NULL
);

CREATE TABLE cards (
    id              integer PRIMARY KEY,
    customer_id     integer NOT NULL REFERENCES customers(id),
    brand           text NOT NULL,               -- visa | mastercard | elo | amex
    card_type       text NOT NULL,               -- credit | debit
    last4           char(4) NOT NULL,
    issuer_country  char(2) NOT NULL,
    created_at      timestamptz NOT NULL
);

CREATE TABLE transactions (
    id              bigint PRIMARY KEY,
    merchant_id     integer NOT NULL REFERENCES merchants(id),
    card_id         integer REFERENCES cards(id),            -- NULL for pix
    acquirer_id     smallint NOT NULL REFERENCES acquirers(id),
    payment_method  text NOT NULL,               -- credit | debit | pix
    installments    smallint NOT NULL DEFAULT 1, -- credit only can be > 1
    amount_cents    bigint NOT NULL,
    status          text NOT NULL,               -- approved | declined | canceled
    decline_reason  text,                        -- only when declined
    created_at      timestamptz NOT NULL,        -- UTC
    captured_at     timestamptz                  -- only when approved
);

CREATE TABLE transaction_fees (
    transaction_id      bigint PRIMARY KEY REFERENCES transactions(id),
    mdr_cents           bigint NOT NULL,         -- what Pagare charges the merchant (revenue)
    acquirer_fee_cents  bigint NOT NULL          -- what the acquirer charges Pagare (cost)
);

CREATE TABLE refunds (
    id              integer PRIMARY KEY,
    transaction_id  bigint NOT NULL REFERENCES transactions(id),
    amount_cents    bigint NOT NULL,             -- can be partial
    reason          text NOT NULL,
    created_at      timestamptz NOT NULL
);

CREATE TABLE chargebacks (
    id              integer PRIMARY KEY,
    transaction_id  bigint NOT NULL REFERENCES transactions(id),
    amount_cents    bigint NOT NULL,
    reason_code     text NOT NULL,               -- fraud | not_received | not_as_described | duplicate | other
    status          text NOT NULL,               -- open | won | lost
    opened_at       timestamptz NOT NULL,
    resolved_at     timestamptz
);

CREATE TABLE payouts (
    id             integer PRIMARY KEY,
    merchant_id    integer NOT NULL REFERENCES merchants(id),
    gross_cents    bigint NOT NULL,
    fee_cents      bigint NOT NULL,
    net_cents      bigint NOT NULL,              -- gross_cents - fee_cents: what the merchant receives
    scheduled_for  date NOT NULL,
    status         text NOT NULL,                -- paid | scheduled | failed
    paid_at        timestamptz
);

CREATE TABLE fraud_alerts (
    id               integer PRIMARY KEY,
    transaction_id   bigint NOT NULL REFERENCES transactions(id),
    rule             text NOT NULL,              -- velocity | geo_mismatch | high_amount | new_device
    score            numeric(4, 3) NOT NULL,
    created_at       timestamptz NOT NULL,
    confirmed_fraud  boolean                     -- NULL while under review
);

CREATE INDEX ON transactions (created_at);
CREATE INDEX ON transactions (merchant_id);
CREATE INDEX ON transactions (acquirer_id);
CREATE INDEX ON chargebacks (transaction_id);
CREATE INDEX ON chargebacks (opened_at);
CREATE INDEX ON refunds (transaction_id);
CREATE INDEX ON fraud_alerts (transaction_id);
CREATE INDEX ON payouts (merchant_id);

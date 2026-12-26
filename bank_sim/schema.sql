-- The bank's own records. Money is a whole number of paise.

CREATE TABLE bank_payments (
    transaction_id text PRIMARY KEY,
    kind           text NOT NULL CHECK (kind IN ('TRANSFER', 'MERCHANT')),
    amount_paise   bigint NOT NULL CHECK (amount_paise > 0),
    status         text NOT NULL CHECK (status IN ('FAILED', 'PENDING', 'SUCCEEDED')),
    paid_at        timestamptz NOT NULL
);

CREATE TABLE bank_movements (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    key            text NOT NULL,
    kind           text NOT NULL CHECK (kind IN ('REVERSAL', 'CREDIT')),
    transaction_id text NOT NULL REFERENCES bank_payments,
    amount_paise   bigint NOT NULL CHECK (amount_paise > 0),
    status         text NOT NULL CHECK (status IN ('IN_PROGRESS', 'COMPLETED', 'REFUSED')),
    reason         text,
    bank_reference text UNIQUE,
    completed_at   timestamptz,
    received_at    timestamptz NOT NULL,  -- the bank's clock
    ready_at       timestamptz,           -- real time, for slow payments
    key_forgotten  boolean NOT NULL DEFAULT false
);
CREATE UNIQUE INDEX one_movement_per_key ON bank_movements (key) WHERE NOT key_forgotten;
CREATE UNIQUE INDEX one_reversal_per_payment ON bank_movements (transaction_id)
    WHERE kind = 'REVERSAL' AND status <> 'REFUSED';

-- Every request the bank received, and what went wrong with it.
CREATE TABLE bank_calls (
    id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    op      text NOT NULL CHECK (op IN ('PAY', 'STATUS')),
    key     text NOT NULL,
    attempt integer NOT NULL,
    fault   text,
    at      timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (op, key, attempt)
);

-- Controls for the simulation.
CREATE TABLE sim_settings (
    only_row           boolean PRIMARY KEY DEFAULT true CHECK (only_row),
    clock              timestamptz,            -- NULL: use the real time
    hang_seconds       double precision NOT NULL DEFAULT 5,
    slow_seconds       double precision NOT NULL DEFAULT 3,
    seed               bigint,                 -- NULL: no random failures
    rates              jsonb NOT NULL DEFAULT '{}',
    forget_after_hours double precision        -- NULL: never forget a key
);
INSERT INTO sim_settings DEFAULT VALUES;

CREATE TABLE sim_faults (
    id    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    op    text NOT NULL,
    fault text NOT NULL,
    key   text                                 -- NULL: the next request with any key
);

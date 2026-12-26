-- Money is a whole number of paise. Times include a time zone.

CREATE TABLE customers (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name         text NOT NULL,
    phone_masked text NOT NULL CHECK (phone_masked ~ '^X{6}[0-9]{4}$')
);

CREATE TABLE users (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    username    text NOT NULL UNIQUE,
    role        text NOT NULL CHECK (role IN ('CUSTOMER', 'OPERATIONS', 'APPROVER', 'AUDITOR')),
    customer_id bigint REFERENCES customers,
    CHECK (role <> 'CUSTOMER' OR customer_id IS NOT NULL)
);

CREATE TABLE payments (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    transaction_id text NOT NULL UNIQUE,
    customer_id    bigint NOT NULL REFERENCES customers,
    kind           text NOT NULL CHECK (kind IN ('TRANSFER', 'MERCHANT')),
    amount_paise   bigint NOT NULL CHECK (amount_paise > 0),
    paid_at        timestamptz NOT NULL,
    bank_status    text NOT NULL CHECK (bank_status IN ('FAILED', 'PENDING', 'SUCCEEDED'))
);

CREATE TABLE rules (
    rule_id        text NOT NULL,
    version        integer NOT NULL CHECK (version > 0),
    rule_values    jsonb NOT NULL,
    effective_from timestamptz NOT NULL,
    PRIMARY KEY (rule_id, version)
);

INSERT INTO rules VALUES
    ('DEADLINE',     1, '{"TRANSFER": 1, "MERCHANT": 5}', '2026-12-24 00:00+05:30'),
    ('COMPENSATION', 1, '{"paise_per_day": 10000}',       '2026-12-24 00:00+05:30'),
    ('APPROVAL',     1, '{"above_paise": 1000000}',       '2026-12-24 00:00+05:30'),
    ('STATUS',       1, '{}',                             '2026-12-24 00:00+05:30');

CREATE TABLE cases (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    reference    text NOT NULL UNIQUE,
    payment_id   bigint NOT NULL UNIQUE REFERENCES payments,
    state        text NOT NULL DEFAULT 'OPEN' CHECK (state IN (
        'OPEN', 'AWAITING_APPROVAL', 'READY', 'REVERSING', 'REVERSED',
        'COMPENSATING', 'MANUAL_REVIEW', 'CLOSED', 'REJECTED')),
    deadline     date,
    rule_version integer,
    leased_by    text,
    leased_until timestamptz,
    row_version  integer NOT NULL DEFAULT 1,
    opened_at    timestamptz NOT NULL,
    updated_at   timestamptz,
    CHECK ((deadline IS NULL) = (rule_version IS NULL)),
    CHECK (rule_version IS NOT NULL OR state IN ('OPEN', 'MANUAL_REVIEW', 'REJECTED')),
    CHECK ((leased_by IS NULL) = (leased_until IS NULL))
);

CREATE TABLE movements (
    id                bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    case_id           bigint NOT NULL REFERENCES cases,
    kind              text NOT NULL CHECK (kind IN ('REVERSAL', 'COMPENSATION')),
    key               text NOT NULL UNIQUE,
    amount_paise      bigint NOT NULL CHECK (amount_paise > 0),
    status            text NOT NULL DEFAULT 'SENT' CHECK (status IN ('SENT', 'CONFIRMED', 'REFUSED')),
    bank_reference    text,
    bank_completed_at timestamptz,
    first_sent_at     timestamptz NOT NULL,
    checks_made       integer NOT NULL DEFAULT 0 CHECK (checks_made >= 0),
    UNIQUE (case_id, kind),
    CONSTRAINT movements_key_check CHECK (key = 'rs:' || case_id || ':' || lower(kind)),
    CONSTRAINT movements_proof_check CHECK (
        (status = 'CONFIRMED') = (bank_reference IS NOT NULL AND bank_completed_at IS NOT NULL))
);

CREATE TABLE approvals (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    case_id     bigint NOT NULL UNIQUE REFERENCES cases,
    approver_id bigint NOT NULL REFERENCES users,
    decision    text NOT NULL CHECK (decision IN ('APPROVED', 'DECLINED')),
    reason      text NOT NULL CHECK (btrim(reason) <> ''),
    decided_at  timestamptz NOT NULL
);

CREATE TABLE ledger_transactions (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    case_id     bigint NOT NULL REFERENCES cases,
    event       text NOT NULL CHECK (event IN (
        'REFUND_DUE', 'REVERSAL_CONFIRMED', 'COMPENSATION_DUE',
        'COMPENSATION_CONFIRMED', 'REFUND_CANCELLED')),
    recorded_at timestamptz NOT NULL,
    written_in  xid8 NOT NULL DEFAULT pg_current_xact_id(),
    UNIQUE (case_id, event)
);

CREATE TABLE ledger_entries (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    transaction_id bigint NOT NULL REFERENCES ledger_transactions,
    account        text NOT NULL CHECK (account IN (
        'BANK_SETTLEMENT', 'REFUND_OWED', 'COMPENSATION_EXPENSE', 'COMPENSATION_OWED')),
    debit_paise    bigint NOT NULL CHECK (debit_paise >= 0),
    credit_paise   bigint NOT NULL CHECK (credit_paise >= 0),
    CHECK ((debit_paise = 0) <> (credit_paise = 0))
);
CREATE INDEX ON ledger_entries (transaction_id);

CREATE TABLE audit_events (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    case_id      bigint NOT NULL REFERENCES cases,
    actor        text NOT NULL CHECK (btrim(actor) <> ''),
    from_state   text,
    to_state     text NOT NULL,
    rule_id      text,
    rule_version integer,
    reason       text NOT NULL CHECK (btrim(reason) <> ''),
    happened_at  timestamptz NOT NULL,
    FOREIGN KEY (rule_id, rule_version) REFERENCES rules,
    CHECK ((rule_id IS NULL) = (rule_version IS NULL))
);
CREATE INDEX ON audit_events (case_id);

CREATE TABLE complaints (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    customer_id bigint NOT NULL REFERENCES customers,
    message     text NOT NULL,
    extracted   jsonb,
    result      text,
    received_at timestamptz NOT NULL
);

-- History can only be added to, even by the owner of the tables.
CREATE FUNCTION refuse_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% is add only', TG_TABLE_NAME;
END $$;

CREATE TRIGGER add_only BEFORE UPDATE OR DELETE OR TRUNCATE ON audit_events
    FOR EACH STATEMENT EXECUTE FUNCTION refuse_change();
CREATE TRIGGER add_only BEFORE UPDATE OR DELETE OR TRUNCATE ON ledger_transactions
    FOR EACH STATEMENT EXECUTE FUNCTION refuse_change();
CREATE TRIGGER add_only BEFORE UPDATE OR DELETE OR TRUNCATE ON ledger_entries
    FOR EACH STATEMENT EXECUTE FUNCTION refuse_change();
CREATE TRIGGER add_only BEFORE UPDATE OR DELETE OR TRUNCATE ON rules
    FOR EACH STATEMENT EXECUTE FUNCTION refuse_change();

-- Debits must equal credits. Checked at commit, when all entries are in.
CREATE FUNCTION check_ledger_balance() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    tx     bigint;
    debit  numeric;
    credit numeric;
BEGIN
    IF TG_TABLE_NAME = 'ledger_transactions' THEN tx := NEW.id; ELSE tx := NEW.transaction_id; END IF;
    SELECT coalesce(sum(debit_paise), 0), coalesce(sum(credit_paise), 0) INTO debit, credit
        FROM ledger_entries WHERE transaction_id = tx;
    IF debit <> credit OR debit = 0 THEN
        RAISE EXCEPTION 'Ledger transaction % does not balance: debit %, credit %', tx, debit, credit;
    END IF;
    RETURN NULL;
END $$;

CREATE CONSTRAINT TRIGGER balance AFTER INSERT ON ledger_transactions
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_ledger_balance();
CREATE CONSTRAINT TRIGGER balance AFTER INSERT ON ledger_entries
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_ledger_balance();

-- Entries belong to the moment their transaction was recorded.
CREATE FUNCTION check_ledger_is_new() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT FROM ledger_transactions
                   WHERE id = NEW.transaction_id AND written_in = pg_current_xact_id()) THEN
        RAISE EXCEPTION 'Ledger transaction % is already recorded', NEW.transaction_id;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER only_new BEFORE INSERT ON ledger_entries
    FOR EACH ROW EXECUTE FUNCTION check_ledger_is_new();

-- A reversal returns exactly what was paid.
CREATE FUNCTION check_movement() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF OLD.status = 'CONFIRMED' THEN
            RAISE EXCEPTION 'Movement % is already confirmed', OLD.id;
        END IF;
    ELSIF NEW.kind = 'REVERSAL' AND NEW.amount_paise <> (
        SELECT p.amount_paise FROM cases c JOIN payments p ON p.id = c.payment_id
        WHERE c.id = NEW.case_id) THEN
        RAISE EXCEPTION 'A reversal must equal the payment';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER check_movement BEFORE INSERT OR UPDATE ON movements
    FOR EACH ROW EXECUTE FUNCTION check_movement();

-- The application gets only what it needs. It can never delete.
GRANT USAGE ON SCHEMA public TO refundsafe_app;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO refundsafe_app;
GRANT INSERT ON payments, cases, movements, approvals, audit_events, complaints, ledger_entries
    TO refundsafe_app;
GRANT INSERT (case_id, event, recorded_at) ON ledger_transactions TO refundsafe_app;
GRANT UPDATE (bank_status) ON payments TO refundsafe_app;
GRANT UPDATE (state, deadline, rule_version, leased_by, leased_until, row_version, updated_at)
    ON cases TO refundsafe_app;
GRANT UPDATE (status, bank_reference, bank_completed_at, checks_made) ON movements TO refundsafe_app;
GRANT UPDATE (extracted, result) ON complaints TO refundsafe_app;

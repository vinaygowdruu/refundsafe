ALTER TABLE cases DROP CONSTRAINT cases_state_check;
ALTER TABLE cases ADD CONSTRAINT cases_state_check CHECK (state IN (
    'OPEN', 'AWAITING_APPROVAL', 'READY', 'REVERSING', 'REVERSED', 'COMPENSATING',
    'MANUAL_REVIEW', 'CLOSED', 'REJECTED', 'PAID_ANOTHER_WAY'));

ALTER TABLE ledger_transactions DROP CONSTRAINT ledger_transactions_event_check;
ALTER TABLE ledger_transactions ADD CONSTRAINT ledger_transactions_event_check CHECK (event IN (
    'REFUND_DUE', 'REVERSAL_CONFIRMED', 'COMPENSATION_DUE', 'COMPENSATION_CONFIRMED',
    'REFUND_CANCELLED', 'REFUND_PAID_ANOTHER_WAY', 'COMPENSATION_PAID_ANOTHER_WAY'));

CREATE TABLE other_payments (
    id                 bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    case_id            bigint NOT NULL REFERENCES cases,
    refund_paise       bigint NOT NULL CHECK (refund_paise >= 0),
    compensation_paise bigint NOT NULL CHECK (compensation_paise >= 0),
    reference          text NOT NULL CHECK (btrim(reference) <> ''),
    paid_at            timestamptz NOT NULL,
    proposed_by        bigint NOT NULL REFERENCES users,
    proposed_at        timestamptz NOT NULL,
    status             text NOT NULL DEFAULT 'PROPOSED'
                       CHECK (status IN ('PROPOSED', 'APPROVED', 'DECLINED')),
    decided_by         bigint REFERENCES users,
    decided_at         timestamptz,
    CHECK (refund_paise + compensation_paise > 0),
    CHECK (decided_by <> proposed_by),
    CHECK ((status = 'PROPOSED') = (decided_by IS NULL)),
    CHECK ((decided_by IS NULL) = (decided_at IS NULL))
);
CREATE UNIQUE INDEX one_other_payment_per_case ON other_payments (case_id)
    WHERE status <> 'DECLINED';
CREATE UNIQUE INDEX one_case_per_reference ON other_payments (reference)
    WHERE status <> 'DECLINED';

CREATE FUNCTION check_other_payment() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status <> 'PROPOSED' THEN
        RAISE EXCEPTION 'Payment % is already decided', OLD.id;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER check_other_payment BEFORE UPDATE ON other_payments
    FOR EACH ROW EXECUTE FUNCTION check_other_payment();

GRANT SELECT ON other_payments TO refundsafe_app;
-- Not the status: a payment always starts as a proposal.
GRANT INSERT (case_id, refund_paise, compensation_paise, reference, paid_at, proposed_by, proposed_at)
    ON other_payments TO refundsafe_app;
GRANT UPDATE (status, decided_by, decided_at) ON other_payments TO refundsafe_app;

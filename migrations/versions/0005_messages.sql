ALTER TABLE complaints
    ADD COLUMN payment_id  bigint REFERENCES payments,
    ADD COLUMN note        text,
    ADD COLUMN answered_by bigint REFERENCES users,
    ADD COLUMN answered_at timestamptz,
    ADD CONSTRAINT complaints_result_check
        CHECK (result IN ('NEEDS_PERSON', 'FOUND', 'NOT_FOUND', 'CHOOSE', 'ANSWERED')),
    ADD CONSTRAINT complaints_found_check CHECK (result <> 'FOUND' OR payment_id IS NOT NULL);
CREATE INDEX ON complaints (customer_id, received_at);
GRANT UPDATE (payment_id, note, answered_by, answered_at) ON complaints TO refundsafe_app;

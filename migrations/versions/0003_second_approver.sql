ALTER TABLE approvals DROP CONSTRAINT approvals_case_id_key;
ALTER TABLE approvals ADD CONSTRAINT one_decision_per_approver UNIQUE (case_id, approver_id);

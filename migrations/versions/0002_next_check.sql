ALTER TABLE movements ADD COLUMN next_check_at timestamptz;
GRANT UPDATE (next_check_at) ON movements TO refundsafe_app;

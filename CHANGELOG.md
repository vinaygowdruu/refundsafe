# Changelog

## After 1.0.0, 27 December 2026

- Review added: `docs/08-review.md`. Only documents changed
- MIT license added

## 1.0.0 (M8 test and release), 27 December 2026

- Test report with all 12 tests, a storm and a calm run, and the cost per case
- A test checks that every requirement has a test. Coverage below 90% now fails
- Install without internet: `scripts/offline_bundle.sh`
- The failure run also counts recoveries and unnecessary bank requests, and has a `--calm` option
- README for strangers, and a two-minute demo
- Full "break it" run for this version: all 5 seeds passed

## 0.8.0 (M7 message reader), 27 December 2026

- Customers can choose a payment that failed, or describe it in a message
- A small model (Qwen3 1.7B) reads messages on this computer, without internet. It is optional: `scripts/get_model.sh`
- Its answer is checked: an ID or amount that is not in the message is refused, and only the customer's own payments are searched
- Messages go to a person when the model is off, too slow or wrong twice. New page for operations: Messages
- Design 1.9: a date never finds a payment by itself, because the real model invented one
- Tests added after a sabotage check found three gaps: part of an ID, brackets in a message, and customers answering messages
- Local connections ignore proxy settings, so customer messages cannot leave this computer through a proxy
- The detector changed, so the full "break it" run was repeated: all 5 seeds passed

## 0.7.0 (M6 API and screens), 27 December 2026

- Web app on port 8160: case list, case page, approvals, manual review, "paid another way", and a customer's own page
- `scripts/start.sh` starts the bank, detector, worker and web app with sample payments
- Demo login with four roles, form tokens, safety headers, and masked names and phone numbers
- Logs of every RefundSafe program are masked
- The history now records lost replies. The worker changed, so the full "break it" run was repeated: all 5 seeds passed
- Design 1.8
- Test added after a sabotage check found a gap: a changed role must close pages at once

## 0.6.0 (M5 "break it" run), 26 December 2026

- `scripts/break_it.sh`: 1,000 payments for each of 5 seeds, while real processes are killed, database connections are cut and the bank fails. Results: `docs/05-break-it-results.md`
- Independent checker, tested with 14 planted mistakes
- A real process is killed at each of the 7 crash points
- The simulated bank's clock can run fast
- Design 1.7: corrected the claim that a seed repeats any failure exactly
- The run missed a planted bug at first, because it ended before midnight. Fixed, and all seeds were run again

## 0.5.0 (M4 detection and people), 26 December 2026

- Detector: `python -m refundsafe.detector` finds failed payments without a complaint
- Approvals above Rs 10,000, with no self-approval
- Manual review: a person can ask for another look, and the bank and the rules decide
- Missing rules: three tries, then a person
- Demo: `scripts/demo.sh` shows M4
- Design 1.5: closed a gap where one person could push a declined refund through. A new move, `MANUAL_REVIEW` to `AWAITING_APPROVAL`, and one decision per approver
- Paid another way (D9): closes a case after the bank refused for good, with a second person and a payment reference. Requirements 1.2 (F21, T12), design 1.6 and plan 1.2 (task 4.6)
- Test added after a sabotage check found a gap: a review gives five new checks

## 0.4.0 (M3 safe money movement), 26 December 2026

- Bank client that never mistakes "no reply" for "no"
- Worker: `python -m refundsafe.worker`. Reversals and compensation use the same path
- Status checks with growing waits, no resending after 24 hours, leases, and recovery after a crash at any of 7 points
- Demo: `scripts/demo.sh` shows M3
- Design 1.4: details settled while building, and the new column `next_check_at`
- Test added after a sabotage check found a gap: a worker must respect the waiting time

## 0.3.0 (M2 simulated bank), 26 December 2026

- Simulated bank with its own database and web API on port 8161: `python -m bank_sim`
- One payment per key, and one reversal per payment
- Failures: planned, or random and repeatable with a seed
- Demo: `scripts/demo.sh` shows M2, and `scripts/demo.sh 1` shows M1
- Design 1.3: list of bank failures. "Travelling" and "forget a key" are new

## 0.2.0 (M1 rules and database), 26 December 2026

- Deadlines, compensation and decisions, as pure functions
- Database tables, double-entry ledger, add-only history and case states
- Demo: `scripts/demo.sh`
- Design 1.2: separate database users for the owner and the application, closed ledger transactions, and open question D9
- Fixed: the first schema change failed to load because of `%` signs in the SQL file. Every database test depends on it, so they cover it

## 0.1.0 (M0 setup), 26 December 2026

- Project folder, settings, setup script, code checks and first tests

## Documents 1.1, 26 December 2026

Approved additions from the CaseFlow draft. The full list is in `docs/04-caseflow-merge.md`.

- Requirements: A4, Q6 and T11 are new; A2, T2, T6 and T10 are stricter
- Design: no resending after 24 hours, reversed ledger entries, three-way "break it" check, ports
- Plan: tasks 1.4, 3.3, 3.5, 4.4, 4.5, 5.4, 5.5, 7.3, 7.4 and 8.1 updated

RBI rules R1 to R7 were checked against the RBI page. None changed. Two points are now recorded as assumptions, because the UPI rules do not settle them: who receives compensation for a late reversal, and how part of a day counts.

## Documents 1.0, 26 December 2026

- Requirements, design and plan approved

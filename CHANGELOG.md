# Changelog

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

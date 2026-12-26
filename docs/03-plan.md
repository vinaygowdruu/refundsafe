# RefundSafe: Build plan

| | |
|---|---|
| Stage | 3 of 7: Plan |
| Version | 1.2, with task 4.6 for D9; 1.1 approved by Vinay on 26 December 2026 (changes are in `CHANGELOG.md`) |
| Date | 26 December 2026 |
| Based on | Requirements 1.1 and design 1.1 |
| Covers | PC version (F1 to F13) |

## 1. How we will work

1. One task at a time, in the order below.
2. For anything involving money or states, write the failing test first, then the code.
3. A task is done only when its "Done when" check passes and all earlier tests still pass.
4. One commit per task, with a clear message.
5. We stop at the end of each milestone. You run the demo, answer the "explain it" question without notes, and approve.
6. If the build shows the design is wrong, we change the design document first, then the code.
7. Every bug gets a failing test before its fix. The README shows only real results.

## 2. Milestones

| Milestone | Result you can see | Covers |
|---|---|---|
| M0 Setup | Empty project runs its first test | Q4 |
| M1 Rules and database | Correct deadlines and compensation; unsafe records refused | F2, F3, F8, F11, Q2, Q3 |
| M2 Simulated bank | A bank that can pay and then "lose" its reply | Needed by F4, F5 |
| **M3 Safe money movement** | One failed payment refunded once, despite a timeout | F4 to F8 |
| M4 Detection and people | Failed payments found automatically; approvals work | F1, F9, F10 |
| M5 "Break it" run | 1,000 cases survive random crashes | Q1, T3, T10 |
| M6 API and screens | Follow a case on screen, step by step | F13, Q5 |
| M7 Message reader | A typed complaint opens the right case | F12, A1 to A4 |
| M8 Test and release | Test report, README, demo, version 1.0 | All |

M5 comes before the screens and AI on purpose: we prove the money is safe first.

## 3. Tasks

### M0 Setup

| ID | Task | Done when |
|---|---|---|
| 0.1 | Create the project folder, Git repository and documents | Documents are in `docs/` |
| 0.2 | Set up Python and PostgreSQL in WSL Ubuntu, without Docker | Both versions are recorded |
| 0.3 | Add the package list, code checks and test runner | One sample test passes |

### M1 Rules and database

| ID | Task | Done when |
|---|---|---|
| 1.1 | Deadline and compensation functions | T4 passes, including month end, year end and midnight in Indian time |
| 1.2 | Decision function | Every payment status and amount limit gives the expected decision |
| 1.3 | Database tables and protections | A second case for a payment, or a duplicate movement, is refused |
| 1.4 | Double-entry ledger | An unbalanced entry cannot be committed; a dropped refund is reversed, not deleted |
| 1.5 | Add-only audit and ledger | Update and delete are refused by the database |
| 1.6 | Case states | Every move not in the design is refused |

### M2 Simulated bank

| ID | Task | Done when |
|---|---|---|
| 2.1 | Bank with its own database: payment status, reversal, credit, movement status | Each call works on its own |
| 2.2 | Bank key rules | Same key pays once; changed details are refused; a second reversal is refused |
| 2.3 | Failure switches: timeout before paying, timeout after paying, refusal, slow reply, still pending | Each can be turned on, and random mode repeats with the same seed |

### M3 Safe money movement

| ID | Task | Done when |
|---|---|---|
| 3.1 | Bank client | Tells apart success, refusal and "unclear" |
| 3.2 | Save, call, confirm | Normal refund closes the case and the ledger balances |
| 3.3 | Status checks and waiting | T1 passes; 5 unclear checks lead to manual review; T11 passes |
| 3.4 | Compensation through the same path | T5 passes |
| 3.5 | Worker with row locks and leases | T2 passes with two workers and 50 requests at once |
| 3.6 | Restart after a crash | A case saved as `SENT` finishes with one refund |

### M4 Detection and people

| ID | Task | Done when |
|---|---|---|
| 4.1 | Detector | Failed payments get one case each; successful ones get none |
| 4.2 | Payments still pending | On the deadline date they go to a person |
| 4.3 | Approvals above ₹10,000 | T8 passes; ₹10,000 exactly needs no approval |
| 4.4 | Manual review | A person can check the same key again but cannot create a new one, or resend after 24 hours |
| 4.5 | Missing rules | T6 passes: 3 tries, then a person |
| 4.6 | Paid another way (D9) | T12 passes; the ledger shows nothing owed |

### M5 "Break it" run

| ID | Task | Done when |
|---|---|---|
| 5.1 | Named crash points at each step | T3 passes at every point |
| 5.2 | Generator for 1,000 mixed cases | Same seed creates the same cases |
| 5.3 | Random kill and restart | Worker always recovers |
| 5.4 | Checker that compares expected results, our ledger and the bank's database | It **catches** a duplicate refund we plant on purpose |
| 5.5 | Full run with 5 different seeds | T10 passes each time |

Task 5.4 matters: a checker that has never caught a mistake proves nothing.

### M6 API and screens

| ID | Task | Done when |
|---|---|---|
| 6.1 | Demo login and roles | Each role sees only what the design allows |
| 6.2 | Case list and case page | Shows steps, deadline, movements and ledger |
| 6.3 | Approval and manual review screens | Both work from the browser |
| 6.4 | Masking | No full phone number appears in logs or screens |

### M7 Message reader

| ID | Task | Done when |
|---|---|---|
| 7.1 | Complaint form without AI | Customer can choose a payment and open a case |
| 7.2 | Small model on CPU | Works offline; license checked |
| 7.3 | Output checks and customer-only search | T7 passes; an invented ID is refused |
| 7.4 | Fallback to a person | Works with the model off, or after invalid output twice |
| 7.5 | Messages that try to trick it | T9 passes |

### M8 Test and release

| ID | Task | Done when |
|---|---|---|
| 8.1 | Full test report, T1 to T12, with cases completed, wrong actions, recoveries, cost per case and unnecessary bank calls | Every result is recorded; every PC requirement has a test; coverage is 90% or more |
| 8.2 | Clean install with the internet off | Works from the README alone |
| 8.3 | README with architecture, results, failures and limits | A stranger can understand and run it |
| 8.4 | Two-minute demo script | Shows the bank paying, the reply lost and one refund |
| 8.5 | Tag version 1.0 | You approve |

## 4. "Explain it" questions

| Milestone | Question to answer without notes |
|---|---|
| M1 | Why is money stored in paise, and why must debits equal credits? |
| M2 | Why does the bank also need to check the key? |
| M3 | The bank paid but we never heard back. What happens, step by step? |
| M4 | Why not refund a payment that is still pending on its deadline? |
| M5 | How do you know the test itself is correct? |
| M6 | What stops someone approving their own refund? |
| M7 | A customer tricks the AI. What is the worst that can happen? |

## 5. If time runs short

Cut in this order: M7 AI model (keep the plain form), then 6.3 screens, then polish. **Never cut M3 or M5.** They are the project.

## 6. Risks

| Risk | What we do |
|---|---|
| Takes time away from paid work | Paid work comes first; work here in fixed daily time |
| VM has different software versions | Ask for them early; use nothing unusual |
| Packages cannot be downloaded on the VM | Save Linux package files on the PC and test the offline install (8.2) |
| Small model reads messages badly | The form and a person are always available |
| You cannot explain code you did not write | "Explain it" question before each approval |

## 7. What we need before M0

- [x] This plan approved
- [ ] Windows PC on, with the Claude desktop app open
- [ ] Access to `D:\Projects`

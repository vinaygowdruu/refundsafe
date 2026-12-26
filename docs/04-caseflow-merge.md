# RefundSafe: CaseFlow merge

| | |
|---|---|
| Date | 26 December 2026 |
| Decision by Vinay | Combine CaseFlow and RefundSafe into one project named **RefundSafe** |
| Base | Requirements, design and plan 1.0 (approved) |
| Status of the additions below | Approved by Vinay on 26 December 2026 and included in documents 1.1 |

## 1. What stays

- **Name:** RefundSafe
- **Folder:** `D:\Projects\refundsafe`
- **Story:** failed UPI payments, RBI deadlines and late compensation
- **Approval:** needed above ₹10,000
- **Setup:** WSL Ubuntu, no Docker
- Milestones M0 to M8, in the approved order

## 2. What we add from CaseFlow

| ID | Addition | Changes |
|---|---|---|
| C1 | **24-hour limit on resending.** Once 24 hours have passed since a movement was first sent, nobody can send it again, even with the same key. Its status can still be checked. A bank may forget old keys, and compensation has no second protection at the bank | Design 3 and 4; tasks 3.3 and 4.4 |
| C2 | A transaction ID returned by the model must appear in the customer's message, so an invented ID is caught | Design 7; task 7.3 |
| C3 | If the model's output is invalid twice, a person takes over | Design 7; task 7.4 |
| C4 | If the rules cannot be loaded, try 3 times, then a person. Never use an older version instead | Design 6; task 4.5 |
| C5 | If a refund is dropped for good, the ledger entry is reversed with a new entry, never deleted | Design 5; task 1.4 |
| C6 | Send the same reversal 50 times at once; exactly one payment | Test T2; task 3.5 |
| C7 | The "break it" checker compares three records: expected results, our ledger and the bank's database | Task 5.4 |
| C8 | Run "break it" with 5 seeds instead of 3 | Task 5.5 |
| C9 | Every requirement has a test, checked automatically; coverage is 90% or more | Task 8.1 |
| C10 | Tests use a fixed fake message reader, so they never depend on the model | Milestone M7 |
| C11 | Report cases completed, wrong actions, recoveries, cost per case and unnecessary bank calls | Task 8.1 |
| C12 | Keep a `CHANGELOG.md`; every bug gets a failing test before its fix; the README shows only real results | Plan 1 |
| C13 | Ports 8160 for RefundSafe and 8161 for the simulated bank | Design 10 |

C11 measures the software. It does not score or compare AI models.

## 3. What we leave out from CaseFlow

| CaseFlow idea | Why |
|---|---|
| Shop orders, returns and damaged items | Replaced by failed UPI payments |
| Automatic limit of ₹2,000 | ₹10,000 is approved |
| Refund limit across several cases for one order | One payment can have only one case |
| Third request in 30 days goes to a person | It could delay money the customer is owed. Fraud checks come later (F19) |
| Docker Compose option | The project must run without Docker |
| `qwen3:14b` as the default model | Too heavy for a 4-core, 16 GB machine without a GPU |

## 4. Moving the folder

1. Create `D:\Projects\refundsafe`.
2. Put the three approved documents and this one in `docs/`.
3. Apply the additions in section 2 to those documents, make them version 1.1, and list the changes in `CHANGELOG.md`.
4. Move the CaseFlow drafts to `docs/old-caseflow/`. Do not delete them.

## 5. Before coding the rules

Done on 26 December 2026. R1 to R7 match the [original RBI directions](https://rbi.org.in/scripts/BS_ViewMasDirections.aspx?id=13807). Two open points are recorded as assumptions 3 and 4 in the requirements.

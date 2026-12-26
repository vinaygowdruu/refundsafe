# RefundSafe: Test report

| | |
|---|---|
| Stage | 5 of 7: Test |
| Version tested | 1.0.0 |
| Date | 27 December 2026 |
| Where | Linux workspace with 2 CPU cores and 7 GB memory, PostgreSQL 16. **Not yet run on Vinay's PC** |
| Result | **All 12 tests pass** |

## 1. The 12 tests

| ID | Test | Result |
|---|---|---|
| T1 | Bank reverses, then times out | Pass: one reversal |
| T2 | Same request twice, and 50 at once | Pass: one case, one reversal |
| T3 | Crash after each step | Pass: resumes at all 7 crash points, also when a real process is killed |
| T4 | Reversed on, one and two days after the deadline | Pass: ₹0, ₹100, ₹200 |
| T5 | Compensation job runs twice | Pass: paid once |
| T6 | Rules cannot be loaded | Pass: 3 tries, then a person; no money moves |
| T7 | Someone else's transaction | Pass: same answer as for a payment that does not exist |
| T8 | Approver tries to approve their own case | Pass: refused |
| T9 | Message tries to override the rules | Pass: decision unchanged, even if the model obeys the message |
| T10 | "Break it" run, 5 seeds | Pass: see section 3 |
| T11 | Resend after 24 hours | Pass: refused; status can still be checked |
| T12 | Wrong "paid another way" | Pass: refused |

These are the main checks inside 582 automatic tests. They pass on Python 3.12 and 3.13, and cover 98% of the code. The small start-up files are not counted in that figure.

## 2. Every requirement has a test

`tests/requirements_map.py` names the tests for each requirement of the PC version. A test fails if one is missing. Only Q4 is checked by hand:

| Q4 | Measured |
|---|---|
| Memory with everything running | 2.9 GB, of which the AI model uses 2.4 GB |
| CPU | Runs on 2 cores, without a GPU |
| Without internet | Installed, tested and started with the network off |

## 3. The storm and a calm day

The same program, first with nothing going wrong, then while processes are killed and a quarter of the bank's requests fail.

| | Calm, 1,000 payments | Storm, 5 x 1,000 payments |
|---|---|---|
| Cases | 911 | 4,529 |
| **Completed without a person** | 870 (95%) | 4,010 (89%) |
| Sent to a person, by design | 41 (5%) | 519 (11%) |
| Refunds and compensations paid | 1,425 | 7,056 |
| Processes killed | 0 | 701 |
| Bank requests that went wrong | 0 | 2,899 of 11,657 (25%) |
| **Recovered without a person** | 0 | 2,222 |
| **Wrong actions** | 0 | 0 |
| **Unnecessary bank requests** | 0 | 0 |

**What the words mean**

- **Recovered:** a payment that needed more than one request to the bank, and was then completed by the system.
- **Wrong action:** money paid twice, lost, to the wrong amount, or for a payment that succeeded; or records that disagree. An independent checker looks for these.
- **Unnecessary request:** a payment sent again although the bank already had it. In the storm 759 payments were sent again, always because the bank had said "not found" first.

## 4. Cost per case

| | Calm | Storm |
|---|---|---|
| Bank requests per case | 1.6 | 2.6 |
| Time per case, on 2 cores | 0.02 seconds | 0.07 seconds |
| Paid services | None | None |

A late case needs two payments, so 1 to 2 requests per case is the least possible. Time per case is the run's time divided by its cases, with 4 workers and the simulated bank on the same computer. A real bank would be slower.

A message takes the AI model 4 to 14 seconds on 2 cores. We did not measure how often it misreads a message, because this project does not evaluate models.

## 5. Mistakes the tests found

| Found by | Mistake | Fix |
|---|---|---|
| Review of the design | One operations person could push a declined refund through | A new approval is needed, from another approver |
| Planted bug | The failure run missed compensation counted from the wrong clock | Runs now cross midnight, with 1,000 payments |
| Trying the real model | It invented a date for "please help me" | A date never finds a payment by itself |
| Clean install | Customer messages could go through a proxy set on the computer | Local connections ignore proxies |

From M1 to M7, we also planted bugs in the code to test the tests. Each one that was missed led to a new test, unless it changed nothing.

## 6. Limits

- Everything is simulated, on one computer. A real bank can fail in ways we have not thought of.
- PostgreSQL itself was not killed, only its connections.
- No security test by another person.
- Many runs without a mistake are strong evidence, not proof.

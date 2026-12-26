# RefundSafe: "Break it" results (T10)

| | |
|---|---|
| Date | 26 December 2026 |
| Version | 0.6.0 |
| Where | Linux workspace with 2 CPU cores, Python 3.13, PostgreSQL 16. Not yet run on Vinay's PC |
| Result | **Passed for all 5 seeds** |

Run it again with `scripts/break_it.sh`. It takes about 6 minutes.

## What happened

5,000 payments, of which 4,524 needed a case.

| | Seed 1 | Seed 2 | Seed 3 | Seed 4 | Seed 5 | Total |
|---|---|---|---|---|---|---|
| Cases | 913 | 909 | 894 | 905 | 903 | **4,524** |
| Closed without a person | 781 | 828 | 765 | 800 | 773 | **3,947 (87%)** |
| Sent to a person | 132 | 81 | 129 | 105 | 130 | **577 (13%)** |
| Refunds paid by the bank | 857 | 875 | 848 | 850 | 849 | **4,279** |
| Compensations paid by the bank | 557 | 570 | 550 | 558 | 551 | **2,786** |
| Worker deaths | 121 | 135 | 121 | 120 | 115 | **612** |
| Detector deaths | 22 | 7 | 13 | 16 | 16 | **74** |
| Bank deaths | 2 | 2 | 2 | 2 | 2 | **10** |
| Times all database connections were cut | 11 | 8 | 14 | 11 | 13 | **57** |
| Bank requests | 2,345 | 2,289 | 2,314 | 2,295 | 2,303 | **11,546** |
| Bank requests that went wrong on purpose | 586 | 546 | 570 | 545 | 563 | **2,810 (24%)** |

| What must never happen | Found |
|---|---|
| Refund paid twice | 0 |
| Compensation paid twice, or the wrong amount | 0 |
| Failed payment lost | 0 |
| Money moved for a payment that succeeded | 0 |
| Ledger out of balance, or different from the bank | 0 |

"Sent to a person" is by design: the bank refused for good, or stayed unclear after 5 checks. After the storm, the run plays the part of these people, and every case is finished.

## Second full run, version 0.7.0

The worker changed in M6: it now writes each lost reply into the history. So all 5 seeds were run again on 27 December 2026. **Passed for all 5 seeds.**

| | Total |
|---|---|
| Cases | 4,521 |
| Closed without a person | 3,980 (88%) |
| Sent to a person | 541 (12%) |
| Refunds and compensations paid by the bank | 4,274 and 2,778 |
| Processes killed | 680 |
| Bank requests that went wrong on purpose | 2,862 of 11,586 (25%) |
| Paid twice, lost, wrong amount, or ledger different from the bank | 0 |

The payments are the same as in the first run, but the processes died at other moments, so the numbers differ a little.

## Third full run, version 0.8.0

The detector changed in M7: it can now also look at one payment when a customer asks. So all 5 seeds were run again on 27 December 2026. **Passed for all 5 seeds:** 4,513 cases, 4,279 refunds, 2,777 compensations, 720 processes killed, 2,890 of 11,615 bank requests went wrong on purpose, and 0 payments were paid twice, lost or wrong.

## Fourth full run, version 1.0.0

Run for the release on 27 December 2026. **Passed for all 5 seeds.** The numbers, with a calm run to compare, are in the [test report](06-test-report.md).

## How we know the test works

1. **Independent checker.** It uses none of RefundSafe's or the bank's code, and compares the plan, our database and the bank's database.
2. **Planted mistakes.** 14 mistakes are planted in the records, such as a second refund or a missing history step. It catches all 14.
3. **Real bugs.** Two bugs were put into RefundSafe itself:

| Bug | First version of the test | Final version |
|---|---|---|
| A new key for each compensation request | Caught | Not run again |
| Compensation counted from our clock, not the bank's | **Missed**, with 400 payments | Caught, with 1,000 payments |

The second bug was missed because the run ended before midnight, when the two dates start to differ. Runs now start 15 minutes before midnight. All 5 seeds were run again after this change, and the table above shows only those runs.

## Limits

- The bank is simulated. A real bank can fail in ways we have not thought of.
- Everything ran on one computer. A network split between several computers was not tested.
- PostgreSQL itself was not killed. Only the connections to it were cut.
- 5,000 payments without a mistake is strong evidence, not proof.

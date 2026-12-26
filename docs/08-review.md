# RefundSafe: Review

| | |
|---|---|
| Stage | 7 of 7: Review |
| Date | 27 December 2026 |
| Version reviewed | 1.0.0, approved by Vinay on 27 December 2026 |
| Still open | Not yet run on Vinay's Windows PC |

## 1. Did we reach the goal?

Yes, in simulation. In the release run, 4,529 cases went through 701 killed processes, and none was paid twice, lost or wrong. All 12 tests pass. The details are in the [test report](06-test-report.md).

## 2. What went wrong, and what we learned

| What happened | Fix | Lesson |
|---|---|---|
| The application's database user could give itself back the right to change history | Two database users | A lock is useless if the same person holds the key |
| One operations person could push a declined ₹15,000 refund through | People can only ask for another look; the bank and the rules decide | Check the unusual paths, not only the main one |
| The first failure run missed a planted bug, because it ended before midnight | Runs cross midnight, with more payments | A test that passes proves little until you have seen it fail |
| The AI model invented a date for "please help me" | A date never finds a payment by itself | Check what a model says against something it cannot change |
| The second try would have asked the model exactly the same question | The second try asks for a different answer | A retry must be able to give another result |
| Customer messages could go through a proxy set on the computer | Local connections ignore proxies | A clean install finds what your own computer hides |

## 3. What worked

- **Safety before screens.** The money part was finished and attacked before the web app and the AI.
- **An independent checker.** It shares no code with RefundSafe, so both cannot be wrong in the same way.
- **Planting bugs.** It showed which tests were weak.

## 4. What we would do differently

- Run it on the Windows PC from the first milestone, not at the end.
- Try the real AI model earlier. It broke an assumption within minutes.

## 5. Explain it without notes

Answer aloud first. Then check that you covered the points.

| Question | Your answer should include |
|---|---|
| Why store money in paise, and why must debits equal credits? | Decimals round; whole numbers do not. Every rupee must come from somewhere, so a mistake shows at once |
| Why does the bank also need to check the key? | "Not found" may mean the first request is still travelling. Only the bank can see both |
| The bank paid but we never heard back. What happens? | It was saved before sending. Wait, ask about the same key, the bank says "completed", record it. No second payment |
| Why not refund a payment that is still pending on its deadline? | It may still succeed. Then the other side and the customer would both have the money. A person looks |
| How do you know the test itself is correct? | Planted mistakes, an independent checker, and the bug it first missed |
| What stops someone approving their own refund? | The server checks who the customer is and who worked on the case. Hiding the button is not enough |
| A customer tricks the AI. What is the worst that can happen? | It points at another of that customer's own payments. The bank and the rules still decide |

## 6. What could come next

1. Daily reconciliation with the bank's records (F17). It covers banks without keys or status checks.
2. An outage with 50,000 failed payments, most urgent first (F16).
3. Several banks with different behaviour (F14).

None of these is needed to show the project.

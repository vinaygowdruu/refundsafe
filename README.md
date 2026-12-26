# RefundSafe

Finds failed UPI payments, returns each one exactly once, and pays compensation automatically when the return is late.

Everything is simulated: no real banks, money or customers.

**Status:** M6 is built: failed payments are found without a complaint and returned once, late ones get compensation, large ones need approval, and refunds the bank refuses for good can be closed safely. There is a web app for customers and staff. In two full runs of 5,000 payments, with processes killed 1,376 times in all, nobody was paid twice and no payment was lost ([results](docs/05-break-it-results.md)). Next is the message reader (M7).

![A refund whose reply was lost, step by step](docs/images/case.png)

## Run it

You need Ubuntu 24.04, on its own or in WSL. Docker is not needed.

```bash
./scripts/setup.sh   # Python packages and PostgreSQL databases
./scripts/test.sh    # code checks and tests
./scripts/start.sh   # everything together: open http://localhost:8160
./scripts/demo.sh    # shows the newest part; add 1, 2, 3 or 4 to see an earlier part
./scripts/break_it.sh  # the full failure test, about 6 minutes
```

On Windows with WSL Ubuntu, double-click `1 - Setup and test.bat`, then `4 - Start RefundSafe.bat`.

### Try it in the browser

| Log in as | Try |
|---|---|
| asha, customer | Your money is back, with compensation |
| kiran, auditor | Open the ₹2,000 case: the reply was lost, and there was still one refund |
| chitra, approver | You cannot approve your own ₹15,000 refund |
| ravi, approver | Approve it, and watch it finish |
| mina, operations | Record ₹1,200 for the closed account. It is refused, because compensation is owed too |
| tara, approver | Agree to the correct amount |

## Documents

| Document | What it answers |
|---|---|
| [Requirements](docs/01-requirements.md) | What must it do? |
| [Design](docs/02-design.md) | How does it work? |
| [Plan](docs/03-plan.md) | In what order is it built? |
| ["Break it" results](docs/05-break-it-results.md) | Does it survive failures? |
| [CaseFlow merge](docs/04-caseflow-merge.md) | What was combined, and what was left out? |
| [Changelog](CHANGELOG.md) | What changed? |

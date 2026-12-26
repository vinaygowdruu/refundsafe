# RefundSafe

Finds failed UPI payments, returns each one exactly once, and pays compensation automatically when the return is late.

Everything is simulated: no real banks, money or customers.

**Status:** M4 is built: failed payments are found without a complaint and returned once, late ones get compensation, large ones need approval, and refunds the bank refuses for good can be closed safely. The big failure test (M5) comes next.

## Run it

You need Ubuntu 24.04, on its own or in WSL. Docker is not needed.

```bash
./scripts/setup.sh   # Python packages and PostgreSQL databases
./scripts/test.sh    # code checks and tests
./scripts/demo.sh    # shows the newest part; add 1, 2 or 3 to see an earlier part
```

On Windows with WSL Ubuntu, double-click `1 - Setup and test.bat`, then `2 - Demo.bat`.

## Documents

| Document | What it answers |
|---|---|
| [Requirements](docs/01-requirements.md) | What must it do? |
| [Design](docs/02-design.md) | How does it work? |
| [Plan](docs/03-plan.md) | In what order is it built? |
| [CaseFlow merge](docs/04-caseflow-merge.md) | What was combined, and what was left out? |
| [Changelog](CHANGELOG.md) | What changed? |

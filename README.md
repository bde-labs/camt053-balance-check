Check one saved camt.053 file: booked entries, continuity, and batch totals.

![Checks](https://github.com/bde-labs/camt053-balance-check/actions/workflows/checks.yml/badge.svg) ![Python](https://img.shields.io/badge/python-3.9%2B-blue) ![Dependencies](https://img.shields.io/badge/dependencies-zero-brightgreen) ![License](https://img.shields.io/badge/license-MIT-blue)

Run without installing:

```sh
uvx --from git+https://github.com/bde-labs/camt053-balance-check camt053-balance-check samples/clean-001-08.xml
```

Or install with `pipx install git+https://github.com/bde-labs/camt053-balance-check`, then run `camt053-balance-check` with a file. From a checkout, use `python3 -B -m camt053_balance_check`:

```sh
python3 -B -m camt053_balance_check samples/clean-001-08.xml
totals statements=1 entries=1 reconciled=1 version=08
verdict pass
```

## What it checks

The command checks booked entries against opening and closing balances, continuity between statements, currencies, and batch detail totals. Pass `-` to read stdin. Exit codes are 0 for pass, 1 for findings, and 2 for an input error.

## Scope and non-goals

It checks one saved camt.053 document locally without network access or writing files. It is not a full ISO 20022 schema validator. The project was informed by a public budgeting-app issue and a public ledger-app issue.

## Contributing

Run `bash check` from the project directory before submitting changes. The tests use only the Python standard library.

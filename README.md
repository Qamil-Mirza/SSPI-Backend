# sspi-backend

Data and scoring for the Sustainable and Shared-Prosperity Policy Index (SSPI):
sources are stored in PostgreSQL, scored the way the legacy SSPI scores them,
and read back as pandas DataFrames.

## Quick setup

You need Python 3.12 or newer, `git`, and Docker Desktop (or a PostgreSQL
server of your own). On macOS or Linux, from the repository folder:

```bash
scripts/setup.sh --demo        # a few minutes the first time; --demo also downloads and scores BIODIV
source .venv/bin/activate      # in every new terminal
```

The script does five things and says what it is doing at each step:

1. finds Python 3.12 or newer;
2. creates the virtual environment `.venv` and installs the package into it;
3. creates `.env` from `.env.example` (it holds `DATABASE_URL`);
4. starts PostgreSQL 16 in Docker, unless `DATABASE_URL` already reaches a
   database (`--no-docker` never starts Docker);
5. creates the tables and runs a test query.

It is safe to run again, and it never deletes anything. A new database is
empty: `--demo` loads BIODIV, and the [researcher guide](docs/researcher-guide.md#refreshing-data-ingest)
shows how to load the rest. If something fails, the message says what to do;
[docs/setup.md](docs/setup.md) walks through the same steps by hand (and is
the route on Windows).

## Use it

```python
from sspi import SSPI

sspi = SSPI()
sspi.query(indicators=["BIODIV"], countries=["MYS", "AUT"], years=(2000, 2023))
sspi.query(items=["SSPI", "SUS", "ECO"], countries=["MYS"])   # overall, pillar and category scores
```

`query()` only reads what is stored. Three explicit calls change what is stored:

| Call | Does |
|---|---|
| `sspi.ingest("UNSDG_MARINE")` | refreshes a dataset from its source |
| `sspi.run("BIODIV")` | recomputes one indicator's scores |
| `sspi.aggregate()` | recomputes category, pillar and SSPI scores from the indicator scores |

## Read next

- [Setup](docs/setup.md): from a fresh clone to your first query
- [Researcher guide](docs/researcher-guide.md): how the data flows, what each
  indicator means, and what can be run today
- [`SSPI` reference](docs/sspi-reference.md): every method, its arguments,
  results and errors, with examples
- [Sensitivity analysis notebook](notebooks/sensitivity_analysis.ipynb): how
  much the rankings depend on methodology choices; runs without a database
  (`pip install -e ".[notebooks]"`, then `jupyter lab notebooks/`)
- [Contributing](CONTRIBUTING.md): how to change the methodology (outlier and
  imputation rules, sources) and get the change approved
- [Troubleshooting](docs/troubleshooting.md)
- [Methodology questions](docs/methodology-conflicts.md): open questions for
  methodology review
- [Migration parity](docs/indicator-migration.md): how each result is checked
  against the legacy SSPI

## Develop

```bash
python -m pytest -q             # database tests also run when SSPI_TEST_DATABASE_URL is set
```

Every pull request runs the full suite on GitHub Actions, PostgreSQL tests
included. [CONTRIBUTING](CONTRIBUTING.md) shows how to add an outlier rule,
change an imputation rule or fix a data source, and how each change is
approved.

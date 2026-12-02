# sspi-backend

Data and scoring for the Sustainable and Shared-Prosperity Policy Index (SSPI):
sources are stored in PostgreSQL, scored the way the legacy SSPI scores them,
and read back as pandas DataFrames.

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
- [Troubleshooting](docs/troubleshooting.md)
- [Methodology questions](docs/methodology-conflicts.md): open questions for
  methodology review
- [Migration parity](docs/indicator-migration.md): how each result is checked
  against the legacy SSPI

## Develop

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env            # set DATABASE_URL
alembic upgrade head            # create the tables
python -m pytest -q             # database tests run when SSPI_TEST_DATABASE_URL is set
```

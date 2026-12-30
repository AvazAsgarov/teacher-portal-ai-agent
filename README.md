# Teacher Portal AI Agent

A demo agent that finishes school portal work from one Azerbaijani sentence and one approval. Under construction; all data is invented.


## Development

Needs Python 3.12 and [uv](https://docs.astral.sh/uv/).

Once per clone, turn on the pre-commit check for private words and API keys:

```sh
git config core.hooksPath .githooks
```

Then, in `backend/`:

```sh
uv sync
uv run python -m app.seed   # create or reset the demo data (the request log is kept)
uv run python -m app.main   # serve on http://127.0.0.1:8000
uv run pytest
uv run ruff check . ../scripts
uv run ruff format --check . ../scripts
uv run mypy app ../scripts
```

Keys go in `.env` at the repository root; copy `.env.example`.

### Private words

`scripts/check_private.py` reads its word list from outside the repository: the file named by
`PRIVATE_WORDS_FILE` (default `../teacher-portal-private/words.txt`) and the `PRIVATE_WORDS`
variable, one word per line. In CI the repository secret `PRIVATE_WORDS` should hold school words
only, so that real names are never uploaded; the local hook checks those.

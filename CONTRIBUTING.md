# Contributing

Bug reports and small fixes are welcome. For a larger change, open an issue first: the project is a proposal for one school's platform, so its scope is narrow on purpose.

## Set up

Follow the [quick start](README.md#quick-start), then turn on the pre-commit check once per clone:

```sh
git config core.hooksPath .githooks
```

It refuses a commit that holds an API key or a private word. To add your own words, put them one per line in a file outside the repository and name it in `PRIVATE_WORDS_FILE`.

To work on the interface with live reload, run the backend and, in a second terminal in `frontend/`, `npm run dev`. `npm run dev:fixtures` needs no backend: it uses built-in sample replies.

## Before a pull request

In `backend/`:

```sh
uv run pytest
uv run ruff check . ../scripts
uv run ruff format --check . ../scripts
uv run mypy app ../scripts
```

In `frontend/`:

```sh
npm run build
npx playwright install chromium
npm run test:e2e
```

- Keep the [safety rules](docs/ARCHITECTURE.md#safety-rules). A change that lets the model save anything will not be accepted.
- Add a test for every change in behaviour. Tests must not call a paid service.
- Code and documents are in English, the interface is in polite Azerbaijani.
- Use invented names only, never real pupils or real school data.
- Write [conventional commit](https://www.conventionalcommits.org/) messages.

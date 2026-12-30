# Security

## Reporting a problem

Please do not open a public issue. Use **Security → Report a vulnerability** in this repository. Only the latest version is maintained.

## Know before you run it

This is a prototype with invented data.

- **There is no sign-in.** The server listens on `127.0.0.1` only, and the Docker command in the README publishes it there only. Do not put it on a network.
- **Do not enter real pupil data.** With keys set, sentences, the text of attached Excel files, open cards and the data in earlier answers go to the model provider. Recordings, with class and pupil names as hints, go to the speech provider. Without keys nothing leaves the computer.
- **Keys** belong in `.env`, which git ignores. A pre-commit hook and CI look for keys in every tracked file.

How the agent is kept from saving or guessing is described in [Architecture](docs/ARCHITECTURE.md#safety-rules).

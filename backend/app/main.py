"""The web application. `uv run python -m app.main` serves it on this machine only."""

import uvicorn
from fastapi import FastAPI

from app import config
from app.contracts import Contracts
from app.routes import chat, files, portal, proposals, speech

app = FastAPI(title="Teacher Portal AI Agent")
for module in (portal, chat, proposals, files, speech):
    app.include_router(module.router, prefix="/api")


@app.get("/api/health")
def health() -> dict[str, bool]:
    return {"ok": True}


@app.get("/api/contracts")
def contracts() -> Contracts:
    """Exists for TypeScript type generation: it puts the contracts into the OpenAPI schema."""
    return Contracts()


if __name__ == "__main__":
    uvicorn.run(app, host=config.HOST, port=config.PORT)

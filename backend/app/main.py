"""The web application. `uv run python -m app.main` serves it on this machine only."""

import mimetypes

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app import config, errors
from app.contracts import Contracts
from app.routes import chat, files, help, portal, proposals, speech

DIST = config.BACKEND.parent / "frontend" / "dist"  # the built interface, when there is one
# Windows takes these from the registry, where ".js" is sometimes plain text.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")


def _page(request: Request) -> FileResponse | None:
    """A file of the built interface, or its start page for a client-side route."""
    path = request.url.path.lstrip("/")
    if request.method not in ("GET", "HEAD") or path.lower().split("/")[0] == "api":
        return None
    # Only a name found inside the build is opened, so no path can lead outside it.
    built = {f.relative_to(DIST).as_posix(): f for f in DIST.rglob("*") if f.is_file()}
    if path in built:
        return FileResponse(built[path])
    if "index.html" not in built or path.startswith("assets/"):
        return None
    return FileResponse(built["index.html"], headers={"Cache-Control": "no-cache"})


app = FastAPI(title="Teacher Portal AI Agent", responses=errors.RESPONSES)
errors.install(app, _page)
for module in (portal, chat, proposals, files, speech, help):
    app.include_router(module.router, prefix="/api")


class Health(BaseModel):
    ok: bool


@app.get("/api/health")
def health() -> Health:
    return Health(ok=True)


@app.get("/api/contracts")
def contracts() -> Contracts:
    """Exists for TypeScript type generation: it puts the contracts into the OpenAPI schema."""
    return Contracts()


if __name__ == "__main__":
    uvicorn.run(app, host=config.HOST, port=config.PORT)

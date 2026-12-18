"""Same-origin ASGI entry point for the production OCI image."""
from pathlib import Path
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from backend.app.main import app as api

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=api.router.lifespan_context)
app.mount("/api", api)
app.mount("/", StaticFiles(directory=Path(__file__).parent.parent / "dist", html=True), name="dashboard")

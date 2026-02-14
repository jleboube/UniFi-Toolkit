"""
Network Advisor FastAPI application factory
"""
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pathlib import Path
import logging

from tools.network_advisor import __version__
from tools.network_advisor.routers import advisor
from tools.network_advisor.routers import floorplan
from tools.network_advisor.routers import diagnostics

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).parent

templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


def create_app() -> FastAPI:
    """
    Create and configure the Network Advisor sub-application
    """
    app = FastAPI(
        title="Network Advisor",
        version=__version__,
        description="Network optimization recommendations for UniFi",
    )

    # Mount static files
    app.mount(
        "/static",
        StaticFiles(directory=str(BASE_DIR / "static")),
        name="advisor_static",
    )

    # Include API routers
    app.include_router(advisor.router)
    app.include_router(floorplan.router)
    app.include_router(diagnostics.router)

    @app.get("/")
    async def index(request: Request):
        """Serve the Network Advisor page"""
        return templates.TemplateResponse(
            "index.html",
            {"request": request, "version": __version__},
        )

    return app

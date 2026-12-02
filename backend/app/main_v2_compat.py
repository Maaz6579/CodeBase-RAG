"""Canonical CodebaseGPT API combining Phase 1 and Phase 2 routes.

Run with: python -m uvicorn app.main_v2_compat:app --reload --port 8000
"""

from .main import app
from .main_v2 import router as phase2_router
from .services.structure_api import router as structure_router
from .services.impact_api import router as impact_router


app.include_router(phase2_router)
app.include_router(structure_router)
app.include_router(impact_router)

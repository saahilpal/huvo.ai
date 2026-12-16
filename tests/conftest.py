"""Shared pytest fixtures for module-level isolation of the canonical TruthStore."""

import pytest

import simulator.app as sim_app
from app import _session_stores, store
from app import app as engine_app


@pytest.fixture(autouse=True, scope="module")
def _reset_canonical_store_between_modules():
    """Ensure each test module starts with clean seeded fixtures."""
    sim_app.app.state.engine_asgi_app = engine_app
    _session_stores.clear()
    store.seed_all_fixtures()
    yield
    _session_stores.clear()
    store.seed_all_fixtures()

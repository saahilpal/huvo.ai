import sys
from pathlib import Path

sim_dir = Path(__file__).resolve().parent.parent
if str(sim_dir) not in sys.path:
    sys.path.insert(0, str(sim_dir))

from app import app  # noqa: E402

__all__ = ["app"]

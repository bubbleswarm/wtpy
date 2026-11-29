"""A strategy class owned by the review suite, outside the demo package.

spawn workers must be able to import the strategy module by name; owning the
class here proves the reference mechanism is not accidentally tied to
demos/Strategies.
"""

from __future__ import annotations

import sys
from pathlib import Path

_DEMO_STRATEGIES = Path(__file__).resolve().parents[2] / "demos" / "Strategies"
if str(_DEMO_STRATEGIES) not in sys.path:
    sys.path.insert(0, str(_DEMO_STRATEGIES))

from DualThrust import StraDualThrust


class ReviewDualThrust(StraDualThrust):
    """Module-level subclass used to prove import-by-reference under spawn."""

    pass

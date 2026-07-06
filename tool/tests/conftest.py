"""Make the ``tool/`` modules importable and share a parsed-CIFP fixture.

Integration tests are gated on the real ``FAACIFP18`` being locatable, so a
checkout without the (uncommitted) data still passes.
"""

import os
import sys

import pytest

TOOL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if TOOL_DIR not in sys.path:
    sys.path.insert(0, TOOL_DIR)

import cifp  # noqa: E402


def cifp_available() -> bool:
    try:
        cifp.find_cifp()
        return True
    except FileNotFoundError:
        return False


requires_cifp = pytest.mark.skipif(
    not cifp_available(), reason="FAACIFP18 not present (data is not committed)"
)


@pytest.fixture(scope="session")
def model():
    if not cifp_available():
        pytest.skip("FAACIFP18 not present")
    return cifp.load_cifp()

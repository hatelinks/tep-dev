import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from fake_bruce import FakeBruce  # noqa: E402

from bruce_mcp.link import BruceLink  # noqa: E402
from bruce_mcp.safety import Policy  # noqa: E402
from bruce_mcp.server import BruceTools  # noqa: E402


@pytest.fixture
def dev():
    d = FakeBruce()
    yield d
    d.close()


@pytest.fixture
def tools(dev):
    link = BruceLink(port=dev.port, settle=0.1, chunk_delay=0)
    t = BruceTools(link, Policy())
    yield t
    link.close()


@pytest.fixture
def danger_tools(dev):
    link = BruceLink(port=dev.port, settle=0.1, chunk_delay=0)
    t = BruceTools(link, Policy(allow_destructive=True, allow_tx=True))
    yield t
    link.close()

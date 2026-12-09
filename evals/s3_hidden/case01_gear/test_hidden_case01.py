"""Hidden tests for eval case 1 (gear request, Zandvoort). The agent never reads these: the runner copies them,
hidden_hud.py and hidden_gear.py into the finished workspace's tests/ and runs them there."""
import pytest
from hidden_gear import *  # the shared gear tests, collected here


@pytest.fixture
def track():
    return "zandvoort"

import os
 
os.environ["DEV_MODE"] = "true"
 
import sys  # noqa: E402 -- must set DEV_MODE before importing server
 
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
 
from server import FOCUS_ONLY, VK, _read_temps  # noqa: E402
 
 
def test_media_keys_defined():
    assert VK["play_pause"] == 0xB3
    assert len(VK) == 5
 
 
def test_focus_only_defined():
    assert "now_playing" in FOCUS_ONLY
 
 
def test_read_temps_without_hardware_lib():
    # DEV_MODE means _hw_computer was never initialized -> graceful None, None
    cpu, gpu = _read_temps()
    assert cpu is None and gpu is None

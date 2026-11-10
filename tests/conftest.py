import os
import sys
import tempfile

# Must be set before `server` is imported anywhere: fake OS calls, and keep
# test config out of the real user profile.
os.environ["DEV_MODE"] = "true"
os.environ["DOCKY_DATA_DIR"] = tempfile.mkdtemp(prefix="docky-test-")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))

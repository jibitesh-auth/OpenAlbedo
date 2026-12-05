"""Test-wide setup: keep test analyses out of the real learning database."""
import os
import tempfile

os.environ.setdefault("OPENALBEDO_LEARNING_DB", os.path.join(tempfile.mkdtemp(prefix="oa-learning-"), "learning.db"))
# Search tests use their own small places index, not the large one built on this machine.
os.environ.setdefault("OPENALBEDO_PLACES_DIR", tempfile.mkdtemp(prefix="oa-places-"))


# The test client stands in for a browser on our own site: browsers send Sec-Fetch-Site,
# which the site-only API guard looks for. Tests that act as an outside caller override it.
import starlette.testclient as _tc  # noqa: E402

_orig_init = _tc.TestClient.__init__


def _browser_like_init(self, *args, headers=None, **kwargs):
    merged = {"Sec-Fetch-Site": "same-origin"}
    merged.update(headers or {})
    _orig_init(self, *args, headers=merged, **kwargs)


_tc.TestClient.__init__ = _browser_like_init

"""Regression tests on wallet histories captured from real networks (`adal e2e --save-fixture`).

Each fixture holds the raw zecd history of a campaign and the state the site showed. Re-running the
tally on the raw history must give the same accounting, so a change in tally.py that would misread
real zecd output fails here.
"""

import json
from pathlib import Path

import pytest

from adal.tally import tally

FIXTURES = sorted((Path(__file__).parent / "fixtures").glob("*.json"))
KEYS = ("raised_zat", "spent_zat", "fees_zat", "explained_zat", "unexplained_zat", "hidden_outflow_zat",
        "donations_count", "votes_count", "donor_keys", "verified", "warnings", "expected_balance_zat")


@pytest.mark.skipif(not FIXTURES, reason="no captured fixtures yet")
@pytest.mark.parametrize("path", FIXTURES, ids=[p.stem for p in FIXTURES])
def test_captured_history_recomputes_to_the_same_state(path):
    fx = json.loads(path.read_text())
    st = fx["state"]
    again = tally(fx["history"], cid=fx["cid"], tip_height=st["tip_height"], own_addresses=fx["addresses"],
                  balance_zat=st["balance_zat"], enhanced_through=st["tip_height"], synced=True).to_dict()
    for key in KEYS:
        assert again[key] == st[key], key
    assert [p["options"] for p in again["proposals"]] == [p["options"] for p in st["proposals"]]

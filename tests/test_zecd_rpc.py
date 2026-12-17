"""The real zecd client against a zecd-compatible RPC server, and the live end-to-end check."""

import pytest
from fastapi.testclient import TestClient

from adal import protocol as p
from adal.app import create_app
from adal.e2e import ORGANIZER_ZAT, VOTE_ZAT, E2EError, LiveCheck, Plan
from adal.fakechain import FakeChain
from adal.fakezecd import FakeZecd, FakeZecdServer
from adal.store import Campaign, Store
from adal.zecd import BackendError, Zecd

UFVK = "uviewdemo1livecheckcampaign"
CID = p.campaign_id(UFVK)
WALLET = f"c-{CID}"


@pytest.fixture
def node():
    chain = FakeChain(start_height=3_700_000)
    rpc = FakeZecd(chain, default_wallet=None, import_polls=1)
    with FakeZecdServer(rpc) as srv:
        yield chain, rpc, Zecd(srv.url, "zec", "pw")


def test_onboard_waits_for_the_fleet_import(node):
    chain, rpc, z = node
    address = z.onboard(WALLET, UFVK, 3_699_000)
    assert address.startswith("u1demo") and WALLET in z.list_wallets()
    assert z.onboard(WALLET, UFVK, 3_699_000)  # idempotent: "already loaded" is fine


def test_reads_go_through_json_rpc(node):
    chain, rpc, z = node
    address = z.onboard(WALLET, UFVK, 3_699_000)
    chain.receive(WALLET, 123_456_789, p.memo_donation(bytes(32), "Сәттілік!"))
    chain.mine()
    history = z.history(WALLET)
    assert len(history) == 1 and history[0]["amountZat"] == 123_456_789
    assert history[0]["memoStr"].endswith("Сәттілік!") and history[0]["address"] == address
    assert z.balance_zat(WALLET) == 123_456_789  # decimals parsed exactly
    assert z.sync(WALLET)["synced"] is True
    assert z.chain_tip() == chain.height  # no default wallet: falls back to a loaded one


def test_errors_keep_their_codes(node):
    chain, rpc, z = node
    with pytest.raises(BackendError) as e:
        z.history("nope")
    assert e.value.code == -18
    with pytest.raises(BackendError) as e:
        Zecd(z.url, "zec", "wrong").list_wallets()
    assert e.value.code == 401


def test_sends_carry_memos_and_respect_funds(node):
    chain, rpc, z = node
    address = z.onboard(WALLET, UFVK, 3_699_000)
    rpc.add_organizer("organizer", WALLET)
    rpc.add_donor("donor", 50_000)
    with pytest.raises(BackendError) as e:
        z.send("organizer", address, "0.00001", p.memo_claim("my-campaign"))
    assert e.value.code == -6
    z.send("donor", address, "0.0003", p.memo_news("hello"))
    chain.mine()
    txid = z.send("organizer", address, "0.00001", p.memo_claim("my-campaign"))
    chain.mine()
    entries = [e for e in z.history(WALLET) if e["txid"] == txid]
    assert {e["category"] for e in entries} == {"send", "receive"}  # a self-send pair
    assert all(e["memoStr"] == "ADAL1 C my-campaign" for e in entries)


def make_site(chain, z, donor_zat=1 * p.ZAT_PER_ZEC):
    store = Store(":memory:")
    address = z.onboard(WALLET, UFVK, 3_699_000)
    store.add(Campaign(slug="live-check", title="Live check", ufvk=UFVK, birthday=3_699_000, wallet=WALLET,
                       address=address))
    return TestClient(create_app(z, store, cache_ttl=0, birthday_window=None)), store


def test_live_check_passes_end_to_end(node):
    chain, rpc, z = node
    http, _ = make_site(chain, z)
    rpc.add_organizer("organizer", WALLET)
    rpc.add_donor("donor", 1 * p.ZAT_PER_ZEC)
    lines = []
    check = LiveCheck("http://testserver", "live-check", z, "organizer", z, "donor",
                      Plan(poll=0, step_timeout=30), log=lines.append, http=http, sleep=lambda s: chain.mine())
    result = check.run()
    assert result["ok"], "\n".join(lines)
    assert set(result["txids"]) == {"donation", "claim", "proposal", "vote", "news", "explained spend",
                                    "silent spend", "explanation"}
    st = http.get("/api/c/live-check").json()["state"]
    assert st["raised_zat"] == Plan().donation_zat + VOTE_ZAT
    assert st["proposals"][0]["options"][0]["voters"] == 1
    assert rpc.donors["donor"]["balance_zat"] > 0


def test_live_check_reports_a_page_that_lies(node, monkeypatch):
    """If the site stops showing what the chain holds, the check fails instead of passing."""
    chain, rpc, z = node
    http, _ = make_site(chain, z)
    rpc.add_organizer("organizer", WALLET)
    rpc.add_donor("donor", 1 * p.ZAT_PER_ZEC)
    real_history = z.history
    def without_donations(w):
        return [e for e in real_history(w) if not (e.get("memoStr") or "").startswith("ADAL1 D")]

    monkeypatch.setattr(z, "history", without_donations)
    check = LiveCheck("http://testserver", "live-check", z, "organizer", z, "donor",
                      Plan(poll=0, step_timeout=0.2), log=lambda m: None, http=http, sleep=lambda s: chain.mine())
    with pytest.raises(E2EError, match="donation shown"):
        check.run()


def test_fixture_roundtrip(node, tmp_path):
    """A saved fixture recomputes to the same state (the format of tests/fixtures)."""
    import json

    from adal.tally import tally

    chain, rpc, z = node
    http, _ = make_site(chain, z)
    rpc.add_organizer("organizer", WALLET)
    rpc.add_donor("donor", 1 * p.ZAT_PER_ZEC)
    check = LiveCheck("http://testserver", "live-check", z, "organizer", z, "donor",
                      Plan(poll=0, step_timeout=30), log=lambda m: None, http=http, sleep=lambda s: chain.mine())
    path = tmp_path / "live.json"
    check.run(save_fixture=str(path))
    fx = json.loads(path.read_text())
    st = fx["state"]
    again = tally(fx["history"], cid=fx["cid"], tip_height=st["tip_height"], own_addresses=fx["addresses"],
                  balance_zat=st["balance_zat"], enhanced_through=st["tip_height"], synced=True).to_dict()
    for key in ("raised_zat", "spent_zat", "fees_zat", "explained_zat", "unexplained_zat", "hidden_outflow_zat",
                "donations_count", "votes_count", "verified", "warnings"):
        assert again[key] == st[key], key
    assert ORGANIZER_ZAT and fx["history"]


def test_regtest_pay_buttons_use_real_wallets_only_on_regtest(node):
    chain, rpc, z = node
    store = Store(":memory:")
    address = z.onboard(WALLET, UFVK, 3_699_000)
    store.add(Campaign(slug="rt", title="Regtest", ufvk=UFVK, birthday=3_699_000, wallet=WALLET, address=address))
    rpc.add_organizer("organizer", WALLET)
    rpc.add_donor("donor", 1 * p.ZAT_PER_ZEC)
    payers = {"donor": (z, "donor"), "organizer": (z, "organizer")}
    with pytest.raises(ValueError):
        create_app(z, store, network="main", regtest_payers=payers)
    http = TestClient(create_app(z, store, cache_ttl=0, network="regtest", regtest_payers=payers))
    pk = p.b64url_encode(bytes(range(32)))
    req = http.post("/api/c/rt/request", json={"type": "donation", "amount": "0.01", "pk": pk}).json()
    assert 'data-action="demo-pay"' in http.get("/c/rt").text
    r = http.post("/demo/pay/rt", json={"uri": req["uri"], "organizer": False})
    assert r.status_code == 200 and len(r.json()["txid"]) == 64
    chain.mine()
    assert http.get("/api/c/rt").json()["state"]["raised_zat"] == 1_000_000
    # Donor payments may only go to the campaign itself.
    stray = p.payment_uri("u1somebodyelse0000000000000000", 1000, None)
    assert http.post("/demo/pay/rt", json={"uri": stray, "organizer": False}).status_code == 400
    # Organizer actions pay from the campaign wallet.
    claim = p.payment_uri(address, 10_000, p.memo_claim("rt0"))
    assert http.post("/demo/pay/rt", json={"uri": claim, "organizer": True}).status_code == 200
    chain.mine()
    assert http.get("/api/c/rt").json()["campaign"]["verified"] is False  # slug rt0 != rt


def test_regtest_demo_payments_are_capped_and_rate_limited(node):
    chain, rpc, z = node
    store = Store(":memory:")
    address = z.onboard(WALLET, UFVK, 3_699_000)
    store.add(Campaign(slug="rt1", title="Regtest", ufvk=UFVK, birthday=3_699_000, wallet=WALLET, address=address))
    rpc.add_organizer("organizer", WALLET)
    rpc.add_donor("donor", 10 * p.ZAT_PER_ZEC)
    http = TestClient(create_app(z, store, cache_ttl=0, network="regtest",
                                 regtest_payers={"donor": (z, "donor"), "organizer": (z, "organizer")}))
    big = p.payment_uri(address, 5 * p.ZAT_PER_ZEC, None)
    r = http.post("/demo/pay/rt1", json={"uri": big, "organizer": False})
    assert r.status_code == 400 and "capped" in r.json()["detail"]
    small = p.payment_uri(address, 1000, None)
    codes = [http.post("/demo/pay/rt1", json={"uri": small, "organizer": False}).status_code for _ in range(12)]
    assert codes[:9].count(200) == 9 and 429 in codes

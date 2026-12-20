"""The real zecd client against a zecd-compatible RPC server, and the live end-to-end check."""

import pytest
from fastapi.testclient import TestClient
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from adal import protocol as p
from adal.app import create_app, record_peer
from adal.e2e import ORGANIZER_ZAT, VOTE_ZAT, E2EError, LiveCheck, Plan
from adal.fakechain import FakeChain
from adal.fakezecd import FakeZecd, FakeZecdServer
from adal.store import Campaign, Store
from adal.zecd import BackendError, Zecd

UFVK = "uviewdemo1livecheckcampaign"
CID = p.campaign_id(UFVK)
WALLET = f"c-{CID}"
ORG_KEY = "test-organizer-key-0123456789"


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
    payers = {"donor": (z, "donor"), "organizer": {"rt": (z, "organizer")}}
    with pytest.raises(ValueError):
        create_app(z, store, network="main", regtest_payers=payers)
    http = TestClient(create_app(z, store, cache_ttl=0, network="regtest", regtest_payers=payers,
                                 organizer_token=ORG_KEY))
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
    # Organizer actions pay from the campaign wallet, with the demo organizer key.
    claim = p.payment_uri(address, 10_000, p.memo_claim("rt0"))
    assert http.post("/demo/pay/rt", json={"uri": claim, "organizer": True},
                     headers={"X-Adal-Organizer": ORG_KEY}).status_code == 200
    chain.mine()
    assert http.get("/api/c/rt").json()["campaign"]["verified"] is False  # slug rt0 != rt


def _organizer_pay_app(node, slug: str, **kwargs):
    chain, rpc, z = node
    store = Store(":memory:")
    address = z.onboard(WALLET, UFVK, 3_699_000)
    store.add(Campaign(slug=slug, title="Regtest", ufvk=UFVK, birthday=3_699_000, wallet=WALLET, address=address))
    rpc.add_organizer("organizer", WALLET)
    donor_address = rpc.add_donor("donor", 1 * p.ZAT_PER_ZEC)
    chain.receive(WALLET, 50_000_000, None)  # the campaign wallet needs funds to pay organizer actions
    chain.mine()
    app = create_app(z, store, cache_ttl=0, network="regtest",
                     regtest_payers={"donor": (z, "donor"), "organizer": {slug: (z, "organizer")}}, **kwargs)
    return app, address, donor_address


def test_regtest_organizer_pay_needs_the_organizer_key(node):
    app, address, _ = _organizer_pay_app(node, "rk", organizer_token=ORG_KEY)
    http = TestClient(app)
    news = p.payment_uri(address, 10_000, p.memo_news("hello"))
    r = http.post("/demo/pay/rk", json={"uri": news, "organizer": True})
    assert r.status_code == 403 and "organizer key" in r.json()["detail"]
    wrong = http.post("/demo/pay/rk", json={"uri": news, "organizer": True}, headers={"X-Adal-Organizer": "nope"})
    assert wrong.status_code == 403
    ok = http.post("/demo/pay/rk", json={"uri": news, "organizer": True}, headers={"X-Adal-Organizer": ORG_KEY})
    assert ok.status_code == 200 and len(ok.json()["txid"]) == 64
    # Donor payments need no key.
    pk = p.b64url_encode(bytes(range(32)))
    req = http.post("/api/c/rk/request", json={"type": "donation", "amount": "0.01", "pk": pk}).json()
    assert http.post("/demo/pay/rk", json={"uri": req["uri"], "organizer": False}).status_code == 200
    # A built organizer request offers the key field next to the demo button on regtest demos.
    assert "data-organizer-key" in http.post("/c/rk/organizer", data={"action": "news", "text": "hi"}).text


def test_regtest_organizer_pay_must_be_an_organizer_message(node):
    app, address, donor_address = _organizer_pay_app(node, "rm", organizer_token=ORG_KEY)
    http = TestClient(app, headers={"X-Adal-Organizer": ORG_KEY})

    def pay(uri):
        return http.post("/demo/pay/rm", json={"uri": uri, "organizer": True})

    # No memo, or a donor's memo, is not an organizer action.
    assert pay(p.payment_uri(address, 10_000, None)).status_code == 400
    assert pay(p.payment_uri(address, 10_000, p.memo_donation(bytes(32)))).status_code == 400
    # Only a spend note may leave the campaign.
    r = pay(p.payment_uri(donor_address, 10_000, p.memo_news("drain")))
    assert r.status_code == 400 and "spend note" in r.json()["detail"]
    assert pay(p.payment_uri(donor_address, 10_000, None)).status_code == 400
    assert pay(p.payment_uri(donor_address, 10_000, p.memo_spend(None, None, "Firewood"))).status_code == 200


def test_regtest_organizer_pay_without_key_needs_a_direct_loopback_connection(node):
    app, address, _ = _organizer_pay_app(node, "rl")
    body = {"uri": p.payment_uri(address, 10_000, p.memo_news("hello")), "organizer": True}
    # A remote socket, and an app run without record_peer, are refused.
    assert TestClient(app).post("/demo/pay/rl", json=body).status_code == 403
    remote = TestClient(record_peer(app), client=("203.0.113.5", 40000))
    assert remote.post("/demo/pay/rl", json=body).status_code == 403
    # X-Forwarded-For cannot make a remote visitor look local, even behind a proxy that trusts everyone.
    spoof = TestClient(record_peer(ProxyHeadersMiddleware(app, trusted_hosts="*")), client=("203.0.113.5", 40000))
    assert spoof.post("/demo/pay/rl", json=body, headers={"X-Forwarded-For": "127.0.0.1"}).status_code == 403
    # A local reverse proxy connects from loopback too; forwarded requests do not count as local.
    local = TestClient(record_peer(app), client=("127.0.0.1", 40000))
    assert local.post("/demo/pay/rl", json=body, headers={"X-Forwarded-For": "198.51.100.7"}).status_code == 403
    assert local.post("/demo/pay/rl", json=body).status_code == 200


def test_organizer_token_needs_regtest_payers(node):
    _, _, z = node
    with pytest.raises(ValueError):
        create_app(z, Store(":memory:"), network="regtest", organizer_token=ORG_KEY)


def test_regtest_organizer_wallet_pays_only_for_its_own_campaign(node):
    chain, rpc, z = node
    store = Store(":memory:")
    address = z.onboard(WALLET, UFVK, 3_699_000)
    other_ufvk = "uviewdemo1someoneelsescampaign"
    other_wallet = f"c-{p.campaign_id(other_ufvk)}"
    other_address = z.onboard(other_wallet, other_ufvk, 3_699_000)
    store.add(Campaign(slug="regtest", title="Ours", ufvk=UFVK, birthday=3_699_000, wallet=WALLET, address=address))
    store.add(Campaign(slug="other", title="A visitor's", ufvk=other_ufvk, birthday=3_699_000,
                       wallet=other_wallet, address=other_address))
    rpc.add_organizer("organizer", WALLET)  # the spending wallet of the "regtest" campaign only
    rpc.add_donor("donor", 1 * p.ZAT_PER_ZEC)
    chain.receive(WALLET, 50_000_000, None)
    chain.mine()
    app = create_app(z, store, cache_ttl=0, network="regtest", organizer_token=ORG_KEY,
                     regtest_payers={"donor": (z, "donor"), "organizer": {"regtest": (z, "organizer")}})
    http = TestClient(app, headers={"X-Adal-Organizer": ORG_KEY})
    ours_before = len(http.get("/api/c/regtest/history").json())
    others_before = len(http.get("/api/c/other/history").json())

    other = http.post("/demo/pay/other", json={
        "uri": p.payment_uri(other_address, 10_000, p.memo_news("not mine")), "organizer": True})
    assert other.status_code == 400 and other.json()["detail"] == "this campaign has no demo organizer wallet"
    ours = http.post("/demo/pay/regtest", json={
        "uri": p.payment_uri(address, 10_000, p.memo_news("mine")), "organizer": True})
    assert ours.status_code == 200 and len(ours.json()["txid"]) == 64
    chain.mine()
    # The payment came from the "regtest" campaign's own wallet; the other campaign saw nothing.
    assert len(http.get("/api/c/regtest/history").json()) > ours_before
    assert len(http.get("/api/c/other/history").json()) == others_before
    # Donors can still pay any campaign.
    pk = p.b64url_encode(bytes(range(32)))
    req = http.post("/api/c/other/request", json={"type": "donation", "amount": "0.01", "pk": pk}).json()
    assert http.post("/demo/pay/other", json={"uri": req["uri"], "organizer": False}).status_code == 200
    # Only the campaign with a demo wallet shows the organizer Pay button and key field.
    build = {"action": "news", "text": "hi"}
    assert 'data-action="demo-org-pay"' in http.post("/c/regtest/organizer", data=build).text
    page = http.post("/c/other/organizer", data=build).text
    assert 'data-action="demo-org-pay"' not in page and "data-organizer-key" not in page


def test_regtest_payers_need_organizer_wallets_by_slug(node):
    _, _, z = node
    with pytest.raises(ValueError):
        create_app(z, Store(":memory:"), network="regtest",
                   regtest_payers={"donor": (z, "donor"), "organizer": (z, "organizer")})


PROXY = ("10.0.0.2", 40000)  # the reverse proxy's own connection to Adal


def test_proxy_hops_rate_limit_ignores_made_up_leftmost_entries(node):
    app, _, _ = _organizer_pay_app(node, "rp", proxy_hops=1)
    http = TestClient(record_peer(app), client=PROXY)

    def pay(xff: str) -> int:  # an invalid request still counts against the rate limit
        return http.post("/demo/pay/rp", json={"uri": "zcash:bad", "organizer": False},
                         headers={"X-Forwarded-For": xff}).status_code

    # One visitor (198.51.100.7, appended by the proxy) sends a different made-up entry each time.
    assert [pay(f"203.0.113.{i}, 198.51.100.7") for i in range(10)] == [400] * 10
    assert pay("203.0.113.99, 198.51.100.7") == 429
    assert pay("198.51.100.7") == 429
    # Another visitor has a separate bucket.
    assert pay("198.51.100.8") == 400


def test_proxy_hops_counts_from_the_right(node):
    app, _, _ = _organizer_pay_app(node, "r2", proxy_hops=2)
    http = TestClient(record_peer(app), client=PROXY)

    def pay(xff: str) -> int:
        return http.post("/demo/pay/r2", json={"uri": "zcash:bad", "organizer": False},
                         headers={"X-Forwarded-For": xff}).status_code

    # Two proxies: the outer one wrote the visitor (198.51.100.7), the inner one wrote the outer (10.0.0.9).
    assert [pay(f"fake{i}, 198.51.100.7, 10.0.0.9") for i in range(10)] == [400] * 10
    assert pay("fake, 198.51.100.7, 10.0.0.9") == 429
    assert pay("198.51.100.8, 10.0.0.9") == 400


def test_proxy_hops_forwarded_loopback_does_not_unlock_organizer_payments(node):
    app, address, _ = _organizer_pay_app(node, "rf", proxy_hops=1)  # no organizer key configured
    body = {"uri": p.payment_uri(address, 10_000, p.memo_news("hello")), "organizer": True}
    via_proxy = TestClient(record_peer(app), client=PROXY)
    for xff in ("127.0.0.1", "203.0.113.5, 127.0.0.1", "127.0.0.1, 127.0.0.1"):
        assert via_proxy.post("/demo/pay/rf", json=body, headers={"X-Forwarded-For": xff}).status_code == 403
    # Even through a proxy on this machine: a forwarded request is not a local one.
    local_proxy = TestClient(record_peer(app), client=("127.0.0.1", 40000))
    assert local_proxy.post("/demo/pay/rf", json=body, headers={"X-Forwarded-For": "127.0.0.1"}).status_code == 403


def test_proxy_hops_cannot_be_negative(node):
    with pytest.raises(ValueError):
        _organizer_pay_app(node, "rn", proxy_hops=-1)


def test_regtest_demo_payments_are_capped_and_rate_limited(node):
    chain, rpc, z = node
    store = Store(":memory:")
    address = z.onboard(WALLET, UFVK, 3_699_000)
    store.add(Campaign(slug="rt1", title="Regtest", ufvk=UFVK, birthday=3_699_000, wallet=WALLET, address=address))
    rpc.add_organizer("organizer", WALLET)
    rpc.add_donor("donor", 10 * p.ZAT_PER_ZEC)
    http = TestClient(create_app(z, store, cache_ttl=0, network="regtest",
                                 regtest_payers={"donor": (z, "donor"), "organizer": {"rt1": (z, "organizer")}}))
    big = p.payment_uri(address, 5 * p.ZAT_PER_ZEC, None)
    r = http.post("/demo/pay/rt1", json={"uri": big, "organizer": False})
    assert r.status_code == 400 and "capped" in r.json()["detail"]
    small = p.payment_uri(address, 1000, None)
    codes = [http.post("/demo/pay/rt1", json={"uri": small, "organizer": False}).status_code for _ in range(12)]
    assert codes[:9].count(200) == 9 and 429 in codes

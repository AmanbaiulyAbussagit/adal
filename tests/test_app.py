"""Web app: pages, payment requests, organizer tools, onboarding, failures."""

import re

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from adal import protocol as p
from adal.app import create_app
from adal.demo import seed
from adal.fakechain import FakeChain
from adal.store import Store

SLUG = "warm-winter-shelter"


@pytest.fixture
def env():
    chain = FakeChain(start_height=3_700_000)
    store = Store(":memory:")
    seed(chain, store)
    app = create_app(chain, store, demo=True, cache_ttl=0, birthday_window=None)
    return chain, store, TestClient(app)


def campaign(store, slug=SLUG):
    return store.get(slug)


@pytest.mark.parametrize("path", ["/", "/how", "/how?lang=en", "/how?lang=kk", f"/c/{SLUG}", f"/c/{SLUG}/live",
                                  f"/c/{SLUG}/organizer", "/new", "/c/urgent-treatment", f"/c/{SLUG}?lang=en"])
def test_pages_render(env, path):
    _, _, client = env
    r = client.get(path)
    assert r.status_code == 200
    assert "Content-Security-Policy" in r.headers and "script-src 'self'" in r.headers["Content-Security-Policy"]
    assert r.headers["Referrer-Policy"] == "no-referrer"


def test_unknown_campaign_is_404(env):
    _, _, client = env
    assert client.get("/c/nope").status_code == 404
    assert client.get("/api/c/nope").status_code == 404


def test_language_cookie(env):
    _, _, client = env
    r = client.get("/?lang=en")
    assert "Honest fundraising on Zcash" in r.text and r.cookies.get("lang") == "en"
    assert "Honest fundraising on Zcash" in client.get("/").text  # remembered


def test_memo_text_is_escaped(env):
    chain, store, client = env
    c = campaign(store)
    chain.receive(c.wallet, 1000, "<script>alert(1)</script>")
    chain.receive(c.wallet, 1000, p.memo_donation(bytes(32), '"><img src=x onerror=alert(1)>'))
    chain.mine()
    html = client.get(f"/c/{SLUG}/live").text
    assert "<script>alert(1)" not in html and "<img src=x" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_api_state_matches_seed(env):
    _, _, client = env
    data = client.get(f"/api/c/{SLUG}").json()
    st = data["state"]
    assert data["campaign"]["verified"] is True and data["error"] is None
    assert st["raised_zat"] == 195_060_000 and st["spent_zat"] == 132_000_000
    assert st["balance_checked"] and st["hidden_outflow_zat"] == 0
    shady = client.get("/api/c/urgent-treatment").json()["state"]
    assert shady["hidden_outflow_zat"] == 40_010_000 and shady["unexplained_zat"] == 50_000_000


def test_history_endpoint(env):
    _, _, client = env
    rows = client.get(f"/api/c/{SLUG}/history").json()
    assert rows and {"txid", "category", "amountZat"} <= set(rows[0])


def test_donation_request(env):
    _, store, client = env
    pk = p.b64url_encode(bytes(range(32)))
    body = {"type": "donation", "amount": "0.05", "message": "привет", "pk": pk}
    r = client.post(f"/api/c/{SLUG}/request", json=body)
    assert r.status_code == 200
    req = p.parse_payment_uri(r.json()["uri"])
    assert req.address == campaign(store).address and req.amount_zat == 5_000_000
    assert p.parse_memo(req.memo) == p.DonationTag(bytes(range(32)), "привет")


@pytest.mark.parametrize("body", [
    {"type": "donation", "amount": "0", "pk": p.b64url_encode(bytes(32))},
    {"type": "donation", "amount": "abc", "pk": p.b64url_encode(bytes(32))},
    {"type": "donation", "amount": "0.1", "pk": "short"},
    {"type": "donation", "amount": "0.1", "pk": p.b64url_encode(bytes(32)), "message": "я" * 300},
    {"type": "steal", "pk": p.b64url_encode(bytes(32))},
])
def test_bad_donation_requests(env, body):
    _, _, client = env
    assert client.post(f"/api/c/{SLUG}/request", json=body).status_code == 400


def test_vote_request_checks_signature(env):
    _, store, client = env
    sk = Ed25519PrivateKey.generate()
    vote = p.parse_memo(p.sign_vote(sk, campaign(store).cid, 2, 1, 5))
    body = {"type": "vote", "pk": p.b64url_encode(vote.pk), "pid": 2, "choice": 1, "seq": 5,
            "sig": p.b64url_encode(vote.sig)}
    r = client.post(f"/api/c/{SLUG}/request", json=body)
    assert r.status_code == 200 and p.parse_payment_uri(r.json()["uri"]).amount_zat == 10_000
    body["choice"] = 2  # signature no longer matches
    assert client.post(f"/api/c/{SLUG}/request", json=body).status_code == 400
    other = p.parse_memo(p.sign_vote(sk, p.campaign_id("uview1other"), 2, 1, 5))
    body.update(choice=1, sig=p.b64url_encode(other.sig))  # signed for another campaign
    assert client.post(f"/api/c/{SLUG}/request", json=body).status_code == 400


def test_full_flow_donate_vote_spend(env):
    chain, store, client = env
    c = campaign(store)
    sk = Ed25519PrivateKey.generate()
    pk = p.b64url_encode(sk.public_key().public_bytes_raw())
    uri = client.post(f"/api/c/{SLUG}/request", json={"type": "donation", "amount": "1", "pk": pk}).json()["uri"]
    assert client.post(f"/demo/pay/{SLUG}", json={"uri": uri}).status_code == 200
    chain.mine()
    vote = p.parse_memo(p.sign_vote(sk, c.cid, 2, 2, 1))
    uri = client.post(f"/api/c/{SLUG}/request", json={
        "type": "vote", "pk": pk, "pid": 2, "choice": 2, "seq": 1, "sig": p.b64url_encode(vote.sig)}).json()["uri"]
    client.post(f"/demo/pay/{SLUG}", json={"uri": uri})
    chain.mine()
    prop = [pr for pr in client.get(f"/api/c/{SLUG}").json()["state"]["proposals"] if pr["pid"] == 2][0]
    assert prop["voters"] == 1 and prop["options"][1]["weight_zat"] == 100_010_000

    r = client.post(f"/c/{SLUG}/organizer", data={"action": "spend", "recipient": "u1shop" + "5" * 60,
                                                   "amount": "0.5", "text": "Лекарства", "pid": "2"})
    uri = re.search(r'href="(zcash:[^"]+)"', r.text).group(1).replace("&amp;", "&")
    client.post(f"/demo/pay/{SLUG}", json={"uri": uri, "organizer": True})
    chain.mine()
    st = client.get(f"/api/c/{SLUG}").json()["state"]
    assert st["spends"][0]["description"] == "Лекарства" and st["spends"][0]["pid"] == 2
    assert st["balance_checked"] and st["hidden_outflow_zat"] == 0


def test_organizer_actions(env):
    chain, store, client = env
    c = campaign(store)
    r = client.post(f"/c/{SLUG}/organizer", data={"action": "proposal", "question": "Куда?",
                                                  "options": "А\nБ\n\nВ", "hours": "2"})
    memo = re.search(r'class="r-memo">([^<]+)<', r.text).group(1)
    prop = p.parse_memo(memo.replace("&#34;", '"'))
    assert isinstance(prop, p.Proposal) and prop.pid == 3 and prop.options == ("А", "Б", "В")
    assert prop.close_height == chain.height + 2 * 3600 // 25
    assert c.address in r.text  # a self-send to the campaign address
    r = client.post(f"/c/{SLUG}/organizer", data={"action": "claim"})
    assert f"ADAL1 C {SLUG}" in r.text
    r = client.post(f"/c/{SLUG}/organizer", data={"action": "spend", "recipient": "t1" + "A" * 33,
                                                  "amount": "0.1", "text": "x"})
    assert "alert bad" in r.text  # transparent recipients cannot carry a memo
    r = client.post(f"/c/{SLUG}/organizer", data={"action": "explain", "txid": "zz", "text": "x"})
    assert "alert bad" in r.text


def test_create_campaign(env):
    chain, store, client = env
    form = {"title": "Помощь школе в Шымкенте", "goal": "1.5", "ufvk": "uviewdemo1newschool",
            "birthday": str(chain.height - 5), "description": "Новые парты"}
    r = client.post("/new", data=form, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/c/pomosch-shkole-v-shymkente/organizer?new=1"
    c = store.get("pomosch-shkole-v-shymkente")
    assert c.goal_zat == 150_000_000 and c.address.startswith("u1demo")
    assert client.get("/c/pomosch-shkole-v-shymkente").status_code == 200
    again = client.post("/new", data=form)
    assert again.status_code == 400  # the same key twice


@pytest.mark.parametrize("change", [{"title": ""}, {"ufvk": "zxviews1old"}, {"birthday": "abc"},
                                    {"goal": "много"}, {"ufvk": "uview1" + "я"}])
def test_create_campaign_validation(env, change):
    chain, _, client = env
    form = {"title": "Тест", "goal": "1", "ufvk": "uviewdemo1abc", "birthday": str(chain.height)}
    form.update(change)
    assert client.post("/new", data=form).status_code == 400


def test_create_campaign_rate_limit(env):
    chain, _, client = env
    codes = [client.post("/new", data={"title": f"T{i}", "ufvk": f"uviewdemo1k{i}", "birthday": str(chain.height)},
                         follow_redirects=False).status_code for i in range(7)]
    assert codes[:5] == [303] * 5 and codes[5:] == [400, 400]


def test_node_down_keeps_last_state(env):
    chain, store, _ = env
    app = create_app(chain, store, demo=True, cache_ttl=0)
    client = TestClient(app)
    assert "1.9506" in client.get(f"/c/{SLUG}/live").text
    chain.down = True
    r = client.get(f"/c/{SLUG}/live")
    assert r.status_code == 200 and "1.9506" in r.text and "alert warn" in r.text
    assert client.get("/c/urgent-treatment").status_code == 200  # never loaded: page still renders
    assert client.get("/api/c/urgent-treatment").json()["error"] == "node_down_empty"


def test_qr_endpoint(env):
    _, _, client = env
    r = client.get("/qr.svg", params={"d": "zcash:u1abc?amount=1"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml") and b"<svg" in r.content
    assert client.get("/qr.svg", params={"d": "javascript:alert(1)"}).status_code == 400
    assert client.get("/qr.svg", params={"d": "zcash:" + "a" * 3000}).status_code == 400


def test_demo_endpoints_absent_in_production():
    chain = FakeChain()
    client = TestClient(create_app(chain, Store(":memory:"), demo=False))
    assert client.post("/demo/pay/x", json={"uri": "zcash:u1"}).status_code in (404, 405)


def test_english_demo_content_and_default_language():
    chain = FakeChain(start_height=3_700_000)
    store = Store(":memory:")
    seed(chain, store, lang="en")
    client = TestClient(create_app(chain, store, demo=True, cache_ttl=0, birthday_window=None, default_lang="en"))
    html = client.get(f"/c/{SLUG}").text
    assert "Warm winter for the Loyal Friends shelter" in html and "Donate" in html
    assert "What should we buy first?" in html and "Insulation and boards" in client.get(f"/c/{SLUG}/live").text
    assert "Поддержать" in client.get(f"/c/{SLUG}?lang=ru").text  # the visitor's choice still wins


def test_how_page_in_three_languages(env):
    _, _, client = env
    assert "How Adal works" in client.get("/how?lang=en").text
    assert "Adal қалай жұмыс істейді" in client.get("/how?lang=kk").text
    assert "Как работает Adal" in client.get("/how?lang=ru").text


def test_closed_registration_hides_and_refuses_new_campaigns():
    chain = FakeChain(start_height=3_700_000)
    store = Store(":memory:")
    seed(chain, store)
    client = TestClient(create_app(chain, store, cache_ttl=0, birthday_window=None, open_registration=False))
    assert 'href="/new"' not in client.get("/").text
    assert client.get("/new").status_code == 403
    r = client.post("/new", data={"title": "x", "ufvk": "uviewdemo1closed", "birthday": "3699990"})
    assert r.status_code == 403 and len(store.all()) == 2


def test_donation_proof_page(env):
    from adal.demo import _key

    chain, store, client = env
    c = campaign(store)
    sk = _key(1)  # demo donor #1 gave 0.5 ZEC with a tagged memo
    st = client.get(f"/api/c/{SLUG}").json()["state"]
    pk = p.b64url_encode(sk.public_key().public_bytes_raw())
    d = next(x for x in st["donations"] if x["pk"] == pk and x["kind"] == "donation")
    good = p.make_proof(sk, c.cid, d["txid"], d["zat"])
    r = client.get("/proof", params={"t": good})
    assert r.status_code == 200 and "alert ok" in r.text and d["txid"] in r.text
    assert client.get("/api/proof", params={"t": good}).json()["status"] == "ok"
    # Someone else's key cannot claim this donation; a changed amount breaks the signature.
    thief = p.make_proof(Ed25519PrivateKey.generate(), c.cid, d["txid"], d["zat"])
    assert client.get("/api/proof", params={"t": thief}).json()["status"] == "not_found"
    parts = good.split(".")
    parts[3] = str(d["zat"] + 1)
    assert client.get("/api/proof", params={"t": ".".join(parts)}).json()["status"] == "bad_sig"
    assert client.get("/api/proof", params={"t": "hello"}).json()["status"] == "bad"
    other = p.make_proof(sk, "0123456789abcdef", d["txid"], d["zat"])
    assert client.get("/api/proof", params={"t": other}).json()["status"] == "unknown_campaign"
    # A fresh donation is pending until mined.
    txid = chain.receive(c.wallet, 777, p.memo_donation(sk.public_key().public_bytes_raw(), ""))
    pending = p.make_proof(sk, c.cid, txid, 777)
    assert client.get("/api/proof", params={"t": pending}).json()["status"] == "pending"
    chain.mine()
    assert client.get("/api/proof", params={"t": pending}).json()["status"] == "ok"
    assert client.get("/proof").status_code == 200  # empty form


def test_hidden_attribute_beats_component_styles():
    """Badges set display:inline-block; without this rule "your gift" showed on every donation."""
    from pathlib import Path

    css = (Path(__file__).parent.parent / "adal" / "static" / "style.css").read_text()
    assert "[hidden] { display: none !important; }" in css


def test_testnet_banner_and_block_time():
    chain = FakeChain(start_height=3_700_000)
    store = Store(":memory:")
    seed(chain, store)
    client = TestClient(create_app(chain, store, cache_ttl=0, birthday_window=None, network="test", block_seconds=75))
    html = client.get(f"/c/{SLUG}?lang=en").text
    assert "Zcash testnet: the coins have no value" in html
    assert client.get("/healthz").json()["network"] == "test"


def test_interface_is_english_unless_the_visitor_picks_another_language(env):
    _, _, client = env
    assert '<html lang="en">' in client.get("/").text
    assert '<html lang="kk">' in client.get("/?lang=kk").text
    assert '<html lang="kk">' in client.get("/").text  # the choice is remembered


def test_fund_journey_separates_chain_facts_from_the_organizers_word(env):
    _, _, client = env
    html = client.get("/c/urgent-treatment/live?lang=en").text
    # The unexplained spend: payment and block are on chain, the missing explanation is the organizer's part.
    spend = html[html.index('data-panel="spends"'):html.index('data-panel="donations"')]
    assert 'class="j-step done chain"' in spend and "Paid from the campaign wallet" in spend
    assert 'class="j-step bad org"' in spend and "No explanation published" in spend
    # A donation's path uses only what the chain shows.
    donations = html[html.index('data-panel="donations"'):html.index('data-panel="news"')]
    assert "Sent to the campaign wallet" in donations and not re.search(r'class="j-step \w+ org"', donations)
    honest = client.get(f"/c/{SLUG}/live?lang=en").text
    assert "Receipt fingerprint published" in honest and "Explanation published later, in block" in honest

"""Public report: the ledger balances, CSV is safe for spreadsheets, the feed is valid Atom."""

import csv
import io
import xml.etree.ElementTree as ET

import pytest
from fastapi.testclient import TestClient

from adal import protocol as p
from adal import report
from adal.app import create_app
from adal.demo import seed
from adal.fakechain import FakeChain
from adal.i18n import Texts
from adal.store import Store

SLUG = "warm-winter-shelter"


@pytest.fixture
def env():
    chain = FakeChain(start_height=3_700_000)
    store = Store(":memory:")
    seed(chain, store)
    app = create_app(chain, store, demo=True, cache_ttl=0, birthday_window=None)
    return chain, store, TestClient(app)


def state(client, slug=SLUG):
    return client.get(f"/api/c/{slug}").json()["state"]


@pytest.mark.parametrize("slug", [SLUG, "urgent-treatment"])
def test_ledger_balances_to_the_expected_balance(env, slug):
    chain, store, client = env
    from adal.tally import tally

    c = store.get(slug)
    st = tally(chain.history(c.wallet), cid=c.cid, tip_height=chain.height, own_addresses=[c.address],
               balance_zat=chain.balance_zat(c.wallet), enhanced_through=chain.height)
    rows = [r for r in report.ledger(st) if r.status != "pending"]
    assert sum(r.signed_zat for r in rows) == st.expected_balance_zat
    assert sum(r.zat for r in rows if r.kind == "fee") == st.fees_zat
    assert [r.height for r in rows] == sorted(r.height for r in rows)


def test_csv_is_a_complete_safe_ledger(env):
    chain, store, client = env
    c = store.get(SLUG)
    chain.receive(c.wallet, 5000, p.memo_donation(bytes(32), "=HYPERLINK(\"http://evil\")"))
    chain.mine()
    r = client.get(f"/c/{SLUG}/report.csv")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    text = r.content.decode("utf-8")
    assert text.startswith("﻿")
    rows = list(csv.DictReader(io.StringIO(text.lstrip("﻿"))))
    assert set(rows[0]) == set(report.CSV_COLUMNS)
    total = sum(int(x["amount_zat"]) for x in rows if x["status"] != "pending")
    assert total == state(client)["expected_balance_zat"]
    evil = [x for x in rows if "HYPERLINK" in x["text"]]
    assert evil and evil[0]["text"].startswith("'=")  # not a formula in Excel or LibreOffice
    assert any(x["kind"] == "spend" and x["status"] == "explained" for x in rows)
    assert any(x["kind"] == "vote" for x in rows) and any(x["kind"] == "fee" for x in rows)


@pytest.mark.parametrize("lang", ["ru", "en", "kk"])
def test_report_page_renders(env, lang):
    _, store, client = env
    r = client.get(f"/c/{SLUG}/report?lang={lang}")
    assert r.status_code == 200
    t = Texts(lang)
    assert t.report_income in r.text and t.report_spending in r.text and t.report_decisions in r.text
    assert store.get(SLUG).ufvk in r.text and "data-action=\"print\"" in r.text
    assert client.get("/c/urgent-treatment/report").status_code == 200


def test_report_escapes_memo_text(env):
    chain, store, client = env
    c = store.get(SLUG)
    chain.receive(c.wallet, 1000, p.memo_donation(bytes(32), "<script>alert(1)</script>"))
    chain.mine()
    html = client.get(f"/c/{SLUG}/report").text
    assert "<script>alert(1)" not in html and "&lt;script&gt;" in html


def test_feed_is_valid_atom(env):
    _, _, client = env
    r = client.get(f"/c/{SLUG}/feed.xml?lang=en")
    assert r.status_code == 200 and "atom+xml" in r.headers["content-type"]
    root = ET.fromstring(r.content)
    ns = {"a": "http://www.w3.org/2005/Atom"}
    entries = root.findall("a:entry", ns)
    assert entries and all(e.find("a:id", ns).text.startswith("urn:adal:") for e in entries)
    titles = [e.find("a:title", ns).text for e in entries]
    assert any(x.startswith("Spent ") for x in titles) and any(x.startswith("Vote #") for x in titles)
    ids = [e.find("a:id", ns).text for e in entries]
    assert len(ids) == len(set(ids))


def test_report_links_on_campaign_page(env):
    _, _, client = env
    html = client.get(f"/c/{SLUG}").text
    assert f"/c/{SLUG}/report" in html and f"/c/{SLUG}/feed.xml" in html
    assert client.get("/c/nope/report.csv").status_code == 404


def test_feed_survives_a_hostile_host_header(env):
    _, _, client = env
    r = client.get(f"/c/{SLUG}/feed.xml", headers={"host": 'evil.example"><x a="'})
    ET.fromstring(r.content)  # still well-formed XML: the URL is escaped as an attribute
    assert b'"><x a="' not in r.content

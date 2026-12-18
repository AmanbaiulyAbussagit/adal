"""Negative cases for the payment subset, verification and optional fiat display."""
from decimal import Decimal
from unittest.mock import Mock

import httpx
import pytest

from adal import protocol as p
from adal import rates
from adal.app import fmt_kzt
from adal.verification import compare, snapshot
from adal.zecd import BackendError, Zecd
from tests.test_app import SLUG

pytest_plugins = ["tests.test_app"]


@pytest.mark.parametrize('query', [
    'amount=1&amount=2', 'amount=1%30', '%61mount=1', 'amount.1=1', 'amount=0',
    'amount=1&memo=YQ&memo=Yg', 'memo=_w', 'amount=1&req-secret=x',
    'amount=1&address.1=u1demo', 'amount=1&', 'amount= 1', 'amount=1#fragment',
])
def test_reject_ambiguous_or_unsupported_uri(query):
    with pytest.raises(p.ProtocolError):
        p.parse_payment_uri('zcash:u1' + 'a' * 60 + '?' + query)


def test_bad_address_and_transparent_memo():
    with pytest.raises(p.ProtocolError):
        p.payment_uri('X' * 24, 10, 'test')
    with pytest.raises(p.ProtocolError):
        p.parse_payment_uri('zcash:tmEZhbWHTpdKMw5it8YDspUXSMGQyFwovpU?amount=1&memo=YQ')


@pytest.mark.parametrize('network', ['main', 'test', 'unknown', None])
def test_send_refuses_non_regtest_before_broadcast(network):
    z = Mock()
    z.network.return_value = network
    with pytest.raises(BackendError):
        Zecd.send(z, None, 'address', '1')
    z.call.assert_not_called()


def test_missing_network_is_not_mainnet():
    z = Mock()
    z.call.return_value = {}
    assert Zecd.network(z) == 'unknown'


def test_proposal_without_height_is_recoverable(env, monkeypatch):
    chain, _, client = env
    chain.down = True
    monkeypatch.setattr(chain, 'chain_tip', lambda: None)
    r = client.post(f'/c/{SLUG}/organizer', data={'action': 'proposal', 'question': 'Pick?', 'options': 'a\nb'})
    assert r.status_code == 200 and 'alert bad' in r.text and 'data-qr=' not in r.text


def test_full_state_and_campaign_binding(env):
    chain, store, client = env
    c = store.get(SLUG)
    st = snapshot(chain, c.wallet, c.cid, [c.address])
    remote = client.get(f'/api/c/{SLUG}').json()
    assert remote['network'] == 'simulation'
    remote['network'] = 'regtest'  # synthetic verifier fixture, not a network test

    def result():
        return compare(st, remote, ufvk=c.ufvk, address=c.address, network='regtest', slug=SLUG)[0]

    assert result() == 0
    s = remote['state']
    for target, field in [(s, 'balance_zat'), (s['proposals'][0], 'question'),
                          (s['proposals'][0]['options'][0], 'text'), (s['spends'][0], 'receipt'),
                          (s['spends'][0], 'description'), (s, 'donations'), (s, 'warnings'),
                          (remote['campaign'], 'address'), (remote, 'network')]:
        old = target[field]
        target[field] = 'modified'
        assert result() == 3, field
        target[field] = old
    s['tip_height'] += 1
    assert result() == 4
    s['tip_height'] -= 1
    s['synced'] = False
    assert result() == 4
    assert compare(st, None, ufvk=c.ufvk, address=c.address, network='regtest', slug=SLUG)[0] == 4


def test_wallet_moves_during_scan(env, monkeypatch):
    chain, store, _ = env
    c = store.get(SLUG)
    original = chain.history

    def moving(wallet):
        chain.mine()
        return original(wallet)

    monkeypatch.setattr(chain, 'history', moving)
    st = snapshot(chain, c.wallet, c.cid, [c.address])
    assert not st.synced and not st.balance_checked


@pytest.mark.parametrize('raw', ['NaN', 'Infinity', '-3', '0', '1e9999', None, {}, True])
def test_invalid_rate_is_hidden(raw):
    assert rates.valid_rate(raw) is None
    assert not fmt_kzt(1, Decimal('NaN'))


def test_quote_uses_provider_time_and_expires(monkeypatch):
    now = 2_000_000_000
    clock = Mock(return_value=now)
    monkeypatch.setattr(rates.time, 'time', clock)
    ok = httpx.Response(200, json={'zcash': {'kzt': 300000, 'last_updated_at': now - 10}},
                        request=httpx.Request('GET', rates.URL))
    monkeypatch.setattr(rates.httpx, 'get', Mock(side_effect=[ok, httpx.ReadTimeout('offline'), ok]))
    r = rates.Rates(ttl=0)
    assert r.kzt_per_zec() == 300000
    assert r.kzt_per_zec() == 300000
    clock.return_value = now + rates.MAX_AGE
    assert r.kzt_per_zec() is None

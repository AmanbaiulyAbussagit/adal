"""Campaign accounting and voting rules, driven through the simulated chain."""

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from adal import protocol as p
from adal.fakechain import FakeChain
from adal.tally import (
    W_BALANCE_ABOVE,
    W_DUPLICATE_PROPOSAL,
    W_HIDDEN_OUTFLOW,
    W_INVALID_VOTES,
    W_MEMOS_LOADING,
    W_SPOOFED,
    W_UNEXPLAINED,
    tally,
)

UFVK = "uviewdemo1testcampaign"
CID = p.campaign_id(UFVK)
ZEC = p.ZAT_PER_ZEC
VENDOR = "u1vendor" + "0" * 60


def key(n: int) -> Ed25519PrivateKey:
    return Ed25519PrivateKey.from_private_bytes(bytes([n]) * 32)


def pk(n: int) -> bytes:
    return key(n).public_key().public_bytes_raw()


@pytest.fixture
def chain():
    c = FakeChain(start_height=1000)
    c.create_wallet("w", UFVK, 990)
    c.new_address("w")
    return c


def state(chain):
    return tally(
        chain.history("w"),
        cid=CID,
        tip_height=chain.height,
        own_addresses=chain.wallets["w"].addresses,
        balance_zat=chain.balance_zat("w"),
        enhanced_through=chain.height,
    )


def test_donations_tagged_and_anonymous(chain):
    chain.receive("w", ZEC, p.memo_donation(pk(1), "держитесь"))
    chain.receive("w", ZEC // 2)  # no memo: anonymous
    chain.receive("w", ZEC // 4, "просто текст")
    chain.mine()
    st = state(chain)
    assert st.raised_zat == ZEC + ZEC // 2 + ZEC // 4
    assert (st.donations_count, st.anonymous_count, st.donor_keys) == (3, 2, 1)
    assert st.donations[-1].message == "держитесь" and st.donations[-1].fp == p.pk_fingerprint(pk(1))
    assert st.donations[0].message == "просто текст"
    assert st.balance_checked and st.hidden_outflow_zat == 0 and not st.warnings


def test_pending_payments_are_shown_but_not_counted(chain):
    chain.receive("w", ZEC)
    st = state(chain)
    assert st.raised_zat == 0 and st.pending_in_zat == ZEC and st.donations[0].pending
    assert not st.balance_checked  # never compare balances while anything is unmined


def test_self_send_is_not_a_spend_or_donation(chain):
    chain.receive("w", ZEC)
    chain.self_send("w", 1000, p.memo_claim("shelter"))
    chain.mine()
    st = state(chain)
    assert st.raised_zat == ZEC and st.spent_zat == 0 and st.fees_zat == chain.fee_zat
    assert st.is_verified("shelter") and not st.is_verified("other")
    # The 1000-zat note is dust: zecd leaves it out of the balance, and so does the check.
    assert st.dust_zat == 1000 and st.expected_balance_zat - st.dust_zat == st.balance_zat
    assert st.balance_checked and not st.warnings


def test_dust_donation_cannot_fake_a_hidden_outflow(chain):
    """Found on a real regtest chain: zecd omits notes worth <= 5000 zat from its balance.

    Without accounting for that, anyone could send an honest campaign 1 zatoshi and make the page
    accuse the organizer of a hidden withdrawal.
    """
    chain.receive("w", ZEC)
    chain.receive("w", 1, "griefing")
    chain.receive("w", 5_000, p.memo_donation(bytes(32), "tiny but honest"))
    chain.receive("w", 5_001)
    chain.mine()
    st = state(chain)
    assert st.raised_zat == ZEC + 1 + 5_000 + 5_001 and st.dust_zat == 5_001
    assert st.balance_checked and st.hidden_outflow_zat == 0 and not st.warnings


def test_hidden_outflow_still_caught_next_to_dust(chain):
    chain.receive("w", ZEC)
    chain.receive("w", 2_000)
    chain.mine()
    chain.hidden_spend("w", 30_000_000)
    chain.mine()
    st = state(chain)
    assert st.hidden_outflow_zat == 30_000_000 + chain.fee_zat and "hidden_outflow" in st.warnings


def test_organizer_messages_from_outside_are_ignored(chain):
    # A donor cannot publish proposals, claims or spend notes for the organizer.
    chain.receive("w", 1000, p.memo_claim("shelter"))
    chain.receive("w", 1000, p.memo_proposal(1, 2000, "Fake?", ["yes", "no"]))
    chain.receive("w", 1000, p.memo_news("Fake news"))
    chain.mine()
    st = state(chain)
    assert not st.verified and not st.proposals and not st.news
    assert st.counters["spoofed"] == 3 and W_SPOOFED in st.warnings
    assert st.raised_zat == 3000  # the money still counts as donations


def test_explained_and_unexplained_spends(chain):
    chain.receive("w", 2 * ZEC)
    chain.mine()
    chain.spend("w", VENDOR, ZEC // 2, p.memo_spend(None, "ab" * 32, "Корм 200 кг"))
    chain.spend("w", VENDOR, ZEC // 4, "без объяснений")
    chain.spend("w", VENDOR, ZEC // 8, None)
    chain.mine()
    st = state(chain)
    assert st.spent_zat == ZEC // 2 + ZEC // 4 + ZEC // 8
    assert st.explained_zat == ZEC // 2
    assert st.unexplained_zat == ZEC // 4 + ZEC // 8
    assert W_UNEXPLAINED in st.warnings
    assert st.fees_zat == 3 * chain.fee_zat
    assert st.balance_zat == st.expected_balance_zat


def test_late_explanation(chain):
    chain.receive("w", ZEC)
    chain.mine()
    txid = chain.spend("w", VENDOR, ZEC // 2, None)
    chain.mine()
    assert state(chain).unexplained_zat == ZEC // 2
    chain.self_send("w", 1000, p.memo_explain(txid, None, None, "Оплата ветклинике"))
    chain.mine()
    st = state(chain)
    assert st.unexplained_zat == 0 and st.explained_zat == ZEC // 2
    assert st.spends[0].explained_later == chain.height


def test_explanation_from_outside_is_ignored(chain):
    chain.receive("w", ZEC)
    chain.mine()
    txid = chain.spend("w", VENDOR, ZEC // 2, None)
    chain.receive("w", 1000, p.memo_explain(txid, None, None, "fake excuse"))
    chain.mine()
    assert state(chain).unexplained_zat == ZEC // 2


def test_hidden_outflow_detected_from_balance(chain):
    chain.receive("w", ZEC)
    chain.mine()
    chain.hidden_spend("w", ZEC // 3)
    st = state(chain)
    assert st.hidden_outflow_zat == ZEC // 3 + chain.fee_zat
    assert W_HIDDEN_OUTFLOW in st.warnings


def test_balance_above_history(chain):
    chain.receive("w", ZEC)
    chain.mine()
    chain.wallets["w"].balance_zat += 5  # e.g. funds received before the birthday
    assert W_BALANCE_ABOVE in state(chain).warnings


def open_proposal(chain, pid=1, close=1100, options=("Корм", "Лекарства", "Ремонт")):
    chain.self_send("w", 1000, p.memo_proposal(pid, close, "На что потратить?", list(options)))
    chain.mine()


def test_weighted_vote(chain):
    chain.receive("w", 3 * ZEC, p.memo_donation(pk(1)))
    chain.receive("w", 1 * ZEC, p.memo_donation(pk(2)))
    chain.receive("w", 1 * ZEC, p.memo_donation(pk(3)))
    chain.mine()
    open_proposal(chain)
    chain.receive("w", 10_000, p.sign_vote(key(1), CID, 1, 2, 1))
    chain.receive("w", 10_000, p.sign_vote(key(2), CID, 1, 1, 1))
    chain.receive("w", 10_000, p.sign_vote(key(3), CID, 1, 1, 1))
    chain.mine()
    prop = state(chain).proposals[0]
    assert prop.status == "open" and prop.voters == 3
    assert prop.options[1].weight_zat == 3 * ZEC + 10_000  # the vote payment counts as a donation too
    assert prop.options[0].weight_zat == 2 * ZEC + 20_000
    assert prop.leader == 2
    assert prop.eligible_zat == 5 * ZEC + 30_000


def test_vote_change_and_replay(chain):
    chain.receive("w", ZEC, p.memo_donation(pk(1)))
    chain.mine()
    open_proposal(chain)
    first = p.sign_vote(key(1), CID, 1, 1, 1)
    chain.receive("w", 10_000, first)
    chain.receive("w", 10_000, p.sign_vote(key(1), CID, 1, 3, 2))  # changed mind
    chain.mine()
    chain.receive("w", 10_000, first)  # somebody replays the old vote
    chain.mine()
    prop = state(chain).proposals[0]
    assert prop.voters == 1 and prop.options[2].voters == 1 and prop.options[0].voters == 0


def test_forged_and_cross_campaign_votes(chain):
    chain.receive("w", ZEC, p.memo_donation(pk(1)))
    chain.mine()
    open_proposal(chain)
    vote = p.parse_memo(p.sign_vote(key(1), CID, 1, 1, 1))
    forged = p.memo_vote(1, 2, 1, vote.pk, vote.sig)  # choice changed by an attacker
    other_campaign = p.sign_vote(key(1), p.campaign_id("uview1other"), 1, 2, 1)
    chain.receive("w", 10_000, forged)
    chain.receive("w", 10_000, other_campaign)
    chain.mine()
    st = state(chain)
    assert st.proposals[0].voters == 0
    assert st.counters["invalid_votes"] == 2 and W_INVALID_VOTES in st.warnings


def test_vote_after_close_and_before_open(chain):
    chain.receive("w", ZEC, p.memo_donation(pk(1)))
    chain.receive("w", 10_000, p.sign_vote(key(2), CID, 1, 1, 1))  # before the proposal exists
    chain.mine()
    open_proposal(chain, close=chain.height + 2)
    chain.mine(3)
    chain.receive("w", 10_000, p.sign_vote(key(1), CID, 1, 1, 1))  # too late
    chain.mine()
    prop = state(chain).proposals[0]
    assert prop.status == "closed" and prop.voters == 0 and prop.rejected_votes == 2


def test_weight_snapshot_at_close(chain):
    chain.receive("w", ZEC, p.memo_donation(pk(1)))
    chain.mine()
    open_proposal(chain, close=chain.height + 3)
    chain.receive("w", 10_000, p.sign_vote(key(1), CID, 1, 1, 1))
    chain.mine(5)
    chain.receive("w", 5 * ZEC, p.memo_donation(pk(1)))  # donated after the close
    chain.mine()
    prop = state(chain).proposals[0]
    assert prop.options[0].weight_zat == ZEC + 10_000


def test_choice_out_of_range_and_unknown_proposal(chain):
    chain.receive("w", ZEC, p.memo_donation(pk(1)))
    chain.mine()
    open_proposal(chain, options=("a", "b"))
    chain.receive("w", 10_000, p.sign_vote(key(1), CID, 1, 3, 1))
    chain.receive("w", 10_000, p.sign_vote(key(1), CID, 9, 1, 1))
    chain.mine()
    st = state(chain)
    assert st.proposals[0].voters == 0 and st.proposals[0].rejected_votes == 1


def test_duplicate_proposal_id_first_wins(chain):
    open_proposal(chain, options=("a", "b"))
    open_proposal(chain, options=("x", "y"))
    st = state(chain)
    assert [o.text for o in st.proposals[0].options] == ["a", "b"]
    assert W_DUPLICATE_PROPOSAL in st.warnings


def test_pending_vote_not_counted(chain):
    chain.receive("w", ZEC, p.memo_donation(pk(1)))
    chain.mine()
    open_proposal(chain)
    chain.receive("w", 10_000, p.sign_vote(key(1), CID, 1, 1, 1))
    prop = state(chain).proposals[0]
    assert prop.voters == 0 and prop.pending_votes == 1


def test_spends_linked_to_proposal(chain):
    chain.receive("w", ZEC)
    chain.mine()
    open_proposal(chain)
    chain.spend("w", VENDOR, ZEC // 4, p.memo_spend(1, None, "Корм"))
    chain.mine()
    assert state(chain).proposals[0].spent_zat == ZEC // 4


def test_memo_not_yet_loaded(chain):
    chain.receive("w", ZEC)
    chain.mine()
    chain.spend("w", VENDOR, ZEC // 2, None)
    chain.mine()
    st = tally(chain.history("w"), cid=CID, tip_height=chain.height,
               balance_zat=chain.balance_zat("w"), enhanced_through=chain.height - 1)
    spend = st.spends[0]
    assert spend.explained is None  # not flagged before the memo can be known
    assert W_MEMOS_LOADING in st.warnings and W_UNEXPLAINED not in st.warnings
    assert not st.balance_checked


def test_tally_is_deterministic(chain):
    chain.receive("w", ZEC, p.memo_donation(pk(1)))
    chain.mine()
    open_proposal(chain)
    chain.receive("w", 10_000, p.sign_vote(key(1), CID, 1, 1, 1))
    chain.mine()
    assert state(chain).to_dict() == state(chain).to_dict()

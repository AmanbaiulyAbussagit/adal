"""Compute the public state of a campaign from its wallet history.

`tally()` is a pure function: the same history always gives the same state.
The web app, the CLI verifier and the tests all call it, and anyone can
reimplement it from docs/protocol.md.

Input entries have the shape of zecd's `z_listtransactions` (and of the
`listtransactions` superset fields). Amounts are integer zatoshi.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from decimal import Decimal
from typing import Any
from collections.abc import Iterable

from . import protocol as p

# Warning codes shown on the campaign page (texts live in i18n.py).
W_SYNCING = "syncing"
W_MEMOS_LOADING = "memos_loading"
W_HIDDEN_OUTFLOW = "hidden_outflow"
# zecd (like librustzcash) leaves notes worth no more than the ZIP 317 marginal fee out of its
# balances: spending one costs more than it is worth, so coin selection never picks it. Such
# "dust" stays in the wallet unspent; the balance check must not read it as a hidden outflow.
# Measured on zecd 0.11.0-rc1 regtest: a 5000-zatoshi note is left out, a 5001-zatoshi note is not.
DUST_MAX_ZAT = 5_000
W_BALANCE_ABOVE = "balance_above_history"
W_UNEXPLAINED = "unexplained_spends"
W_SPOOFED = "spoofed_messages"
W_INVALID_VOTES = "invalid_votes"
W_DUPLICATE_PROPOSAL = "duplicate_proposal"


def to_zat(value: Any) -> int:
    """ZEC amount (Decimal, str, int or float from JSON) to zatoshi."""
    if isinstance(value, float):
        value = repr(value)
    return int((Decimal(str(value)) * p.ZAT_PER_ZEC).to_integral_value())


@dataclass
class Output:
    """One wallet history entry: an output we received or a payment we sent."""

    txid: str
    incoming: bool
    zat: int
    address: str | None
    memo: str | None
    memo_pending: bool
    height: int | None
    time: int
    blockindex: int
    index: int
    fee_zat: int
    pool: str | None


def normalize(entries: Iterable[dict], enhanced_through: int | None = None) -> list[Output]:
    """zecd history entries to Outputs. Drops expired sends."""
    out: list[Output] = []
    for e in entries:
        if e.get("status") == "expired" or e.get("abandoned"):
            continue
        category = e.get("category")
        if category not in ("receive", "send"):
            continue
        zat = e.get("amountZat")
        zat = abs(int(zat)) if zat is not None else abs(to_zat(e.get("amount", 0)))
        fee = e.get("feeZat")
        if fee is None and e.get("fee") is not None:
            fee = to_zat(e["fee"])
        height = e.get("blockheight")
        height = int(height) if height is not None else None
        memo = p.decode_memo(e.get("memo"), e.get("memoStr"))
        complete = height is not None and enhanced_through is not None and height <= enhanced_through
        out.append(
            Output(
                txid=str(e["txid"]),
                incoming=category == "receive",
                zat=zat,
                address=e.get("address"),
                memo=memo,
                memo_pending=memo is None and not complete,
                height=height,
                time=int(e.get("blocktime") or e.get("time") or 0),
                blockindex=int(e.get("blockindex") or 0),
                index=int(e.get("outindex", e.get("vout", 0)) or 0),
                fee_zat=abs(int(fee or 0)),
                pool=e.get("pool"),
            )
        )
    return out


@dataclass
class Tx:
    txid: str
    height: int | None
    time: int
    blockindex: int
    ins: list[Output] = field(default_factory=list)
    outs: list[Output] = field(default_factory=list)

    @property
    def authored(self) -> bool:
        """True when the transaction spent this wallet's notes.

        Only such transactions list send entries, and only the holder of the
        spending key can create them.
        """
        return bool(self.outs)

    @property
    def fee_zat(self) -> int:
        return max((o.fee_zat for o in self.outs), default=0)

    @property
    def pending(self) -> bool:
        return self.height is None

    def sort_key(self) -> tuple:
        if self.height is None:
            return (1, 0, 0, self.time, self.txid)
        return (0, self.height, self.blockindex, 0, self.txid)


def group(outputs: list[Output]) -> list[Tx]:
    txs: dict[str, Tx] = {}
    for o in outputs:
        tx = txs.get(o.txid)
        if tx is None:
            tx = txs[o.txid] = Tx(o.txid, o.height, o.time, o.blockindex)
        (tx.ins if o.incoming else tx.outs).append(o)
    for tx in txs.values():
        tx.ins.sort(key=lambda o: o.index)
        tx.outs.sort(key=lambda o: o.index)
    return sorted(txs.values(), key=Tx.sort_key)


def split_authored(tx: Tx, own: set[str]) -> tuple[list[Output], list[Output]]:
    """Outputs of an authored tx: (to ourselves, to other people).

    A self-send shows up twice in zecd history: as a send entry and as a
    receive entry. Receive entries of an authored transaction are always our
    own outputs; we pair each with its send twin so it is not counted as a
    spend. A send to one of our known addresses is also ours.
    """
    receives = list(tx.ins)
    selfs: list[Output] = []
    externals: list[Output] = []
    for o in tx.outs:
        twin = next((r for r in receives if r.zat == o.zat and r.memo == o.memo), None)
        if twin is not None:
            receives.remove(twin)
            selfs.append(twin)
        elif o.address and o.address in own:
            selfs.append(o)
        else:
            externals.append(o)
    selfs.extend(receives)
    return selfs, externals


# ---------------------------------------------------------------------------
# Views
# ---------------------------------------------------------------------------


@dataclass
class DonationView:
    txid: str
    height: int | None
    time: int
    zat: int
    kind: str  # "donation" | "vote"
    pk: str | None  # base64url voting key, if the donor tagged one
    fp: str | None  # short fingerprint of the key
    message: str | None
    pending: bool
    memo_pending: bool
    note: str | None = None  # "spoofed", "invalid_vote", "invalid_memo"


@dataclass
class SpendView:
    txid: str
    height: int | None
    time: int
    zat: int
    fee_zat: int
    recipient: str | None
    explained: bool | None  # None while the memo is still loading
    pid: int | None
    receipt: str | None
    description: str | None
    memo: str | None  # raw memo text of an unexplained spend
    pending: bool
    explained_later: int | None = None  # height of a later "E" explanation


@dataclass
class OptionView:
    n: int
    text: str
    weight_zat: int = 0
    voters: int = 0


@dataclass
class ProposalView:
    pid: int
    txid: str
    height: int | None
    time: int
    close_height: int
    question: str
    options: list[OptionView]
    status: str  # "pending" | "open" | "closed"
    voters: int = 0
    weight_zat: int = 0
    eligible_zat: int = 0
    pending_votes: int = 0
    rejected_votes: int = 0
    leader: int | None = None
    spent_zat: int = 0
    blocks_left: int = 0


@dataclass
class NewsView:
    txid: str
    height: int | None
    time: int
    text: str
    pending: bool


@dataclass
class OrganizerTxView:
    """A transaction the campaign wallet authored: what it carried and what it cost."""

    txid: str
    height: int | None
    time: int
    fee_zat: int
    pending: bool
    kinds: list[str] = field(default_factory=list)  # claim, news, proposal, explain, spend, ...


@dataclass
class State:
    cid: str
    tip_height: int | None
    synced: bool
    raised_zat: int = 0
    pending_in_zat: int = 0
    donations_count: int = 0
    votes_count: int = 0
    anonymous_count: int = 0
    donor_keys: int = 0
    spent_zat: int = 0
    explained_zat: int = 0
    unexplained_zat: int = 0
    fees_zat: int = 0
    expected_balance_zat: int = 0
    balance_zat: int | None = None
    hidden_outflow_zat: int = 0
    dust_zat: int = 0  # notes too small to spend, which the wallet balance leaves out
    balance_checked: bool = False
    verified: dict[str, dict] = field(default_factory=dict)
    donations: list[DonationView] = field(default_factory=list)
    spends: list[SpendView] = field(default_factory=list)
    proposals: list[ProposalView] = field(default_factory=list)
    news: list[NewsView] = field(default_factory=list)
    organizer_txs: list[OrganizerTxView] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    counters: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)

    def is_verified(self, slug: str) -> bool:
        return slug in self.verified

    @property
    def explained_share(self) -> float | None:
        if self.spent_zat == 0:
            return None
        return self.explained_zat / self.spent_zat


@dataclass
class _VoteCandidate:
    vote: p.Vote
    height: int | None
    order: tuple
    txid: str


_KIND_NAMES = {p.Claim: "claim", p.News: "news", p.Proposal: "proposal", p.Explain: "explain",
               p.SpendNote: "spend_note"}


def tally(
    entries: Iterable[dict],
    *,
    cid: str,
    tip_height: int | None,
    own_addresses: Iterable[str] = (),
    balance_zat: int | None = None,
    enhanced_through: int | None = None,
    synced: bool = True,
) -> State:
    """Rebuild the campaign state from scratch."""
    outputs = normalize(entries, enhanced_through)
    txs = group(outputs)
    own = set(own_addresses)
    st = State(cid=cid, tip_height=tip_height, synced=synced)
    counters = {"spoofed": 0, "invalid_votes": 0, "duplicate_proposals": 0, "invalid_memos": 0}

    credits: list[tuple[bytes, int, int]] = []  # (pk, zat, height) of mined donations
    candidates: list[_VoteCandidate] = []
    proposals: dict[int, ProposalView] = {}
    explanations: dict[str, tuple[p.Explain, int | None]] = {}
    any_pending = False
    any_memo_pending = False

    for tx in txs:
        any_pending |= tx.pending
        if tx.authored:
            selfs, externals = split_authored(tx, own)
            if not tx.pending:
                st.fees_zat += tx.fee_zat
            otx = OrganizerTxView(tx.txid, tx.height, tx.time, tx.fee_zat, tx.pending)
            st.organizer_txs.append(otx)
            for o in selfs:
                any_memo_pending |= o.memo_pending
                if not tx.pending and o.zat <= DUST_MAX_ZAT:
                    st.dust_zat += o.zat
                msg = p.parse_memo(o.memo)
                otx.kinds.append(_KIND_NAMES.get(type(msg), "self"))
                if isinstance(msg, p.Claim):
                    st.verified.setdefault(msg.slug, {"txid": tx.txid, "height": tx.height})
                elif isinstance(msg, p.News):
                    st.news.append(NewsView(tx.txid, tx.height, tx.time, msg.text, tx.pending))
                elif isinstance(msg, p.Explain):
                    if not tx.pending:
                        explanations.setdefault(msg.txid, (msg, tx.height))
                elif isinstance(msg, p.Proposal):
                    if msg.pid in proposals:
                        counters["duplicate_proposals"] += 1
                        continue
                    proposals[msg.pid] = ProposalView(
                        pid=msg.pid,
                        txid=tx.txid,
                        height=tx.height,
                        time=tx.time,
                        close_height=msg.close_height,
                        question=msg.question,
                        options=[OptionView(i + 1, t) for i, t in enumerate(msg.options)],
                        status="pending" if tx.pending else "open",
                    )
            for o in externals:
                any_memo_pending |= o.memo_pending
                otx.kinds.append("spend")
                msg = p.parse_memo(o.memo)
                note = msg if isinstance(msg, p.SpendNote) else None
                explained: bool | None = note is not None
                if note is None and o.memo_pending:
                    explained = None
                view = SpendView(
                    txid=tx.txid,
                    height=tx.height,
                    time=tx.time,
                    zat=o.zat,
                    fee_zat=tx.fee_zat,
                    recipient=o.address,
                    explained=explained,
                    pid=note.pid if note else None,
                    receipt=note.receipt if note else None,
                    description=note.description if note else None,
                    memo=None if note else o.memo,
                    pending=tx.pending,
                )
                st.spends.append(view)
                if not tx.pending:
                    st.spent_zat += o.zat
                    if explained:
                        st.explained_zat += o.zat
                    elif explained is False:
                        st.unexplained_zat += o.zat
            continue

        # Incoming transaction from somebody else: donations and votes.
        for o in tx.ins:
            any_memo_pending |= o.memo_pending
            msg = p.parse_memo(o.memo)
            view = DonationView(
                txid=tx.txid,
                height=tx.height,
                time=tx.time,
                zat=o.zat,
                kind="donation",
                pk=None,
                fp=None,
                message=None,
                pending=tx.pending,
                memo_pending=o.memo_pending,
            )
            credited: bytes | None = None
            if isinstance(msg, p.DonationTag):
                credited = msg.pk
                view.message = msg.message or None
            elif isinstance(msg, p.Vote):
                if p.verify_vote(cid, msg):
                    credited = msg.pk
                    view.kind = "vote"
                    candidates.append(
                        _VoteCandidate(msg, tx.height, tx.sort_key() + (o.index,), tx.txid)
                    )
                else:
                    view.note = "invalid_vote"
                    counters["invalid_votes"] += 1
            elif isinstance(msg, p.ORGANIZER_TYPES):
                # Somebody tried to speak for the organizer from outside the wallet.
                view.note = "spoofed"
                counters["spoofed"] += 1
            elif isinstance(msg, p.Invalid):
                view.note = "invalid_memo"
                counters["invalid_memos"] += 1
            elif msg is None and o.memo:
                view.message = p.clean_text(o.memo)[:300] or None
            if credited is not None:
                view.pk = p.b64url_encode(credited)
                view.fp = p.pk_fingerprint(credited)
            st.donations.append(view)
            if tx.pending:
                st.pending_in_zat += o.zat
                continue
            st.raised_zat += o.zat
            if o.zat <= DUST_MAX_ZAT:
                st.dust_zat += o.zat
            if view.kind == "vote":
                st.votes_count += 1
            else:
                st.donations_count += 1
            if credited is None:
                st.anonymous_count += 1
            else:
                credits.append((credited, o.zat, tx.height))

    st.donor_keys = len({pk for pk, _, _ in credits})

    # Late explanations ("E" memos) for spends that carried no Adal memo.
    for s in st.spends:
        found = explanations.get(s.txid)
        if found is None or s.explained or s.pending:
            continue
        note, height = found
        if s.explained is False:
            st.unexplained_zat -= s.zat
        st.explained_zat += s.zat
        s.explained, s.pid, s.receipt, s.description = True, note.pid, note.receipt, note.description
        s.explained_later = height

    # Votes: for each proposal, each key's vote with the highest seq counts,
    # weighted by everything that key donated up to the close height.
    for prop in proposals.values():
        if prop.status == "pending":
            continue
        if tip_height is not None and tip_height >= prop.close_height:
            prop.status = "closed"
        else:
            prop.blocks_left = max(0, prop.close_height - (tip_height or 0))
        best: dict[bytes, _VoteCandidate] = {}
        for c in candidates:
            if c.vote.pid != prop.pid:
                continue
            if c.height is None:
                prop.pending_votes += 1
                continue
            if c.height < prop.height or c.height > prop.close_height:
                prop.rejected_votes += 1
                continue
            if c.vote.choice > len(prop.options):
                prop.rejected_votes += 1
                continue
            current = best.get(c.vote.pk)
            if current is None or c.vote.seq > current.vote.seq:
                best[c.vote.pk] = c
        horizon = prop.close_height if tip_height is None else min(prop.close_height, tip_height)
        weights: dict[bytes, int] = {}
        for pk, zat, h in credits:
            if h <= prop.close_height:
                weights[pk] = weights.get(pk, 0) + zat
        prop.eligible_zat = sum(z for _, z, h in credits if h <= horizon)
        for pk, c in best.items():
            w = weights.get(pk, 0)
            option = prop.options[c.vote.choice - 1]
            option.weight_zat += w
            option.voters += 1
            prop.weight_zat += w
            prop.voters += 1
        if prop.voters:
            top = max(prop.options, key=lambda o: o.weight_zat)
            ties = [o for o in prop.options if o.weight_zat == top.weight_zat]
            prop.leader = top.n if len(ties) == 1 else None
        prop.spent_zat = sum(s.zat for s in st.spends if s.pid == prop.pid and not s.pending)

    st.proposals = sorted(proposals.values(), key=lambda x: x.pid)

    # Money that left the wallet without a readable output (for example a
    # send built without an outgoing viewing key) still lowers the balance.
    st.expected_balance_zat = st.raised_zat - st.spent_zat - st.fees_zat
    st.balance_zat = balance_zat
    if balance_zat is not None and synced and not any_pending and not any_memo_pending:
        st.balance_checked = True
        diff = st.expected_balance_zat - st.dust_zat - balance_zat
        if diff > 0:
            st.hidden_outflow_zat = diff
            st.warnings.append(W_HIDDEN_OUTFLOW)
        elif diff < 0:
            st.warnings.append(W_BALANCE_ABOVE)

    if not synced:
        st.warnings.insert(0, W_SYNCING)
    if any_memo_pending:
        st.warnings.append(W_MEMOS_LOADING)
    if any(s.explained is False for s in st.spends):
        st.warnings.append(W_UNEXPLAINED)
    if counters["spoofed"]:
        st.warnings.append(W_SPOOFED)
    if counters["invalid_votes"]:
        st.warnings.append(W_INVALID_VOTES)
    if counters["duplicate_proposals"]:
        st.warnings.append(W_DUPLICATE_PROPOSAL)
    st.counters = counters

    st.donations.reverse()  # newest first
    st.spends.reverse()
    st.news.reverse()
    return st

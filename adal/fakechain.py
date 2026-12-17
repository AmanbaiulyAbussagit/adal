"""An in-memory stand-in for zecd and the Zcash chain.

It answers the same calls as `adal.zecd.Zecd` and returns history entries
in zecd's `z_listtransactions` shape, so the app and `tally()` run exactly
as they do against mainnet. It powers the offline demo (`adal demo`) and the
test suite. It is not a blockchain: it only simulates what a watch-only
wallet would report.
"""

from __future__ import annotations

import hashlib
import itertools
import threading
import time
from dataclasses import dataclass, field

from . import protocol as p

DEFAULT_FEE_ZAT = 10_000  # ZIP 317: 2 logical actions x 5000 zat
DUST_MAX_ZAT = 5_000  # like zecd, notes worth no more than the marginal fee are left out of balances


@dataclass
class _Wallet:
    name: str
    ufvk: str
    birthday: int
    entries: list[dict] = field(default_factory=list)
    addresses: list[str] = field(default_factory=list)
    balance_zat: int = 0


class FakeChain:
    def __init__(self, start_height: int = 3_690_000, fee_zat: int = DEFAULT_FEE_ZAT):
        self.height = start_height
        self.fee_zat = fee_zat
        self.wallets: dict[str, _Wallet] = {}
        self._lock = threading.RLock()
        self._txn = itertools.count(1)
        self._miner: threading.Thread | None = None
        self.down = False  # simulate an unreachable node

    # -- the zecd-like interface ---------------------------------------------

    def _wallet(self, name: str) -> _Wallet:
        from .zecd import BackendError

        if self.down:
            raise BackendError("zecd unreachable: simulated outage")
        try:
            return self.wallets[name]
        except KeyError:
            raise BackendError(f"Requested wallet does not exist or is not loaded: {name}", -18) from None

    def history(self, wallet: str) -> list[dict]:
        with self._lock:
            return [dict(e) for e in self._wallet(wallet).entries]

    def balance_zat(self, wallet: str) -> int:
        with self._lock:
            return self._wallet(wallet).balance_zat

    def sync(self, wallet: str) -> dict:
        with self._lock:
            self._wallet(wallet)
            return {
                "height": self.height,
                "chain_tip": self.height,
                "synced": True,
                "pending_enhancements": 0,
                "enhanced_through": self.height,
                "imported": True,
            }

    def chain_tip(self) -> int:
        return self.height

    def new_address(self, wallet: str) -> str:
        with self._lock:
            w = self._wallet(wallet)
            digest = hashlib.sha256(f"{w.ufvk}/{len(w.addresses)}".encode()).hexdigest()
            address = "u1demo" + digest[:64]
            w.addresses.append(address)
            return address

    def create_wallet(self, name: str, ufvk: str, birthday: int) -> None:
        from .zecd import BackendError

        with self._lock:
            if name in self.wallets:
                raise BackendError(f"Wallet {name} is already loaded", -4)
            if not ufvk.startswith(("uview1", "uviewtest1", "uviewregtest1", "uviewdemo1")):
                raise BackendError("Invalid viewing key for this network", -8)
            self.wallets[name] = _Wallet(name, ufvk, birthday)

    def onboard(self, name: str, ufvk: str, birthday: int) -> str:
        from .zecd import BackendError

        try:
            self.create_wallet(name, ufvk, birthday)
        except BackendError as exc:
            if "already" not in str(exc).lower():
                raise
        return self.new_address(name)

    def list_wallets(self) -> list[str]:
        return list(self.wallets)

    def validate_address(self, address: str) -> dict:
        return {"isvalid": address.startswith(("u1", "zs1", "t1"))}

    # -- simulated payments --------------------------------------------------

    def _txid(self) -> str:
        return hashlib.sha256(f"tx{next(self._txn)}{time.time_ns()}".encode()).hexdigest()

    def _entry(self, txid: str, category: str, zat: int, address: str, memo: str | None, index: int) -> dict:
        e = {
            "txid": txid,
            "status": "waiting",
            "confirmations": 0,
            "time": int(time.time()),
            "walletconflicts": [],
            "pool": "orchard",
            "category": category,
            "amount": None,
            "amountZat": zat if category == "receive" else -zat,
            "address": address,
            "outindex": index,
            "change": False,
            "outgoing": category == "send",
        }
        e["amount"] = float(e["amountZat"]) / p.ZAT_PER_ZEC
        if memo:
            e["memo"] = memo.encode("utf-8").hex()
            e["memoStr"] = memo
        return e

    def receive(self, wallet: str, zat: int, memo: str | None = None) -> str:
        """Somebody pays the campaign."""
        with self._lock:
            w = self._wallet(wallet)
            txid = self._txid()
            address = w.addresses[0] if w.addresses else self.new_address(wallet)
            w.entries.append(self._entry(txid, "receive", zat, address, memo, 0))
            if zat > DUST_MAX_ZAT:
                w.balance_zat += zat
            return txid

    def self_send(self, wallet: str, zat: int, memo: str | None) -> str:
        """The organizer pays the campaign address from the campaign wallet."""
        with self._lock:
            w = self._wallet(wallet)
            txid = self._txid()
            address = w.addresses[0] if w.addresses else self.new_address(wallet)
            send = self._entry(txid, "send", zat, address, memo, 0)
            send["fee"], send["feeZat"] = -self.fee_zat / p.ZAT_PER_ZEC, -self.fee_zat
            w.entries.append(send)
            w.entries.append(self._entry(txid, "receive", zat, address, memo, 0))
            w.balance_zat -= self.fee_zat + (zat if zat <= DUST_MAX_ZAT else 0)
            return txid

    def spend(self, wallet: str, to_address: str, zat: int, memo: str | None) -> str:
        """The organizer pays somebody else from the campaign wallet."""
        with self._lock:
            w = self._wallet(wallet)
            txid = self._txid()
            send = self._entry(txid, "send", zat, to_address, memo, 0)
            send["fee"], send["feeZat"] = -self.fee_zat / p.ZAT_PER_ZEC, -self.fee_zat
            w.entries.append(send)
            w.balance_zat -= zat + self.fee_zat
            return txid

    def hidden_spend(self, wallet: str, zat: int) -> None:
        """A send whose outputs the viewing key cannot read (built without OVK).

        The wallet only sees its notes disappear: no history entry, lower balance.
        """
        with self._lock:
            w = self._wallet(wallet)
            w.balance_zat -= zat + self.fee_zat

    def pay_uri(self, wallet: str, uri: str, *, organizer: bool = False) -> str:
        """Simulate a wallet paying a ZIP 321 request."""
        req = p.parse_payment_uri(uri)
        with self._lock:
            w = self._wallet(wallet)
            zat = req.amount_zat or 1
            if organizer:
                if req.address in w.addresses:
                    return self.self_send(wallet, zat, req.memo)
                return self.spend(wallet, req.address, zat, req.memo)
            if req.address not in w.addresses:
                raise ValueError("this request does not pay the campaign wallet")
            return self.receive(wallet, zat, req.memo)

    # -- blocks --------------------------------------------------------------

    def mine(self, blocks: int = 1) -> int:
        """Mine pending transactions into the next block."""
        with self._lock:
            for _ in range(blocks):
                self.height += 1
                now = int(time.time())
                index_by_tx: dict[str, int] = {}
                for w in self.wallets.values():
                    for e in w.entries:
                        if e["status"] != "waiting":
                            continue
                        idx = index_by_tx.setdefault(e["txid"], len(index_by_tx) + 1)
                        e.update(
                            status="mined",
                            blockheight=self.height,
                            blockindex=idx,
                            blocktime=now,
                            blockhash=hashlib.sha256(f"block{self.height}".encode()).hexdigest(),
                        )
                for w in self.wallets.values():
                    for e in w.entries:
                        if e.get("blockheight"):
                            e["confirmations"] = self.height - e["blockheight"] + 1
            return self.height

    def start_miner(self, every_seconds: float) -> None:
        def run() -> None:
            while True:
                time.sleep(every_seconds)
                self.mine()

        if self._miner is None:
            self._miner = threading.Thread(target=run, name="fake-miner", daemon=True)
            self._miner.start()

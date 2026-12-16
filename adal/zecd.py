"""Minimal JSON-RPC client for zecd (https://zecd.org).

Adal only needs a watch-only view of each campaign wallet. On a public
server, zecd should hold viewing keys only: it can then derive addresses and
read history, but it cannot move funds.
"""

from __future__ import annotations

import itertools
import json
from decimal import Decimal
from typing import Any

import httpx

from .tally import to_zat


class BackendError(RuntimeError):
    """The wallet backend is unreachable or refused a call."""

    def __init__(self, message: str, code: int | None = None):
        super().__init__(message)
        self.code = code


class Zecd:
    """zecd JSON-RPC over HTTP. Wallets are addressed as /wallet/<name>."""

    def __init__(
        self,
        url: str = "http://127.0.0.1:8232",
        user: str | None = None,
        password: str | None = None,
        timeout: float = 20.0,
    ):
        self.url = url.rstrip("/")
        auth = (user, password or "") if user else None
        self._client = httpx.Client(auth=auth, timeout=timeout)
        self._ids = itertools.count(1)

    def call(self, method: str, params: list | tuple = (), wallet: str | None = None) -> Any:
        path = f"/wallet/{wallet}" if wallet else "/"
        body = {"jsonrpc": "1.0", "id": next(self._ids), "method": method, "params": list(params)}
        try:
            r = self._client.post(self.url + path, json=body)
        except httpx.HTTPError as exc:
            raise BackendError(f"zecd unreachable: {exc.__class__.__name__}") from exc
        if r.status_code == 401:
            raise BackendError("zecd refused the RPC credentials", 401)
        try:
            data = json.loads(r.content, parse_float=Decimal)
        except ValueError as exc:
            raise BackendError(f"zecd answered HTTP {r.status_code} without JSON") from exc
        err = data.get("error")
        if err:
            raise BackendError(str(err.get("message", err)), err.get("code"))
        return data.get("result")

    # -- reads ---------------------------------------------------------------

    def history(self, wallet: str) -> list[dict]:
        """Every history entry of the wallet, oldest first."""
        return self.call("z_listtransactions", [1_000_000, 0], wallet=wallet)

    def balance_zat(self, wallet: str) -> int:
        """Total balance, including amounts not yet spendable."""
        mine = self.call("getbalances", wallet=wallet)["mine"]
        return sum(to_zat(mine.get(k, 0)) for k in ("trusted", "untrusted_pending", "immature"))

    def sync(self, wallet: str) -> dict:
        """Sync state without waiting (waitforsync with a 1 ms timeout)."""
        st = self.call("waitforsync", [1], wallet=wallet)
        return {
            "height": st.get("height"),
            "chain_tip": st.get("chain_tip"),
            "synced": bool(st.get("synced")),
            "pending_enhancements": st.get("pending_enhancements", 0),
            "enhanced_through": st.get("enhanced_through"),
            "imported": st.get("imported", True),
        }

    def chain_tip(self) -> int | None:
        """Chain tip as seen by the default wallet's upstream."""
        info = self.call("getblockchaininfo")
        return info.get("headers") or info.get("blocks")

    def wallet_info(self, wallet: str) -> dict:
        return self.call("getwalletinfo", wallet=wallet)

    def new_address(self, wallet: str) -> str:
        return self.call("getnewaddress", wallet=wallet)

    def validate_address(self, address: str) -> dict:
        return self.call("validateaddress", [address])

    # -- campaign onboarding (zecd fleet) ------------------------------------

    def create_wallet(self, name: str, ufvk: str, birthday: int) -> None:
        """Add a watch-only wallet at runtime ([fleet] enabled = true)."""
        self.call(
            "createwallet",
            [name, True, False, None, False, False, None, None, {"ufvk": ufvk, "birthday": birthday}],
        )

    def list_wallets(self) -> list[str]:
        return self.call("listwallets")

    # -- organizer CLI (needs a spending wallet, never on the public server) --

    def send(self, wallet: str | None, address: str, amount: str, memo: str | None = None) -> str:
        memo_hex = memo.encode("utf-8").hex() if memo else None
        params: list = [address, amount, "", "", False, False, None, "", False, None, False]
        if memo_hex:
            params.append(memo_hex)
        return self.call("sendtoaddress", params, wallet=wallet)

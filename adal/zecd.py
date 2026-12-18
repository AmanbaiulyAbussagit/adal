"""Minimal JSON-RPC client for zecd (https://zecd.org).

Adal only needs a watch-only view of each campaign wallet. On a public
server, zecd should hold viewing keys only: it can then derive addresses and
read history, but it cannot move funds.
"""

from __future__ import annotations

import itertools
import json
import time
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

    def call(self, method: str, params: list | tuple = (), wallet: str | None = None,
             timeout: float | None = None) -> Any:
        path = f"/wallet/{wallet}" if wallet else "/"
        body = {"jsonrpc": "1.0", "id": next(self._ids), "method": method, "params": list(params)}
        try:
            if timeout is None:
                r = self._client.post(self.url + path, json=body)
            else:
                r = self._client.post(self.url + path, json=body, timeout=timeout)
        except httpx.HTTPError as exc:
            raise BackendError(f"zecd unreachable: {exc.__class__.__name__}") from exc
        if r.status_code == 401:
            raise BackendError("zecd refused the RPC credentials", 401)
        try:
            data = json.loads(r.content, parse_float=Decimal)
        except ValueError as exc:
            raise BackendError(f"zecd answered HTTP {r.status_code} without JSON") from exc
        if not isinstance(data, dict):
            raise BackendError("invalid RPC response")
        err = data.get("error")
        if err:
            raise BackendError(str(err.get("message", err)), err.get("code"))
        if not r.is_success or "result" not in data:
            raise BackendError("incomplete RPC response")
        return data["result"]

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
        """Chain tip as seen by the default wallet, else by any loaded wallet."""
        try:
            info = self.call("getblockchaininfo")
        except BackendError as exc:
            if exc.code != -18:  # -18: no default wallet (fleet-only daemon)
                raise
            wallets = self.list_wallets()
            if not wallets:
                return None
            info = self.call("getblockchaininfo", wallet=wallets[0])
        return info.get("headers") or info.get("blocks")

    def network(self) -> str:
        """"main", "test" or "regtest", as the node reports it."""
        try:
            info = self.call("getblockchaininfo")
        except BackendError as exc:
            if exc.code != -18:
                raise
            wallets = self.list_wallets()
            if not wallets:
                return "unknown"
            info = self.call("getblockchaininfo", wallet=wallets[0])
        chain = info.get("chain") if isinstance(info, dict) else None
        return chain if chain in ("main", "test", "regtest") else "unknown"

    def wallet_info(self, wallet: str) -> dict:
        return self.call("getwalletinfo", wallet=wallet)

    def new_address(self, wallet: str) -> str:
        return self.call("getnewaddress", wallet=wallet)

    def validate_address(self, address: str) -> dict:
        try:
            return self.call("validateaddress", [address])
        except BackendError as exc:
            if exc.code != -18:
                raise
            wallets = self.list_wallets()
            if not wallets:
                raise BackendError("no wallet available for validation") from exc
            return self.call("validateaddress", [address], wallet=wallets[0])

    # -- campaign onboarding (zecd fleet) ------------------------------------

    def create_wallet(self, name: str, ufvk: str, birthday: int) -> None:
        """Add a watch-only wallet at runtime ([fleet] enabled = true)."""
        self.call(
            "createwallet",
            [name, True, False, None, False, False, None, None, {"ufvk": ufvk, "birthday": birthday}],
        )

    def list_wallets(self) -> list[str]:
        return self.call("listwallets")

    def onboard(self, name: str, ufvk: str, birthday: int, timeout: float = 45.0) -> str:
        """Add a campaign's watch-only wallet and return its first address.

        A fleet wallet is served at once but imported on the shard's next pass;
        before that, getnewaddress fails with -4. Wait for `imported`.
        """
        try:
            self.create_wallet(name, ufvk, birthday)
        except BackendError as exc:
            if "already" not in str(exc).lower():
                raise
        deadline = time.monotonic() + timeout
        while True:
            st = self.call("waitforsync", [1000], wallet=name)
            if st.get("import_error"):
                raise BackendError(f"zecd could not import the viewing key: {st['import_error']}")
            if st.get("imported", True):
                try:
                    return self.new_address(name)
                except BackendError as exc:
                    if exc.code != -4 or time.monotonic() > deadline:
                        raise
            if time.monotonic() > deadline:
                raise BackendError("zecd did not import the viewing key in time; try again in a minute")
            time.sleep(0.5)

    # -- organizer CLI (needs a spending wallet, never on the public server) --

    def send(self, wallet: str | None, address: str, amount: str, memo: str | None = None) -> str:
        """sendtoaddress: builds, proves and broadcasts, so it can take a while."""
        memo_hex = memo.encode("utf-8").hex() if memo else None
        if self.network() != "regtest":
            raise BackendError("Adal sends only on regtest")
        if self.validate_address(address).get("isvalid") is not True:
            raise BackendError("invalid address for this network")
        params: list = [address, amount, "", "", False, False, None, "", False, None, False]
        if memo_hex:
            params.append(memo_hex)
        return self.call("sendtoaddress", params, wallet=wallet, timeout=180.0)

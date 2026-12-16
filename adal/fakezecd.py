"""A zecd-compatible JSON-RPC server on top of FakeChain.

It speaks the subset of zecd's RPC that Adal uses, with zecd's wallet routing
(`POST /` for the default wallet, `POST /wallet/<name>`), so the real
`adal.zecd.Zecd` client, `adal serve` and `adal e2e` run end to end with no
node and no real ZEC. Used by the test suite and by `adal fakezecd`.

Wallets come in three kinds:

* fleet wallets: FakeChain's watch-only campaign wallets (`createwallet`);
* organizer wallets: spending wallets for a campaign; their history is the
  campaign's history and their sends become self-sends or spends;
* donor wallets: spending wallets outside the campaign; their sends to a
  campaign address arrive there as incoming payments.
"""

from __future__ import annotations

import hashlib
import json
import threading
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import unquote

from . import protocol as p
from .fakechain import FakeChain
from .zecd import BackendError


class RpcError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


def _zec(zat: int) -> Decimal:
    return Decimal(zat) / p.ZAT_PER_ZEC


class _Encoder(json.JSONEncoder):
    def default(self, o: Any) -> Any:
        if isinstance(o, Decimal):
            return float(o)
        return super().default(o)


class FakeZecd:
    """The RPC dispatcher. Thread-safe through FakeChain's lock."""

    def __init__(self, chain: FakeChain, *, default_wallet: str | None = None, import_polls: int = 0):
        self.chain = chain
        self.default_wallet = default_wallet
        self.import_polls = import_polls  # waitforsync polls before a new fleet wallet is imported
        self.organizers: dict[str, str] = {}  # spending wallet -> campaign (fleet) wallet
        self.donors: dict[str, dict] = {}  # spending wallet -> {"address", "balance_zat"}
        self._importing: dict[str, int] = {}

    # -- setup ---------------------------------------------------------------

    def add_organizer(self, name: str, campaign_wallet: str) -> None:
        self.organizers[name] = campaign_wallet

    def add_donor(self, name: str, balance_zat: int) -> str:
        address = "u1demodonor" + hashlib.sha256(name.encode()).hexdigest()[:59]
        self.donors[name] = {"address": address, "balance_zat": balance_zat}
        return address

    # -- dispatch ------------------------------------------------------------

    def handle(self, wallet: str | None, method: str, params: list) -> Any:
        fn = getattr(self, "rpc_" + method, None)
        if fn is None:
            raise RpcError(-32601, f"Method not found: {method}")
        try:
            return fn(wallet, params)
        except BackendError as exc:
            raise RpcError(exc.code or -1, str(exc)) from exc

    def _resolve(self, wallet: str | None) -> tuple[str, str]:
        """(kind, name) of the addressed wallet; kind is organizer, donor or fleet."""
        name = wallet or self.default_wallet
        if name is None:
            raise RpcError(-18, "Requested wallet does not exist or is not loaded: (default)")
        if name in self.organizers:
            return "organizer", name
        if name in self.donors:
            return "donor", name
        if name in self.chain.wallets:
            return "fleet", name
        raise RpcError(-18, f"Requested wallet does not exist or is not loaded: {name}")

    def _view(self, wallet: str | None) -> str | None:
        """The FakeChain wallet whose history this wallet reports (None for donors)."""
        kind, name = self._resolve(wallet)
        if kind == "organizer":
            return self.organizers[name]
        return name if kind == "fleet" else None

    # -- chain ---------------------------------------------------------------

    def rpc_getblockchaininfo(self, wallet, params):
        self._resolve(wallet)
        h = self.chain.height
        return {"chain": "main", "blocks": h, "headers": h, "bestblockhash": "00" * 32}

    def rpc_getblockcount(self, wallet, params):
        self._resolve(wallet)
        return self.chain.height

    def rpc_waitforsync(self, wallet, params):
        view = self._view(wallet)
        h = self.chain.height
        imported = True
        if view is not None and self._importing.get(view, 0) > 0:
            self._importing[view] -= 1
            imported = False
        return {
            "height": h,
            "chain_tip": h,
            "synced": True,
            "pending_enhancements": 0,
            "enhanced_through": h,
            "imported": imported,
        }

    # -- wallets -------------------------------------------------------------

    def rpc_listwallets(self, wallet, params):
        return list(self.organizers) + list(self.donors) + list(self.chain.wallets)

    def rpc_createwallet(self, wallet, params):
        name = params[0]
        options = params[8] if len(params) > 8 and isinstance(params[8], dict) else {}
        if "ufvk" not in options:
            raise RpcError(-8, "fleet wallets are created from a viewing key (options.ufvk)")
        self.chain.create_wallet(name, options["ufvk"], int(options.get("birthday") or 1))
        if self.import_polls:
            self._importing[name] = self.import_polls
        return {"name": name, "warning": ""}

    def rpc_getwalletinfo(self, wallet, params):
        kind, name = self._resolve(wallet)
        return {"walletname": name, "private_keys_enabled": kind != "fleet"}

    def rpc_getnewaddress(self, wallet, params):
        kind, name = self._resolve(wallet)
        if kind == "donor":
            return self.donors[name]["address"]
        view = self._view(wallet)
        if self._importing.get(view, 0) > 0:
            raise RpcError(-4, "Error: Private keys are disabled for this wallet")
        with self.chain._lock:
            w = self.chain.wallets[view]
            if w.addresses and kind == "organizer":
                return w.addresses[0]
        return self.chain.new_address(view)

    def rpc_validateaddress(self, wallet, params):
        address = params[0] if params else ""
        return {"isvalid": bool(p._ADDRESS_RE.match(address or "")), "address": address}

    # -- history and balance -------------------------------------------------

    def rpc_z_listtransactions(self, wallet, params):
        count = int(params[0]) if len(params) > 0 else 10
        skip = int(params[1]) if len(params) > 1 else 0
        if count < 0 or skip < 0:
            raise RpcError(-8, "Negative count or from")
        view = self._view(wallet)
        entries = self.chain.history(view) if view else []
        end = len(entries) - skip
        if end <= 0:
            return []
        return entries[max(0, end - count):end]

    def rpc_getbalances(self, wallet, params):
        kind, name = self._resolve(wallet)
        if kind == "donor":
            zat = self.donors[name]["balance_zat"]
        else:
            zat = self.chain.balance_zat(self._view(wallet))
        return {
            "mine": {"trusted": _zec(zat), "untrusted_pending": _zec(0), "immature": _zec(0), "coinbase": _zec(0)},
            "lastprocessedblock": {"height": self.chain.height, "hash": "00" * 32},
        }

    # -- sending -------------------------------------------------------------

    def rpc_sendtoaddress(self, wallet, params):
        kind, name = self._resolve(wallet)
        if kind == "fleet":
            raise RpcError(-4, "Error: Private keys are disabled for this wallet")
        address = params[0]
        try:
            zat = p.parse_zec(str(params[1]))
        except p.ProtocolError as exc:
            raise RpcError(-3, f"Invalid amount: {exc}") from exc
        if zat <= 0:
            raise RpcError(-3, "Invalid amount for send")
        memo = None
        if len(params) > 11 and params[11]:
            try:
                memo = bytes.fromhex(params[11]).decode("utf-8")
            except ValueError as exc:
                raise RpcError(-8, "Invalid parameter, expected memo data in hexadecimal format.") from exc
        fee = self.chain.fee_zat
        with self.chain._lock:
            if kind == "donor":
                donor = self.donors[name]
                if donor["balance_zat"] < zat + fee:
                    raise RpcError(-6, f"Insufficient funds: {donor['balance_zat']} zatoshis spendable, "
                                       f"{zat + fee} required (including fee)")
                donor["balance_zat"] -= zat + fee
                for w in self.chain.wallets.values():
                    if address in w.addresses:
                        return self.chain.receive(w.name, zat, memo)
                return self.chain._txid()
            campaign = self.organizers[name]
            w = self.chain.wallets[campaign]
            if w.balance_zat < zat + fee:
                raise RpcError(-6, f"Insufficient funds: {w.balance_zat} zatoshis spendable, "
                                   f"{zat + fee} required (including fee)")
            if address in w.addresses:
                return self.chain.self_send(campaign, zat, memo)
            txid = self.chain.spend(campaign, address, zat, memo)
            for donor in self.donors.values():
                if donor["address"] == address:
                    donor["balance_zat"] += zat
            return txid


class _Handler(BaseHTTPRequestHandler):
    server: "FakeZecdServer"

    def log_message(self, format: str, *args: Any) -> None:  # quiet
        pass

    def do_POST(self) -> None:  # noqa: N802
        srv = self.server
        if srv.auth and self.headers.get("Authorization") != srv.auth:
            self.send_response(401)
            self.end_headers()
            return
        wallet = None
        path = self.path.split("?", 1)[0]
        if path.startswith("/wallet/"):
            wallet = unquote(path[len("/wallet/"):].strip("/")) or None
        elif path not in ("", "/"):
            self.send_response(404)
            self.end_headers()
            return
        length = int(self.headers.get("Content-Length") or 0)
        try:
            req = json.loads(self.rfile.read(length) or b"{}")
            method, params, rid = req.get("method", ""), req.get("params") or [], req.get("id")
        except ValueError:
            self._reply(500, {"result": None, "error": {"code": -32700, "message": "Parse error"}, "id": None})
            return
        try:
            result = srv.rpc.handle(wallet, method, params)
            self._reply(200, {"result": result, "error": None, "id": rid})
        except RpcError as exc:
            self._reply(500, {"result": None, "error": {"code": exc.code, "message": str(exc)}, "id": rid})

    def _reply(self, status: int, body: dict) -> None:
        data = json.dumps(body, cls=_Encoder).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class FakeZecdServer(ThreadingHTTPServer):
    """`with FakeZecdServer(rpc) as srv: Zecd(srv.url, "zec", "pw")`."""

    daemon_threads = True

    def __init__(self, rpc: FakeZecd, host: str = "127.0.0.1", port: int = 0,
                 user: str | None = "zec", password: str = "pw"):
        super().__init__((host, port), _Handler)
        self.rpc = rpc
        self.auth = None
        if user:
            import base64

            self.auth = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()
        self._thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        host, port = self.server_address[:2]
        return f"http://{host}:{port}"

    def start(self) -> "FakeZecdServer":
        self._thread = threading.Thread(target=self.serve_forever, name="fakezecd", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self.shutdown()
        self.server_close()

    def __enter__(self) -> "FakeZecdServer":
        return self.start()

    def __exit__(self, *exc: Any) -> None:
        self.stop()

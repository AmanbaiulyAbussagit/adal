"""adal command line.

    adal demo                      offline demo on a simulated chain (no ZEC needed)
    adal serve                     the web app against a real zecd
    adal verify --wallet W --ufvk  recompute a campaign from your own zecd
    adal pay "zcash:..."           pay a single ZIP 321 request on regtest only
    adal campaign-add ...          register a campaign from the command line
    adal e2e ...                   live end-to-end check with real wallets (regtest only)
    adal fakezecd                  a zecd-compatible RPC server on a simulated chain (development)
"""

from __future__ import annotations

import argparse
import json
import os
import sys

import httpx

from . import protocol as p
from .tally import State
from .verification import compare, snapshot
from .zecd import BackendError, Zecd


def _read_password(password: str | None, password_file: str | None) -> str | None:
    if not password and password_file:
        with open(password_file, encoding="utf-8") as f:
            password = f.read().strip()
    return password


def _zecd(args) -> Zecd:
    return Zecd(args.zecd_url, args.zecd_user, _read_password(args.zecd_password, args.zecd_password_file))


def _add_zecd_args(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--zecd-url", default=os.environ.get("ADAL_ZECD_URL", "http://127.0.0.1:8232"))
    ap.add_argument("--zecd-user", default=os.environ.get("ADAL_ZECD_USER", "zec"))
    ap.add_argument("--zecd-password", default=os.environ.get("ADAL_ZECD_PASSWORD"))
    ap.add_argument("--zecd-password-file", default=os.environ.get("ADAL_ZECD_PASSWORD_FILE"),
                    help="file holding the zecd RPC password (for example rpc.password)")


def cmd_serve(args) -> None:
    import uvicorn
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    from .app import create_app, record_peer
    from .rates import Rates
    from .store import Store

    backend = _zecd(args)
    try:
        network = backend.network()
    except BackendError as exc:
        raise SystemExit("Cannot determine network; start zecd first.") from exc
    if network not in ("main", "test", "regtest"):
        raise SystemExit("Unknown Zcash network; refusing to start")
    rates = Rates.from_env() if network == "main" else Rates(enabled=False)  # test coins have no price
    block_seconds = args.block_seconds or 25
    payers = None
    if not 0 <= args.proxy_hops <= 10:
        raise SystemExit("--proxy-hops must be between 0 and 10")
    organizer_token = args.regtest_organizer_token or None
    if organizer_token and not args.regtest_pay:
        raise SystemExit("--regtest-organizer-token only applies with --regtest-pay")
    if organizer_token and len(organizer_token) < 16:
        raise SystemExit("--regtest-organizer-token must be at least 16 characters")
    if args.regtest_pay:
        if network != "regtest":
            raise SystemExit("--regtest-pay works only against a regtest node")
        donor = Zecd(args.regtest_donor_url, args.zecd_user,
                     _read_password(args.zecd_password, args.zecd_password_file))
        if donor.network() != "regtest":
            raise SystemExit("Donor wallet must also be on regtest")
        # The organizer wallet spends for one campaign only: the one whose viewing key it holds.
        payers = {"donor": (donor, args.regtest_donor_wallet),
                  "organizer": {args.regtest_organizer_slug: (backend, args.regtest_organizer_wallet)}}
    app = create_app(
        backend, Store(args.db), rates=rates,
        min_birthday=args.min_birthday, birthday_window=args.birthday_window or None,
        repo_url=args.repo_url, open_registration=args.registration == "open",
        network=network, block_seconds=block_seconds, regtest_payers=payers,
        organizer_token=organizer_token, proxy_hops=args.proxy_hops,
    )
    print(f"Adal on {network}, http://{args.host}:{args.port}", flush=True)
    # Same proxy handling as uvicorn's proxy_headers=True, applied here so that record_peer sees the
    # socket's own address before X-Forwarded-For rewrites the client.
    asgi = record_peer(ProxyHeadersMiddleware(app, trusted_hosts=os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1")))
    uvicorn.run(asgi, host=args.host, port=args.port, proxy_headers=False)


def cmd_demo(args) -> None:
    import uvicorn

    from .app import create_app
    from .demo import seed
    from .fakechain import FakeChain
    from .rates import Rates
    from .store import Store

    chain = FakeChain(start_height=3_700_000)
    store = Store(":memory:")
    seed(chain, store, lang=args.lang)
    chain.start_miner(args.block_seconds)
    app = create_app(chain, store, demo=True, network="simulation", rates=Rates(enabled=False), cache_ttl=1.0,
                     birthday_window=None, repo_url=args.repo_url, default_lang=args.lang)
    print(f"Adal demo: http://{args.host}:{args.port}  (simulated chain, a block every {args.block_seconds}s)")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


def report(st: State) -> str:
    z = p.format_zec
    lines = [
        f"campaign id   {st.cid}",
        f"scanned to    block {st.tip_height}{'' if st.synced else ' (still syncing)'}",
        f"raised        {z(st.raised_zat)} ZEC  ({st.donations_count} donations, "
        f"{st.donor_keys} donor keys, {st.anonymous_count} anonymous)",
        f"pending       {z(st.pending_in_zat)} ZEC",
        f"spent         {z(st.spent_zat)} ZEC  (explained {z(st.explained_zat)}, unexplained {z(st.unexplained_zat)})",
        f"fees          {z(st.fees_zat)} ZEC",
        f"expected      {z(st.expected_balance_zat)} ZEC",
        f"balance       {z(st.balance_zat) if st.balance_zat is not None else '?'} ZEC  "
        + ("checked" if st.balance_checked else "not checked (pending payments or memos)"),
        f"hidden out    {z(st.hidden_outflow_zat)} ZEC",
        "verified      " + (", ".join(f"{k} (block {v['height']})" for k, v in st.verified.items()) or "no"),
    ]
    for pr in st.proposals:
        lines.append(f"vote #{pr.pid}       {pr.question}  [{pr.status}, closes at {pr.close_height}]")
        for o in pr.options:
            mark = "  <- leading" if pr.leader == o.n else ""
            who = "voter" if o.voters == 1 else "voters"
            lines.append(f"   {o.n}. {o.text:<32} {z(o.weight_zat):>14} ZEC  {o.voters} {who}{mark}")
    for s in st.spends:
        what = s.description if s.explained else ("(checking memo)" if s.explained is None else "UNEXPLAINED")
        lines.append(f"spend         -{z(s.zat)} ZEC  {what}  tx {s.txid[:16]}")
    lines.append("warnings      " + (", ".join(st.warnings) or "none"))
    return "\n".join(lines)


def cmd_verify(args) -> int:
    cid = args.cid or (p.campaign_id(args.ufvk) if args.ufvk else None)
    if not cid:
        print("give --ufvk (or --cid) so vote signatures can be checked", file=sys.stderr)
        return 2
    backend = _zecd(args)
    try:
        st = snapshot(backend, args.wallet, cid, args.address or [])
    except BackendError as exc:
        print(f"zecd: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(st.to_dict(), ensure_ascii=False, indent=1))
    else:
        print(report(st))
    if args.compare:
        if not args.ufvk or not args.address:
            print("Comparison requires --ufvk and an independently checked --address", file=sys.stderr)
            return 2
        try:
            ownership = backend.call("z_validateaddress", [args.address[0]], wallet=args.wallet)
            if not isinstance(ownership, dict) or ownership.get("ismine") is not True:
                print("MISMATCH: address does not belong to verifier wallet", file=sys.stderr)
                return 3
            url = httpx.URL(args.compare)
            r = httpx.get(url, timeout=20)
            r.raise_for_status()
            code, message = compare(st, r.json(), ufvk=args.ufvk, address=args.address[0],
                                    network=backend.network(), slug=url.path.rstrip('/').split('/')[-1])
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, BackendError):
            print("INCONCLUSIVE: cannot read campaign data", file=sys.stderr)
            return 4
        print(message, file=sys.stderr if args.json else sys.stdout)
        return code
    return 0


def cmd_pay(args) -> int:
    try:
        req = p.parse_payment_uri(args.uri)
    except p.ProtocolError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if not req.amount_zat:
        print("the request has no amount", file=sys.stderr)
        return 2
    print(f"pay {p.format_zec(req.amount_zat)} ZEC to {req.address}\nmemo: {req.memo or '(none)'}")
    if not args.yes and input("send? [y/N] ").strip().lower() != "y":
        return 1
    try:
        txid = _zecd(args).send(args.wallet, req.address, p.format_zec(req.amount_zat), req.memo)
    except BackendError as exc:
        print(f"zecd: {exc}", file=sys.stderr)
        return 1
    print(txid)
    return 0


def cmd_campaign_add(args) -> int:
    from .store import Campaign, Store, slugify

    store = Store(args.db)
    backend = _zecd(args)
    cid = p.campaign_id(args.ufvk)
    wallet = args.wallet or f"c-{cid}"
    address = backend.new_address(wallet) if args.wallet else backend.onboard(wallet, args.ufvk, args.birthday)
    slug = store.free_slug(args.slug or slugify(args.title))
    store.add(Campaign(slug=slug, title=args.title, ufvk=args.ufvk, birthday=args.birthday, wallet=wallet,
                       address=address, organizer=args.organizer or "", description=args.description or "",
                       goal_zat=p.parse_zec(args.goal) if args.goal else 0, deadline=args.deadline or ""))
    print(f"/c/{slug}  wallet={wallet}  address={address}")
    return 0


def cmd_e2e(args) -> int:
    from .e2e import E2EError, LiveCheck, Plan

    plan = Plan(donation_zat=p.parse_zec(args.donation), close_blocks=args.close_blocks)
    if not args.yes:
        print("Regtest only: this check pays valueless test coins from both wallets:\n" + plan.describe())
        print("\nRun again with --yes to start.")
        return 1
    organizer = _zecd(args)
    donor = Zecd(args.donor_url, args.zecd_user,
                 _read_password(args.donor_password, args.donor_password_file)
                 or _read_password(args.zecd_password, args.zecd_password_file))
    if organizer.network() != "regtest" or donor.network() != "regtest":
        raise SystemExit("Both wallets must be on regtest")
    check = LiveCheck(args.site, args.slug, organizer, args.organizer_wallet, donor, args.donor_wallet,
                      plan, log=lambda m: print(m, flush=True))
    try:
        result = check.run(save_fixture=args.save_fixture)
    except E2EError as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        print(json.dumps(check.txids, indent=1), file=sys.stderr)
        return 2
    print(json.dumps(result, indent=1))
    return 0 if result["ok"] else 3


def cmd_fakezecd(args) -> int:
    import time

    from .demo import seed
    from .fakechain import FakeChain
    from .fakezecd import FakeZecd, FakeZecdServer
    from .store import Store

    chain = FakeChain(start_height=3_700_000)
    rpc = FakeZecd(chain, default_wallet=None)
    if args.demo_db:
        seed(chain, Store(args.demo_db), lang="en")
    for name in args.organizer or []:
        wallet, _, campaign = name.partition("=")
        rpc.add_organizer(wallet, campaign)
    for name in args.donor or []:
        print(f"donor wallet {name}: address {rpc.add_donor(name, p.parse_zec(args.donor_balance))}")
    srv = FakeZecdServer(rpc, args.host, args.port, args.zecd_user, args.password)
    srv.start()
    chain.start_miner(args.block_seconds)
    print(f"fake zecd on {srv.url} (user {args.zecd_user}), a block every {args.block_seconds:g} s", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        srv.stop()
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="adal", description="Honest fundraising on Zcash")
    sub = ap.add_subparsers(dest="cmd", required=True)
    repo = os.environ.get("ADAL_REPO_URL", "https://github.com/AmanbaiulyAbussagit/adal")

    s = sub.add_parser("serve", help="run the web app against zecd")
    _add_zecd_args(s)
    s.add_argument("--db", default=os.environ.get("ADAL_DB", "adal.db"))
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    s.add_argument("--min-birthday", type=int, default=int(os.environ.get("ADAL_MIN_BIRTHDAY", "1")))
    s.add_argument("--birthday-window", type=int, default=int(os.environ.get("ADAL_BIRTHDAY_WINDOW", "200000")),
                   help="oldest birthday accepted for new campaigns, in blocks below the tip (0 = any)")
    s.add_argument("--repo-url", default=repo)
    s.add_argument("--block-seconds", type=int, default=0, help="block target in seconds (default 25)")
    s.add_argument("--regtest-pay", action="store_true",
                   help="regtest only: demo buttons pay with the donor and organizer zecd wallets")
    s.add_argument("--regtest-donor-url", default="http://127.0.0.1:28242")
    s.add_argument("--regtest-donor-wallet", default="default")
    s.add_argument("--regtest-organizer-wallet", default="organizer")
    s.add_argument("--regtest-organizer-slug", default="regtest",
                   help="the campaign whose spending wallet is --regtest-organizer-wallet; only its organizer "
                        "page gets demo Pay buttons (default: regtest)")
    s.add_argument("--regtest-organizer-token", default=os.environ.get("ADAL_ORGANIZER_TOKEN"),
                   help="demo organizer key: organizer buttons must send it (prefer the ADAL_ORGANIZER_TOKEN "
                        "environment variable). Without it, only direct loopback requests may pay as organizer")
    s.add_argument("--proxy-hops", type=int, default=os.environ.get("ADAL_PROXY_HOPS", "0"),
                   help="reverse proxies in front of every request: rate limits use the N-th X-Forwarded-For "
                        "entry from the right. 0 (default) uses the connection's address")
    s.add_argument("--registration", choices=["open", "closed"], default=os.environ.get("ADAL_REGISTRATION", "open"),
                   help="closed: only the operator adds campaigns (adal campaign-add); visitors cannot use /new")
    s.set_defaults(fn=cmd_serve)

    d = sub.add_parser("demo", help="offline demo on a simulated chain")
    d.add_argument("--host", default="127.0.0.1")
    d.add_argument("--port", type=int, default=8000)
    d.add_argument("--block-seconds", type=float, default=4.0)
    d.add_argument("--lang", choices=["en", "ru"], default="en",
                   help="language of the demo campaigns and of the interface by default (default: en)")
    d.add_argument("--repo-url", default=repo)
    d.set_defaults(fn=cmd_demo)

    v = sub.add_parser("verify", help="recompute a campaign from your own zecd")
    _add_zecd_args(v)
    v.add_argument("--wallet", required=True, help="watch-only wallet created from the campaign UFVK")
    v.add_argument("--ufvk")
    v.add_argument("--cid")
    v.add_argument("--address", action="append", help="campaign address (repeatable)")
    v.add_argument("--compare", help="campaign JSON URL to compare with, e.g. https://host/api/c/slug")
    v.add_argument("--json", action="store_true")
    v.set_defaults(fn=cmd_verify)

    pay = sub.add_parser("pay", help="pay a single ZIP 321 request on regtest only")
    _add_zecd_args(pay)
    pay.add_argument("uri")
    pay.add_argument("--wallet", default=None)
    pay.add_argument("--yes", action="store_true")
    pay.set_defaults(fn=cmd_pay)

    c = sub.add_parser("campaign-add", help="register a campaign")
    _add_zecd_args(c)
    c.add_argument("--db", default=os.environ.get("ADAL_DB", "adal.db"))
    c.add_argument("--title", required=True)
    c.add_argument("--ufvk", required=True)
    c.add_argument("--birthday", type=int, required=True)
    c.add_argument("--slug")
    c.add_argument("--wallet", help="use an existing zecd wallet instead of creating a fleet wallet")
    c.add_argument("--organizer")
    c.add_argument("--description")
    c.add_argument("--goal")
    c.add_argument("--deadline")
    c.set_defaults(fn=cmd_campaign_add)

    e = sub.add_parser("e2e", help="live end-to-end check with real wallets (regtest only)")
    _add_zecd_args(e)
    e.add_argument("--site", required=True, help="Adal site, e.g. http://127.0.0.1:8000")
    e.add_argument("--slug", required=True)
    e.add_argument("--organizer-wallet", default=None, help="campaign spending wallet on --zecd-url")
    e.add_argument("--donor-url", required=True, help="zecd holding the donor's spending wallet")
    e.add_argument("--donor-wallet", default=None)
    e.add_argument("--donor-password", default=None)
    e.add_argument("--donor-password-file", default=None)
    e.add_argument("--donation", default="0.002", help="donation in ZEC (default 0.002)")
    e.add_argument("--close-blocks", type=int, default=24, help="how long the test vote stays open")
    e.add_argument("--save-fixture", help="write the raw history and state to this JSON file")
    e.add_argument("--yes", action="store_true", help="really send the transactions")
    e.set_defaults(fn=cmd_e2e)

    f = sub.add_parser("fakezecd", help="zecd-compatible RPC on a simulated chain (development)")
    f.add_argument("--host", default="127.0.0.1")
    f.add_argument("--port", type=int, default=18232)
    f.add_argument("--zecd-user", default="zec")
    f.add_argument("--password", default="pw")
    f.add_argument("--block-seconds", type=float, default=4.0)
    f.add_argument("--demo-db", help="also seed the demo campaigns into this Adal database")
    f.add_argument("--organizer", action="append", help="spending wallet for a campaign: NAME=c-<cid>")
    f.add_argument("--donor", action="append", help="donor spending wallet name")
    f.add_argument("--donor-balance", default="1")
    f.set_defaults(fn=cmd_fakezecd)

    args = ap.parse_args(argv)
    return args.fn(args) or 0


if __name__ == "__main__":
    sys.exit(main())

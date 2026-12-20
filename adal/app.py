"""Adal web application (FastAPI)."""

from __future__ import annotations

import hashlib
import ipaddress
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from . import protocol as p
from . import report
from .i18n import LANG_NAMES, LANGS, Texts
from .rates import Rates
from .store import Campaign, Store, slugify
from .tally import State
from .verification import snapshot
from .zecd import BackendError

HERE = Path(__file__).parent
BLOCK_SECONDS = 25  # Zcash block target since NU7
VOTE_ZAT = 10_000  # 0.0001 ZEC per vote
REGTEST_PAY_MAX_ZAT = 10_000_000  # 0.1 ZEC per demo payment on a public regtest site
ORGANIZER_KEY_HEADER = "X-Adal-Organizer"
PEER_SCOPE_KEY = "adal.peer"
ORGANIZER_ZAT = 10_000  # 0.0001 ZEC: above the 5000-zat marginal fee, so the self-sent note stays spendable
KZ_TZ = timezone(timedelta(hours=5))
REPO_URL = "https://github.com/AmanbaiulyAbussagit/adal"


@dataclass
class _Cached:
    at: float
    state: State


class StateCache:
    """Short-lived cache so many viewers polling a page cost one zecd read."""

    def __init__(self, ttl: float):
        self.ttl = ttl
        self._data: dict[str, _Cached] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    def lock(self, key: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(key, threading.Lock())

    def fresh(self, key: str) -> State | None:
        c = self._data.get(key)
        return c.state if c and time.monotonic() - c.at < self.ttl else None

    def last(self, key: str) -> State | None:
        c = self._data.get(key)
        return c.state if c else None

    def put(self, key: str, state: State) -> None:
        self._data[key] = _Cached(time.monotonic(), state)

    def drop(self, key: str) -> None:
        self._data.pop(key, None)


def record_peer(app: Any) -> Any:
    """Wrap an ASGI app to keep the socket's own peer address in the scope.

    Put this outside any proxy-header middleware: those rewrite scope["client"] from X-Forwarded-For,
    which the visitor can write. The demo organizer check needs the address of the actual connection.
    """
    async def wrapped(scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            client = scope.get("client")
            scope = {**scope, PEER_SCOPE_KEY: client[0] if client else None}
        await app(scope, receive, send)
    return wrapped


class RateLimit:
    WINDOW = 60.0  # seconds a hit counts against its key

    def __init__(self, per_minute: int):
        self.per_minute = per_minute
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()
        self._next_sweep = time.monotonic() + self.WINDOW

    def _sweep(self, now: float) -> None:
        """Drop expired hits for every key, and keys left with none (idle visitors). Caller holds the lock."""
        for key in list(self._hits):
            hits = [t for t in self._hits[key] if now - t < self.WINDOW]
            if hits:
                self._hits[key] = hits
            else:
                del self._hits[key]
        self._next_sweep = now + self.WINDOW

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            if now >= self._next_sweep:
                self._sweep(now)
            hits = [t for t in self._hits.get(key, []) if now - t < self.WINDOW]
            if len(hits) >= self.per_minute:
                if hits:
                    self._hits[key] = hits
                else:
                    self._hits.pop(key, None)
                return False
            hits.append(now)
            self._hits[key] = hits
            return True


# ---------------------------------------------------------------------------
# Formatting helpers for templates
# ---------------------------------------------------------------------------


def fmt_zec(zat: int | None) -> str:
    if zat is None:
        return "—"
    sign = "−" if zat < 0 else ""
    return sign + p.format_zec(abs(zat))


def fmt_kzt(zat: int | None, rate: Decimal | None) -> str:
    if zat is None or rate is None or not rate.is_finite() or rate <= 0:
        return ""
    tenge = int(Decimal(zat) / p.ZAT_PER_ZEC * rate)
    return "≈ " + f"{tenge:,}".replace(",", " ") + " ₸"


def fmt_time(ts: int | None) -> str:
    if not ts:
        return ""
    return datetime.fromtimestamp(ts, KZ_TZ).strftime("%d.%m.%Y %H:%M")


def fmt_short(text: str | None, head: int = 10, tail: int = 6) -> str:
    if not text:
        return ""
    return text if len(text) <= head + tail + 1 else f"{text[:head]}…{text[-tail:]}"


def fmt_blocks(t: Texts, blocks: int, block_seconds: int = BLOCK_SECONDS) -> str:
    minutes = max(1, round(blocks * block_seconds / 60))
    if minutes < 120:
        return t.f("blocks_minutes", m=minutes)
    return t.f("blocks_hours", h=round(minutes / 60))


def percent(part: int, whole: int) -> int:
    if whole <= 0:
        return 0
    return max(0, min(100, round(100 * part / whole)))


class PaymentRequestIn(BaseModel):
    type: str  # "donation" | "vote"
    amount: str | None = None
    message: str | None = ""
    pk: str
    pid: int | None = None
    choice: int | None = None
    seq: int | None = None
    sig: str | None = None


class DemoPayIn(BaseModel):
    uri: str
    organizer: bool = False


# ---------------------------------------------------------------------------
# The application
# ---------------------------------------------------------------------------


def create_app(
    backend: Any,
    store: Store,
    *,
    demo: bool = False,
    rates: Rates | None = None,
    cache_ttl: float = 4.0,
    min_birthday: int = 1,
    birthday_window: int | None = 200_000,
    repo_url: str = REPO_URL,
    default_lang: str = "en",
    open_registration: bool = True,
    network: str = "main",
    block_seconds: int = BLOCK_SECONDS,
    regtest_payers: dict[str, Any] | None = None,
    organizer_token: str | None = None,
    proxy_hops: int = 0,
) -> FastAPI:
    """`regtest_payers` ({"donor": (zecd, wallet), "organizer": {slug: (zecd, wallet)}}) lets the demo buttons
    pay with real zecd wallets. It is refused on any network but regtest, where coins have no value.
    A campaign's organizer buttons pay only from that campaign's own wallet, so only the slugs listed under
    "organizer" get them.

    Organizer payments spend from the campaign wallet, so they need `organizer_token` in the
    X-Adal-Organizer header. Without a token they are allowed only on a direct loopback connection
    (see `record_peer`).

    `proxy_hops` is the number of reverse proxies every request passes through. Each one appends the
    address it saw to X-Forwarded-For, so rate limits key on the `proxy_hops`-th entry from the right: the
    one our outermost proxy wrote. Entries further left are whatever the visitor sent. 0 keeps the socket
    address (after uvicorn's own FORWARDED_ALLOW_IPS handling)."""
    if regtest_payers and network != "regtest":
        raise ValueError("paying from server-side wallets is only allowed on regtest")
    if proxy_hops < 0:
        raise ValueError("proxy_hops cannot be negative")
    if organizer_token is not None and not regtest_payers:
        raise ValueError("an organizer token only applies to regtest demo payments")
    organizer_payers: dict[str, tuple[Any, str | None]] = (regtest_payers or {}).get("organizer") or {}
    if not isinstance(organizer_payers, dict):
        raise ValueError('regtest_payers["organizer"] maps campaign slugs to (zecd, wallet)')
    if demo:
        network = "simulation"
    app = FastAPI(title="Adal", docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")
    cache = StateCache(cache_ttl)
    create_limit = RateLimit(per_minute=5)
    request_limit = RateLimit(per_minute=60)
    regtest_pay_limit = RateLimit(per_minute=10)
    rates = rates or Rates(enabled=False)

    env = templates.env
    env.filters["zec"] = fmt_zec
    env.filters["short"] = fmt_short
    env.filters["dt"] = fmt_time
    env.globals["percent"] = percent
    # Changes with the stylesheet and script, so browsers never mix a new page with an old cached asset.
    env.globals["asset_v"] = hashlib.sha256(b"".join(
        (HERE / "static" / name).read_bytes() for name in ("style.css", "adal.js", "qrcode.js"))).hexdigest()[:10]

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        )
        if not request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        return response

    # -- helpers ---------------------------------------------------------------

    def lang_of(request: Request) -> str:
        q = request.query_params.get("lang")
        if q in LANGS:
            return q
        c = request.cookies.get("lang")
        return c if c in LANGS else default_lang

    def render(request: Request, name: str, status: int = 200, **ctx: Any) -> HTMLResponse:
        lang = lang_of(request)
        t = Texts(lang)
        rate = rates.kzt_per_zec()
        ctx.update(
            request=request,
            t=t,
            lang=lang,
            langs=[(code, LANG_NAMES[code]) for code in LANGS],
            demo=demo,
            repo_url=repo_url,
            rate_source=(t.manual_rate if rates.fixed else f"CoinGecko · {fmt_time(rates.updated_at)} UTC+5")
            if rate else None,
            kzt=lambda zat: fmt_kzt(zat, rate),
            blocks=lambda n: fmt_blocks(t, n, block_seconds),
            network=network,
            vote_zat=VOTE_ZAT,
            open_registration=open_registration,
            pay_demo=demo or bool(regtest_payers),
            organizer_key_field=bool(regtest_payers),
        )
        response = templates.TemplateResponse(request, name, ctx, status_code=status)
        if request.query_params.get("lang") in LANGS:
            response.set_cookie("lang", lang, max_age=365 * 86400, samesite="lax")
        return response

    def campaign_or_404(slug: str) -> Campaign:
        c = store.get(slug)
        if c is None:
            raise HTTPException(404, "campaign not found")
        return c

    def load_state(c: Campaign) -> tuple[State | None, str | None]:
        st = cache.fresh(c.slug)
        if st is not None:
            return st, None
        with cache.lock(c.slug):
            st = cache.fresh(c.slug)
            if st is not None:
                return st, None
            try:
                st = snapshot(backend, c.wallet, c.cid, [c.address])
            except BackendError:
                last = cache.last(c.slug)
                return last, ("node_down" if last else "node_down_empty")
            cache.put(c.slug, st)
            return st, None

    def org_pay_for(c: Campaign) -> bool:
        """Whether the organizer page offers a demo Pay button for this campaign."""
        return demo or c.slug in organizer_payers

    def client_ip(request: Request) -> str:
        """The visitor's address for rate limits only; never used to grant anything."""
        if proxy_hops:
            hops = [h.strip() for value in request.headers.getlist("x-forwarded-for")
                    for h in value.split(",") if h.strip()]
            if len(hops) >= proxy_hops:
                return hops[-proxy_hops]
        return request.client.host if request.client else "?"

    def direct_loopback(request: Request) -> bool:
        """True only for a connection from this machine that no proxy forwarded.

        Uses the raw socket address recorded by `record_peer` and never reads X-Forwarded-For values.
        A local reverse proxy also connects from loopback, so the mere presence of a forwarding header
        makes the request count as not local.
        """
        peer = request.scope.get(PEER_SCOPE_KEY)
        if not peer or "x-forwarded-for" in request.headers or "forwarded" in request.headers:
            return False
        try:
            return ipaddress.ip_address(peer).is_loopback
        except ValueError:
            return False

    def organizer_allowed(request: Request) -> bool:
        if organizer_token is None:
            return direct_loopback(request)
        given = request.headers.get(ORGANIZER_KEY_HEADER, "")
        return secrets.compare_digest(given.encode("utf-8"), organizer_token.encode("utf-8"))

    # -- pages -------------------------------------------------------------------

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request):
        cards = [(c, *load_state(c)) for c in store.all()]
        return render(request, "index.html", cards=cards)

    @app.get("/how", response_class=HTMLResponse)
    def how(request: Request):
        return render(request, "how.html")

    @app.get("/c/{slug}", response_class=HTMLResponse)
    def campaign_page(request: Request, slug: str):
        c = campaign_or_404(slug)
        st, err = load_state(c)
        return render(request, "campaign.html", c=c, st=st, err=err)

    @app.get("/c/{slug}/live", response_class=HTMLResponse)
    def campaign_live(request: Request, slug: str):
        c = campaign_or_404(slug)
        st, err = load_state(c)
        return render(request, "_live.html", c=c, st=st, err=err)

    @app.get("/api/c/{slug}")
    def campaign_api(slug: str):
        c = campaign_or_404(slug)
        st, err = load_state(c)
        return {
            "network": "simulation" if demo else network,
            "campaign": {
                "slug": c.slug,
                "title": c.title,
                "organizer": c.organizer,
                "goal_zat": c.goal_zat,
                "deadline": c.deadline,
                "ufvk": c.ufvk,
                "birthday": c.birthday,
                "address": c.address,
                "cid": c.cid,
                "verified": bool(st and st.is_verified(c.slug)),
            },
            "state": st.to_dict() if st else None,
            "error": err,
        }

    @app.get("/api/c/{slug}/history")
    def campaign_history(slug: str):
        """The raw wallet history the page is computed from (public via the UFVK anyway)."""
        c = campaign_or_404(slug)
        try:
            return backend.history(c.wallet)
        except BackendError as exc:
            raise HTTPException(503, str(exc)) from exc

    @app.get("/c/{slug}/report", response_class=HTMLResponse)
    def campaign_report(request: Request, slug: str):
        """A printable public report: summary, every income and spend, decisions, keys to verify."""
        c = campaign_or_404(slug)
        st, err = load_state(c)
        rows = report.ledger(st) if st else []
        late = {s.txid: s.explained_later for s in st.spends if s.explained_later} if st else {}
        now = datetime.now(KZ_TZ).strftime("%d.%m.%Y %H:%M")
        page_url = str(request.url_for("campaign_page", slug=c.slug))
        return render(request, "report.html", c=c, st=st, err=err, rows=rows, late=late, now=now,
                      page_url=page_url)

    @app.get("/c/{slug}/report.csv")
    def campaign_csv(slug: str):
        c = campaign_or_404(slug)
        st, _ = load_state(c)
        if st is None:
            raise HTTPException(503, "the Zcash node is unavailable")
        name = f"adal-{c.slug}-{st.tip_height or 0}.csv"
        return Response(report.to_csv(st), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.get("/c/{slug}/feed.xml")
    def campaign_feed(request: Request, slug: str):
        c = campaign_or_404(slug)
        st, _ = load_state(c)
        if st is None:
            raise HTTPException(503, "the Zcash node is unavailable")
        xml = report.atom(st, slug=c.slug, title=c.title,
                          page_url=str(request.url_for("campaign_page", slug=c.slug)),
                          feed_url=str(request.url), t=Texts(lang_of(request)))
        return Response(xml, media_type="application/atom+xml; charset=utf-8")

    def check_proof(token: str) -> tuple[str, Campaign | None, Any]:
        """Status of a donor's proof: ok, pending, not_found, bad_sig, unknown_campaign, bad, node_down."""
        try:
            proof = p.parse_proof(token)
        except p.ProtocolError:
            return "bad", None, None
        c = store.by_cid(proof.cid)
        if c is None:
            return "unknown_campaign", None, None
        if not p.verify_proof(proof):
            return "bad_sig", c, None
        st, _ = load_state(c)
        if st is None:
            return "node_down", c, None
        pk = p.b64url_encode(proof.pk)
        for d in st.donations:
            if d.txid == proof.txid and d.pk == pk and d.zat == proof.zat:
                return ("pending" if d.pending else "ok"), c, d
        return "not_found", c, None

    @app.get("/proof", response_class=HTMLResponse)
    def proof_page(request: Request, t: str = ""):
        status, c, d = check_proof(t) if t.strip() else (None, None, None)
        return render(request, "proof.html", token=t.strip(), outcome=status, c=c, d=d)

    @app.get("/api/proof")
    def proof_api(t: str = ""):
        status, c, d = check_proof(t)
        return {
            "status": status,
            "campaign": c.slug if c else None,
            "txid": d.txid if d else None,
            "zat": d.zat if d else None,
            "height": d.height if d else None,
            "time": d.time if d else None,
        }

    @app.post("/api/c/{slug}/request")
    def payment_request(slug: str, body: PaymentRequestIn, request: Request):
        """Build a donor payment request with the server-side protocol code.

        For votes the signature is checked before the donor pays, so a
        browser bug cannot make anyone pay for a vote that would not count.
        """
        c = campaign_or_404(slug)
        if not request_limit.allow(client_ip(request)):
            raise HTTPException(429, "too many requests")
        try:
            pk = p.b64url_decode(body.pk)
            if body.type == "donation":
                amount = p.parse_zec(body.amount or "")
                if amount <= 0:
                    raise p.ProtocolError("amount must be positive")
                memo = p.memo_donation(pk, body.message or "")
            elif body.type == "vote":
                amount = p.parse_zec(body.amount) if body.amount else VOTE_ZAT
                if amount < VOTE_ZAT:
                    raise p.ProtocolError("vote payment too small")
                sig = p.b64url_decode(body.sig or "")
                memo = p.memo_vote(body.pid or 0, body.choice or 0, body.seq or 0, pk, sig)
                vote = p.parse_memo(memo)
                if not isinstance(vote, p.Vote) or not p.verify_vote(c.cid, vote):
                    raise p.ProtocolError("vote signature does not verify")
            else:
                raise p.ProtocolError("unknown request type")
            uri = p.payment_uri(c.address, amount, memo)
        except p.ProtocolError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"memo": memo, "uri": uri, "amount": p.format_zec(amount), "address": c.address}

    # -- organizer tools ---------------------------------------------------------

    @app.get("/c/{slug}/organizer", response_class=HTMLResponse)
    def organizer(request: Request, slug: str):
        c = campaign_or_404(slug)
        st, err = load_state(c)
        return render(request, "organizer.html", c=c, st=st, err=err, result=None,
                      new=request.query_params.get("new") == "1", org_pay=org_pay_for(c))

    @app.post("/c/{slug}/organizer", response_class=HTMLResponse)
    def organizer_build(
        request: Request,
        slug: str,
        action: str = Form(...),
        text: str = Form(""),
        question: str = Form(""),
        options: str = Form(""),
        hours: str = Form("24"),
        pid: str = Form(""),
        recipient: str = Form(""),
        amount: str = Form(""),
        receipt: str = Form(""),
        txid: str = Form(""),
    ):
        c = campaign_or_404(slug)
        st, err = load_state(c)
        t = Texts(lang_of(request))
        result: dict[str, Any] = {"action": action}
        try:
            pid_value = int(pid) if pid.strip() else None
            to_address, zat = c.address, ORGANIZER_ZAT
            if action == "claim":
                memo = p.memo_claim(c.slug)
            elif action == "news":
                memo = p.memo_news(text)
            elif action == "proposal":
                tip = st.tip_height if st and st.tip_height else backend.chain_tip()
                if err or not isinstance(tip, int) or tip <= 0 or (st and not st.synced):
                    raise BackendError("waiting for a synchronized block height")
                hours_value = max(1, min(24 * 60, int(hours or "24")))
                close = int(tip) + hours_value * 3600 // block_seconds
                opts = [o for o in (x.strip() for x in options.splitlines()) if o]
                next_pid = 1 + max((pr.pid for pr in st.proposals), default=0) if st else 1
                memo = p.memo_proposal(pid_value or next_pid, close, question, opts)
            elif action == "spend":
                to_address = recipient.strip()
                if not demo and backend.validate_address(to_address).get("isvalid") is not True:
                    raise p.ProtocolError("invalid address for this network")
                zat = p.parse_zec(amount)
                memo = p.memo_spend(pid_value, receipt.strip().lower() or None, text)
            elif action == "explain":
                memo = p.memo_explain(txid.strip().lower(), pid_value, receipt.strip().lower() or None, text)
            else:
                raise p.ProtocolError("unknown action")
            uri = p.payment_uri(to_address, zat, memo)
            result.update(memo=memo, uri=uri, address=to_address, amount=p.format_zec(zat),
                          self_send=to_address == c.address)
        except (p.ProtocolError, ValueError) as exc:
            result["error"] = t.f("org_err", e=exc)
        except BackendError as exc:
            result["error"] = t.f("err_backend", e=exc)
        return render(request, "organizer.html", c=c, st=st, err=err, result=result, new=False,
                      org_pay=org_pay_for(c))

    # -- new campaign -------------------------------------------------------------

    def birthday_bounds() -> tuple[int, int, int | None]:
        try:
            tip = int(backend.chain_tip())
        except (BackendError, TypeError, ValueError):
            return min_birthday, 999_999_999, None
        lo = max(min_birthday, tip - birthday_window) if birthday_window else min_birthday
        return lo, tip, tip

    @app.get("/new", response_class=HTMLResponse)
    def new_form(request: Request):
        if not open_registration:
            return render(request, "new_closed.html", status=403)
        lo, hi, tip = birthday_bounds()
        form = {"birthday": str(max(lo, tip - 100)) if tip else ""}
        return render(request, "new.html", form=form, errors=[], lo=lo, hi=hi)

    @app.post("/new", response_class=HTMLResponse)
    def new_submit(
        request: Request,
        title: str = Form(""),
        organizer_name: str = Form(""),
        description: str = Form(""),
        goal: str = Form(""),
        deadline: str = Form(""),
        ufvk: str = Form(""),
        birthday: str = Form(""),
    ):
        if not open_registration:
            return render(request, "new_closed.html", status=403)
        t = Texts(lang_of(request))
        lo, hi, _ = birthday_bounds()
        form = dict(title=title, organizer_name=organizer_name, description=description, goal=goal,
                    deadline=deadline, ufvk=ufvk, birthday=birthday)
        errors: list[str] = []
        title = p.clean_text(title)[:120]
        ufvk = ufvk.strip()
        if not title:
            errors.append(t.err_title)
        try:
            goal_zat = p.parse_zec(goal) if goal.strip() else 0
        except p.ProtocolError:
            errors.append(t.err_goal)
            goal_zat = 0
        ufvk_prefixes = ("uview1", "uviewtest1", "uviewregtest1", "uviewdemo1")
        if not ufvk.isascii() or not ufvk.startswith(ufvk_prefixes) or len(ufvk) > 2000:
            errors.append(t.err_ufvk)
        elif store.by_ufvk(ufvk):
            errors.append(t.err_ufvk_used)
        try:
            birthday_value = int(birthday)
            if not (lo <= birthday_value <= hi):
                raise ValueError
        except ValueError:
            errors.append(t.f("err_birthday", lo=lo, hi=hi))
            birthday_value = 0
        if not errors and not create_limit.allow(client_ip(request)):
            errors.append(t.err_rate)
        if errors:
            return render(request, "new.html", status=400, form=form, errors=errors, lo=lo, hi=hi)

        cid = p.campaign_id(ufvk)
        wallet = f"c-{cid}"
        try:
            address = backend.onboard(wallet, ufvk, birthday_value)
        except BackendError as exc:
            msg = t.err_ufvk if exc.code == -8 else t.f("err_backend", e=exc)
            return render(request, "new.html", status=400, form=form, errors=[msg], lo=lo, hi=hi)
        slug = store.free_slug(slugify(title))
        store.add(Campaign(
            slug=slug, title=title, ufvk=ufvk, birthday=birthday_value, wallet=wallet, address=address,
            organizer=p.clean_text(organizer_name)[:120], description=description.strip()[:4000],
            goal_zat=goal_zat, deadline=deadline.strip()[:10],
        ))
        return RedirectResponse(f"/c/{slug}/organizer?new=1", status_code=303)

    # -- misc -----------------------------------------------------------------------

    @app.get("/healthz")
    def healthz():
        return {"ok": True, "demo": demo, "network": network}

    if regtest_payers:
        @app.post("/demo/pay/{slug}")
        def regtest_pay(slug: str, body: DemoPayIn, request: Request):
            """Pay a request from the regtest donor wallet, or from the campaign wallet for organizer actions.

            Capped and rate-limited so one visitor of a public regtest demo cannot drain the shared wallets.
            Organizer payments need the demo organizer key (or a direct loopback connection when no key is
            set), must carry an organizer message, and may leave the campaign only as a documented spend.
            """
            c = campaign_or_404(slug)
            if not regtest_pay_limit.allow(client_ip(request)):
                raise HTTPException(429, "too many demo payments; try again in a minute")
            if body.organizer and not organizer_allowed(request):
                raise HTTPException(403, "organizer payments need the demo organizer key")
            try:
                payer = organizer_payers.get(c.slug) if body.organizer else regtest_payers["donor"]
                if payer is None:
                    raise p.ProtocolError("this campaign has no demo organizer wallet")
                req = p.parse_payment_uri(body.uri)
                if body.organizer:
                    message = p.parse_memo(req.memo)
                    if not isinstance(message, p.ORGANIZER_TYPES):
                        raise p.ProtocolError("organizer payments must carry an organizer message")
                    if req.address != c.address and not isinstance(message, p.SpendNote):
                        raise p.ProtocolError("only a spend note may pay outside the campaign")
                elif req.address != c.address:
                    raise p.ProtocolError("donor payments must go to this campaign")
                if (req.amount_zat or 0) > REGTEST_PAY_MAX_ZAT:
                    raise p.ProtocolError(f"demo payments are capped at {p.format_zec(REGTEST_PAY_MAX_ZAT)} ZEC")
                zecd_payer, wallet = payer
                txid = zecd_payer.send(wallet, req.address, p.format_zec(req.amount_zat or 0), req.memo)
            except (p.ProtocolError, ValueError, KeyError) as exc:
                raise HTTPException(400, str(exc)) from exc
            except BackendError as exc:
                raise HTTPException(503, str(exc)) from exc
            cache.drop(c.slug)
            return {"txid": txid}

    if demo:
        @app.post("/demo/pay/{slug}")
        def demo_pay(slug: str, body: DemoPayIn):
            c = campaign_or_404(slug)
            try:
                txid = backend.pay_uri(c.wallet, body.uri, organizer=body.organizer)
            except (p.ProtocolError, ValueError) as exc:
                raise HTTPException(400, str(exc)) from exc
            cache.drop(c.slug)
            return {"txid": txid}

        @app.post("/demo/mine")
        def demo_mine():
            height = backend.mine()
            for c in store.all():
                cache.drop(c.slug)
            return {"height": height}

    @app.exception_handler(404)
    async def not_found(request: Request, exc):
        if request.url.path.startswith(("/api/", "/qr", "/demo/", "/static/")):
            return JSONResponse({"detail": getattr(exc, "detail", "not found")}, status_code=404)
        return render(request, "404.html", status=404)

    return app

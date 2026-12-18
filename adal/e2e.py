"""Live end-to-end check of an Adal site with real wallets.

    python -m adal e2e --site http://127.0.0.1:8000 --slug my-campaign \\
        --zecd-url http://127.0.0.1:8232 --organizer-wallet organizer \\
        --donor-url http://127.0.0.1:8242 --donor-wallet donor --yes

The organizer wallet must be the spending wallet of the campaign's viewing key;
the donor wallet is any other funded wallet. Each step pays through zecd and
then waits until the site's public JSON shows the result, so the whole path is
checked: wallet -> chain -> watch-only zecd -> tally -> page. Only valueless regtest coins are used;
spends go back to the donor wallet.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from typing import Any
from collections.abc import Callable

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from . import protocol as p
from .zecd import BackendError, Zecd

VOTE_ZAT = 10_000
ORGANIZER_ZAT = 10_000  # as in app.py: above the marginal fee, so the note stays spendable
SEQ_EPOCH = 1_767_225_600  # 2026-01-01T00:00:00Z, as in adal.js


class E2EError(RuntimeError):
    pass


@dataclass
class Plan:
    donation_zat: int = 200_000  # 0.002 ZEC
    spend_zat: int = 50_000  # 0.0005 ZEC, paid back to the donor
    unexplained_zat: int = 20_000  # 0.0002 ZEC, paid back to the donor
    close_blocks: int = 24  # the vote stays open ~10 minutes
    poll: float = 5.0
    step_timeout: float = 1800.0  # third-party funds need 10 confirmations before they are spendable

    def describe(self) -> str:
        lines = [
            f"donation        {p.format_zec(self.donation_zat)} ZEC  donor -> campaign",
            f"vote            {p.format_zec(VOTE_ZAT)} ZEC  donor -> campaign",
            f"4 messages      {p.format_zec(ORGANIZER_ZAT)} ZEC each, campaign -> itself"
            " (claim, proposal, news, explanation)",
            f"explained spend {p.format_zec(self.spend_zat)} ZEC  campaign -> donor",
            f"silent spend    {p.format_zec(self.unexplained_zat)} ZEC  campaign -> donor",
            "plus a ZIP 317 network fee per transaction (about 0.0001-0.0003 ZEC each)",
        ]
        return "\n".join(lines)


class LiveCheck:
    def __init__(
        self,
        site: str,
        slug: str,
        organizer: Zecd,
        organizer_wallet: str | None,
        donor: Zecd,
        donor_wallet: str | None,
        plan: Plan | None = None,
        log: Callable[[str], None] = print,
        http: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.site = site.rstrip("/")
        self.slug = slug
        self.organizer, self.organizer_wallet = organizer, organizer_wallet
        self.donor, self.donor_wallet = donor, donor_wallet
        self.plan = plan or Plan()
        self.http = http or httpx.Client(timeout=30)
        self._log = log
        self._sleep = sleep
        self._t0 = time.monotonic()
        self.txids: dict[str, str] = {}

    # -- helpers -------------------------------------------------------------

    def log(self, msg: str) -> None:
        self._log(f"[{time.monotonic() - self._t0:6.0f}s] {msg}")

    def api(self) -> dict:
        r = self.http.get(f"{self.site}/api/c/{self.slug}")
        if r.status_code != 200:
            raise E2EError(f"site answered HTTP {r.status_code} for /api/c/{self.slug}")
        data = r.json()
        if not data.get("state"):
            raise E2EError(f"site has no state for the campaign: {data.get('error')}")
        return data

    def request(self, body: dict) -> dict:
        r = self.http.post(f"{self.site}/api/c/{self.slug}/request", json=body)
        if r.status_code != 200:
            raise E2EError(f"payment request refused (HTTP {r.status_code}): {r.text[:200]}")
        return r.json()

    def wait(self, what: str, pred: Callable[[dict], bool]) -> dict:
        deadline = time.monotonic() + self.plan.step_timeout
        last_error = None
        while True:
            try:
                data = self.api()
                if pred(data):
                    self.log(f"ok: {what} (block {data['state'].get('tip_height')})")
                    return data
            except (E2EError, httpx.HTTPError, KeyError, ValueError) as exc:
                last_error = exc
            if time.monotonic() > deadline:
                hint = f" (last error: {last_error})" if last_error else ""
                raise E2EError(f"timed out waiting for: {what}{hint}")
            self._sleep(self.plan.poll)

    def pay(self, label: str, zecd: Zecd, wallet: str | None, uri: str) -> str:
        """Pay a ZIP 321 request, retrying while the wallet waits for confirmations."""
        req = p.parse_payment_uri(uri)
        amount = p.format_zec(req.amount_zat or 0)
        deadline = time.monotonic() + self.plan.step_timeout
        said = None
        while True:
            try:
                txid = zecd.send(wallet, req.address, amount, req.memo)
                self.txids[label] = txid
                self.log(f"sent {label}: {amount} ZEC, tx {txid}")
                return txid
            except BackendError as exc:
                if exc.code != -6 or time.monotonic() > deadline:
                    raise E2EError(f"{label}: wallet refused the send: {exc}") from exc
                note = str(exc).split(";")[-1].strip()
                if note != said:
                    self.log(f"{label}: waiting for spendable funds ({note})")
                    said = note
                self._sleep(self.plan.poll)

    # -- the scenario --------------------------------------------------------

    def run(self, save_fixture: str | None = None) -> dict:
        plan = self.plan
        data = self.api()
        c, st = data["campaign"], data["state"]
        address, cid = c["address"], c["cid"]
        base = {k: st[k] for k in ("raised_zat", "spent_zat", "fees_zat")}
        self.log(f"campaign {self.slug}: raised {p.format_zec(st['raised_zat'])} ZEC, "
                 f"spent {p.format_zec(st['spent_zat'])} ZEC, block {st['tip_height']}")
        donor_address = self.donor.new_address(self.donor_wallet)

        sk = Ed25519PrivateKey.generate()
        pk = p.b64url_encode(sk.public_key().public_bytes_raw())

        # 1. A donation tagged with a fresh donor key, through the site's request API.
        req = self.request({"type": "donation", "amount": p.format_zec(plan.donation_zat),
                            "message": "Adal live check", "pk": pk})
        tx_d = self.pay("donation", self.donor, self.donor_wallet, req["uri"])
        self.wait("donation shown with its donor key", lambda d: any(
            x["txid"] == tx_d and x["pk"] == pk and not x["pending"] for x in d["state"]["donations"]))

        def organizer_pay(label: str, to: str, zat: int, memo: str | None) -> str:
            return self.pay(label, self.organizer, self.organizer_wallet, p.payment_uri(to, zat, memo))

        # 2. Claim the page from the campaign wallet.
        if not self.api()["campaign"]["verified"]:
            organizer_pay("claim", address, ORGANIZER_ZAT, p.memo_claim(self.slug))
            self.wait("organizer verified", lambda d: d["campaign"]["verified"])

        # 3. A proposal.
        st = self.api()["state"]
        pid = max([x["pid"] for x in st["proposals"]] + [0]) + 1
        close = (st["tip_height"] or 0) + plan.close_blocks
        organizer_pay("proposal", address, ORGANIZER_ZAT, p.memo_proposal(
            pid, close, "Live check: does Adal work on this chain?", ["Yes", "No"]))
        self.wait(f"proposal #{pid} open", lambda d: any(
            x["pid"] == pid and x["status"] == "open" for x in d["state"]["proposals"]))

        # 4. A vote, signed exactly as the browser signs it.
        seq = max(1, int(time.time()) - SEQ_EPOCH)
        vote = p.parse_memo(p.sign_vote(sk, cid, pid, 1, seq))
        assert isinstance(vote, p.Vote)
        req = self.request({"type": "vote", "pk": pk, "pid": pid, "choice": 1, "seq": seq,
                            "sig": p.b64url_encode(vote.sig)})
        self.pay("vote", self.donor, self.donor_wallet, req["uri"])
        weight = plan.donation_zat + VOTE_ZAT
        self.wait("vote counted with the donor's weight", lambda d: any(
            x["pid"] == pid and x["options"][0]["voters"] >= 1 and x["options"][0]["weight_zat"] >= weight
            for x in d["state"]["proposals"]))

        # 5. News.
        tx_n = organizer_pay("news", address, ORGANIZER_ZAT, p.memo_news("Live check: news from the campaign wallet"))
        self.wait("news shown", lambda d: any(x["txid"] == tx_n and not x["pending"] for x in d["state"]["news"]))

        # 6. A spend explained in its own memo, with a receipt hash.
        receipt = hashlib.sha256(b"Adal live check receipt").hexdigest()
        tx_s = organizer_pay("explained spend", donor_address, plan.spend_zat,
                             p.memo_spend(pid, receipt, "Live check: explained spend"))
        self.wait("spend shown as explained", lambda d: any(
            x["txid"] == tx_s and x["explained"] is True and not x["pending"] for x in d["state"]["spends"]))

        # 7. A spend with no memo: it must be flagged.
        tx_u = organizer_pay("silent spend", donor_address, plan.unexplained_zat, None)
        self.wait("silent spend flagged", lambda d: any(
            x["txid"] == tx_u and x["explained"] is False for x in d["state"]["spends"])
            and "unexplained_spends" in d["state"]["warnings"])

        # 8. Explain it afterwards.
        organizer_pay("explanation", address, ORGANIZER_ZAT,
                      p.memo_explain(tx_u, None, None, "Live check: explained afterwards"))
        final = self.wait("late explanation accepted and balance checked", lambda d: any(
            x["txid"] == tx_u and x["explained"] is True and x["explained_later"] for x in d["state"]["spends"])
            and d["state"]["balance_checked"])

        st = final["state"]
        checks = {
            "raised grew by the donation and the vote":
                st["raised_zat"] - base["raised_zat"] == plan.donation_zat + VOTE_ZAT,
            "spent grew by both spends": st["spent_zat"] - base["spent_zat"] == plan.spend_zat + plan.unexplained_zat,
            "fees were counted": st["fees_zat"] > base["fees_zat"],
            # The wallet balance leaves out notes too small to spend (dust); so does the expectation.
            "balance matches the history": st["balance_zat"] == st["expected_balance_zat"] - st["dust_zat"],
            "no hidden outflow": st["hidden_outflow_zat"] == 0,
            "no warnings left": not st["warnings"],
        }
        for name, ok in checks.items():
            self.log(("PASS " if ok else "FAIL ") + name)
        result = {"ok": all(checks.values()), "checks": checks, "txids": self.txids}
        if save_fixture:
            self.save_fixture(save_fixture, final)
            self.log(f"saved fixture {save_fixture}")
        return result

    def save_fixture(self, path: str, data: dict | None = None) -> None:
        """Store the raw wallet history and the site's state for regression tests."""
        data = data or self.api()
        r = self.http.get(f"{self.site}/api/c/{self.slug}/history")
        r.raise_for_status()
        c = data["campaign"]
        fixture: dict[str, Any] = {
            "source": f"{self.site}/api/c/{self.slug}",
            "captured_at": int(time.time()),
            "cid": c["cid"],
            "slug": c["slug"],
            "addresses": [c["address"]],
            "history": r.json(),
            "state": data["state"],
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(fixture, f, indent=1, ensure_ascii=False)
            f.write("\n")

"""Public report of a campaign: a ledger for CSV and print, and an Atom feed.

Everything here is derived from the tally `State`, so it is exactly as
checkable as the campaign page: anyone with the viewing key gets the same rows.
The ledger balances by construction: income - spends - fees = expected balance.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from xml.sax.saxutils import escape, quoteattr

from . import protocol as p
from .i18n import Texts
from .tally import State

KZ_TZ = timezone(timedelta(hours=5))


@dataclass
class Row:
    time: int
    height: int | None
    txid: str
    direction: str  # "in" | "out"
    kind: str  # donation | vote | spend | fee
    zat: int
    counterparty: str  # donor key fingerprint, recipient address, or ""
    text: str  # donor message, spend description, raw memo, or fee note
    proposal: int | None
    receipt: str
    status: str  # mined | pending | explained | explained_later | unexplained | checking

    @property
    def signed_zat(self) -> int:
        return self.zat if self.direction == "in" else -self.zat


def ledger(st: State) -> list[Row]:
    """Every movement of money, oldest first; pending ones last."""
    rows: list[Row] = []
    for d in st.donations:
        rows.append(Row(d.time, d.height, d.txid, "in", d.kind, d.zat, f"#{d.fp}" if d.fp else "",
                        d.message or "", None, "", "pending" if d.pending else "mined"))
    for s in st.spends:
        if s.pending:
            status = "pending"
        elif s.explained is None:
            status = "checking"
        elif s.explained and s.explained_later:
            status = "explained_later"
        else:
            status = "explained" if s.explained else "unexplained"
        rows.append(Row(s.time, s.height, s.txid, "out", "spend", s.zat, s.recipient or "",
                        s.description or s.memo or "", s.pid, s.receipt or "", status))
    for o in st.organizer_txs:
        if o.fee_zat and not o.pending:
            rows.append(Row(o.time, o.height, o.txid, "out", "fee", o.fee_zat, "", ", ".join(o.kinds),
                            None, "", "mined"))
    rows.sort(key=lambda r: (r.height is None, r.height or 0, r.time, r.direction != "in", r.kind == "fee"))
    return rows


def _iso(ts: int | None) -> str:
    return datetime.fromtimestamp(ts, KZ_TZ).isoformat() if ts else ""


CSV_COLUMNS = ["date", "block", "txid", "direction", "kind", "amount_zec", "amount_zat", "counterparty",
               "text", "proposal", "receipt_sha256", "status"]


def to_csv(st: State) -> str:
    """RFC 4180 CSV with a UTF-8 BOM, so spreadsheet programs read Cyrillic and Kazakh text."""
    buf = io.StringIO()
    buf.write("﻿")
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(CSV_COLUMNS)
    for r in ledger(st):
        amount = p.format_zec(r.zat)
        w.writerow([_iso(r.time), r.height or "", r.txid, r.direction, r.kind,
                    amount if r.direction == "in" else "-" + amount, r.signed_zat, _csv_safe(r.counterparty),
                    _csv_safe(r.text), r.proposal or "", _csv_safe(r.receipt), r.status])
    return buf.getvalue()


def _csv_safe(text: str) -> str:
    """Memo text is written by strangers: keep spreadsheets from reading it as a formula."""
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def atom(st: State, *, slug: str, title: str, page_url: str, feed_url: str, t: Texts) -> str:
    """News, spends and votes as an Atom feed (Telegram channels can repost it with any RSS bot)."""
    entries: list[tuple[int, str, str, str]] = []  # (time, id, title, text)
    for n in st.news:
        if not n.pending:
            entries.append((n.time, f"{n.txid}:news", t.feed_news, n.text))
    for s in st.spends:
        if s.pending:
            continue
        if s.explained:
            text = s.description or ""
            if s.explained_later:
                text += " · " + t.f("spend_later", h=s.explained_later)
        else:
            text = t.spend_unexplained if s.explained is False else t.spend_checking
        entries.append((s.time, f"{s.txid}:spend", t.f("feed_spend", x=p.format_zec(s.zat)), text))
    for pr in st.proposals:
        if pr.status == "pending":
            continue
        opts = "; ".join(f"{o.n}. {o.text}: {p.format_zec(o.weight_zat)} ZEC" for o in pr.options)
        state = t.closed if pr.status == "closed" else t.open
        entries.append((pr.time, f"{pr.txid}:proposal", t.f("feed_proposal", n=pr.pid, q=pr.question),
                        f"{state}. {opts}"))
    entries.sort(key=lambda e: e[0], reverse=True)
    updated = entries[0][0] if entries else 0

    def ts(x: int) -> str:
        return datetime.fromtimestamp(x or 0, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    out = ['<?xml version="1.0" encoding="utf-8"?>',
           '<feed xmlns="http://www.w3.org/2005/Atom">',
           f"<title>{escape(title)}</title>",
           f'<link rel="alternate" href={quoteattr(page_url)}/>',
           f'<link rel="self" href={quoteattr(feed_url)}/>',
           f"<id>urn:adal:{st.cid}</id>",
           f"<updated>{ts(updated)}</updated>",
           "<author><name>Adal</name></author>"]
    for when, eid, etitle, text in entries[:50]:
        out += ["<entry>",
                f"<title>{escape(etitle)}</title>",
                f'<link rel="alternate" href={quoteattr(page_url)}/>',
                f"<id>urn:adal:{st.cid}:{escape(eid)}</id>",
                f"<updated>{ts(when)}</updated>",
                f"<content type=\"text\">{escape(text)}</content>",
                "</entry>"]
    out.append("</feed>")
    return "\n".join(out) + "\n"

"""Adal on-chain protocol, version 1.

Adal keeps no hidden state. A campaign page is computed from the history of
the campaign wallet, which anyone holding the wallet's Unified Full Viewing
Key (UFVK) can read. Adal messages travel in ZIP 302 text memos:

    sender     memo                                                    meaning
    ---------  ------------------------------------------------------  ----------------------------------
    organizer  ADAL1 C <slug>                                          this campaign page is my wallet
    organizer  ADAL1 N <text>                                          a public update from the organizer
    organizer  ADAL1 P <pid> <close_height> <question>|<opt1>|<opt2>.. a vote among donors
    organizer  ADAL1 S <pid|-> <sha256|-> <description>                what this payment was for
    organizer  ADAL1 E <txid> <pid|-> <sha256|-> <description>         what an earlier payment was for
    donor      ADAL1 D <pk> [public message]                           a donation tagged with a voting key
    donor      ADAL1 V <pid> <choice> <seq> <pk> <sig>                 a signed vote

Organizer messages count only inside transactions that spend the campaign
wallet's notes, so only the holder of the spending key can write them.
Donor messages arrive as ordinary incoming payments.

Protocol tokens are printable ASCII: the Applied Zcash wallet survey
(November 2026) found that every wallet sends one line of printable ASCII
unchanged. Free text (messages, descriptions, questions) comes last, so a
wallet that mangles non-ASCII text cannot break the parsing of the tokens.
"""

from __future__ import annotations

import base64
import hashlib
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from urllib.parse import quote

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

PREFIX = "ADAL1"
MEMO_MAX_BYTES = 512
ZAT_PER_ZEC = 100_000_000
MAX_MONEY_ZAT = 21_000_000 * ZAT_PER_ZEC

MAX_OPTIONS = 8
MAX_OPTION_CHARS = 80
MAX_QUESTION_CHARS = 200

_SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{1,38}[a-z0-9])$")
_INT_RE = re.compile(r"^[1-9][0-9]{0,8}$")
_B64URL_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_ADDRESS_RE = re.compile(r"(?:u(?:test|regtest)?1|zs1|ztestsapling1|zregtestsapling1|t[13m2])[A-Za-z0-9]{18,500}")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


class ProtocolError(ValueError):
    """A memo or payment request that breaks the Adal grammar."""


# ---------------------------------------------------------------------------
# Message types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Claim:
    """Organizer: "the campaign page <slug> is backed by this wallet"."""

    slug: str


@dataclass(frozen=True)
class News:
    """Organizer: a public update, provably written by the wallet owner."""

    text: str


@dataclass(frozen=True)
class Proposal:
    """Organizer: a question for donors. Votes count up to close_height."""

    pid: int
    close_height: int
    question: str
    options: tuple[str, ...]


@dataclass(frozen=True)
class SpendNote:
    """Organizer: the purpose of an outgoing payment."""

    pid: int | None
    receipt: str | None  # sha256 hex of a receipt or invoice file
    description: str


@dataclass(frozen=True)
class Explain:
    """Organizer: the purpose of an earlier outgoing payment, given later.

    Needed for payments to transparent addresses (they cannot carry a memo)
    and for a forgotten memo. The delay stays visible on the page.
    """

    txid: str
    pid: int | None
    receipt: str | None
    description: str


@dataclass(frozen=True)
class DonationTag:
    """Donor: a donation credited to a voting key."""

    pk: bytes
    message: str


@dataclass(frozen=True)
class Vote:
    """Donor: a vote signed with the voting key."""

    pid: int
    choice: int  # 1-based option number
    seq: int  # a later vote with a higher seq replaces an earlier one
    pk: bytes
    sig: bytes


@dataclass(frozen=True)
class Invalid:
    """A memo that starts with the Adal prefix but breaks the grammar."""

    reason: str


Message = Claim | News | Proposal | SpendNote | Explain | DonationTag | Vote
ORGANIZER_TYPES = (Claim, News, Proposal, SpendNote, Explain)
DONOR_TYPES = (DonationTag, Vote)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def b64url_decode(text: str) -> bytes:
    if not _B64URL_RE.match(text):
        raise ProtocolError("not base64url")
    if len(text) % 4 == 1:
        raise ProtocolError("bad base64url length")
    data = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    if b64url_encode(data) != text:
        # Reject non-canonical encodings so one key has one spelling.
        raise ProtocolError("non-canonical base64url")
    return data


def campaign_id(ufvk: str) -> str:
    """Short public identifier of a campaign, bound into every vote signature.

    It stops a vote cast in one campaign from being replayed in another.
    """
    return hashlib.sha256(ufvk.strip().encode("ascii")).hexdigest()[:16]


def clean_text(text: str, limit: int | None = None) -> str:
    """Free text on one line: control characters become spaces."""
    text = _CONTROL_RE.sub(" ", text).strip()
    text = re.sub(r" {2,}", " ", text)
    if limit is not None and len(text) > limit:
        raise ProtocolError(f"text longer than {limit} characters")
    return text


def _int(token: str, what: str) -> int:
    if not _INT_RE.match(token):
        raise ProtocolError(f"bad {what}")
    return int(token)


def _pk(token: str) -> bytes:
    pk = b64url_decode(token)
    if len(pk) != 32:
        raise ProtocolError("voting key must be 32 bytes")
    return pk


def _check_size(memo: str) -> str:
    if len(memo.encode("utf-8")) > MEMO_MAX_BYTES:
        raise ProtocolError(f"memo longer than {MEMO_MAX_BYTES} bytes")
    return memo


def pk_fingerprint(pk: bytes) -> str:
    """Short label for a voting key, shown instead of any identity."""
    return b64url_encode(pk)[:6]


# ---------------------------------------------------------------------------
# Building memos
# ---------------------------------------------------------------------------


def memo_claim(slug: str) -> str:
    if not _SLUG_RE.match(slug):
        raise ProtocolError("bad slug")
    return f"{PREFIX} C {slug}"


def memo_news(text: str) -> str:
    text = clean_text(text)
    if not text:
        raise ProtocolError("empty update")
    return _check_size(f"{PREFIX} N {text}")


def memo_proposal(pid: int, close_height: int, question: str, options: list[str]) -> str:
    question = clean_text(question, MAX_QUESTION_CHARS)
    opts = [clean_text(o, MAX_OPTION_CHARS) for o in options]
    _validate_proposal(pid, close_height, question, opts)
    return _check_size(f"{PREFIX} P {pid} {close_height} {question}|{'|'.join(opts)}")


def memo_spend(pid: int | None, receipt: str | None, description: str) -> str:
    description = clean_text(description)
    if not description:
        raise ProtocolError("empty description")
    if pid is not None and not (1 <= pid <= 999_999_999):
        raise ProtocolError("bad proposal id")
    if receipt is not None and not _HEX64_RE.match(receipt):
        raise ProtocolError("receipt must be a sha256 hex digest")
    ref = str(pid) if pid is not None else "-"
    return _check_size(f"{PREFIX} S {ref} {receipt or '-'} {description}")


def memo_explain(txid: str, pid: int | None, receipt: str | None, description: str) -> str:
    if not _HEX64_RE.match(txid):
        raise ProtocolError("bad txid")
    body = memo_spend(pid, receipt, description)[len(PREFIX) + 3:]
    return _check_size(f"{PREFIX} E {txid} {body}")


def memo_donation(pk: bytes, message: str = "") -> str:
    if len(pk) != 32:
        raise ProtocolError("voting key must be 32 bytes")
    message = clean_text(message)
    memo = f"{PREFIX} D {b64url_encode(pk)}"
    if message:
        memo += f" {message}"
    return _check_size(memo)


def vote_message(cid: str, pid: int, choice: int, seq: int) -> bytes:
    """The exact bytes a donor signs for a vote."""
    return f"{PREFIX} VOTE {cid} {pid} {choice} {seq}".encode("ascii")


def memo_vote(pid: int, choice: int, seq: int, pk: bytes, sig: bytes) -> str:
    if len(pk) != 32 or len(sig) != 64:
        raise ProtocolError("bad key or signature length")
    for value, what in ((pid, "proposal id"), (choice, "choice"), (seq, "sequence")):
        if not (1 <= value <= 999_999_999):
            raise ProtocolError(f"bad {what}")
    return f"{PREFIX} V {pid} {choice} {seq} {b64url_encode(pk)} {b64url_encode(sig)}"


def sign_vote(sk: Ed25519PrivateKey, cid: str, pid: int, choice: int, seq: int) -> str:
    """Build a complete vote memo (used by the CLI, the demo and the tests)."""
    pk = sk.public_key().public_bytes_raw()
    sig = sk.sign(vote_message(cid, pid, choice, seq))
    return memo_vote(pid, choice, seq, pk, sig)


def verify_vote(cid: str, vote: Vote) -> bool:
    try:
        Ed25519PublicKey.from_public_bytes(vote.pk).verify(
            vote.sig, vote_message(cid, vote.pid, vote.choice, vote.seq)
        )
        return True
    except (InvalidSignature, ValueError):
        return False


# ---------------------------------------------------------------------------
# Donation proofs: selective disclosure by the donor
# ---------------------------------------------------------------------------

PROOF_PREFIX = "adalproof1"
_CID_RE = re.compile(r"^[0-9a-f]{16}$")
_TXID_RE = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True)
class Proof:
    """A donor shows one person that their donor key made a given donation."""

    cid: str
    txid: str
    zat: int
    pk: bytes
    sig: bytes


def proof_message(cid: str, txid: str, zat: int) -> bytes:
    return f"{PREFIX} PROOF {cid} {txid} {zat}".encode("ascii")


def make_proof(sk: Ed25519PrivateKey, cid: str, txid: str, zat: int) -> str:
    pk = sk.public_key().public_bytes_raw()
    sig = sk.sign(proof_message(cid, txid, zat))
    return ".".join([PROOF_PREFIX, cid, txid, str(zat), b64url_encode(pk), b64url_encode(sig)])


def parse_proof(token: str) -> Proof:
    parts = token.strip().split(".")
    if len(parts) != 6 or parts[0] != PROOF_PREFIX:
        raise ProtocolError("not an Adal donation proof")
    _, cid, txid, zat, pk, sig = parts
    if not _CID_RE.match(cid) or not _TXID_RE.match(txid) or not zat.isdigit() or zat.startswith("0"):
        raise ProtocolError("malformed proof")
    amount = int(zat)
    if not 0 < amount <= MAX_MONEY_ZAT:
        raise ProtocolError("malformed proof")
    pk_bytes = _pk(pk)
    sig_bytes = b64url_decode(sig)
    if len(sig_bytes) != 64:
        raise ProtocolError("malformed proof")
    return Proof(cid, txid, amount, pk_bytes, sig_bytes)


def verify_proof(proof: Proof) -> bool:
    try:
        Ed25519PublicKey.from_public_bytes(proof.pk).verify(proof.sig, proof_message(proof.cid, proof.txid, proof.zat))
        return True
    except (InvalidSignature, ValueError):
        return False


def _validate_proposal(pid: int, close_height: int, question: str, options: list[str]) -> None:
    if not (1 <= pid <= 999_999_999):
        raise ProtocolError("bad proposal id")
    if not (1 <= close_height <= 999_999_999):
        raise ProtocolError("bad close height")
    if not question:
        raise ProtocolError("empty question")
    if not (2 <= len(options) <= MAX_OPTIONS):
        raise ProtocolError(f"a proposal needs 2 to {MAX_OPTIONS} options")
    for text in [question, *options]:
        if "|" in text:
            raise ProtocolError("'|' is reserved as the option separator")
    for option in options:
        if not option:
            raise ProtocolError("empty option")
        if len(option) > MAX_OPTION_CHARS:
            raise ProtocolError("option too long")
    if len(question) > MAX_QUESTION_CHARS:
        raise ProtocolError("question too long")


# ---------------------------------------------------------------------------
# Parsing memos
# ---------------------------------------------------------------------------


def parse_memo(memo: str | None) -> Message | Invalid | None:
    """Parse a memo. None means "not an Adal message" (plain text or no memo)."""
    if not memo:
        return None
    text = memo.strip()
    if not (text == PREFIX or text.startswith(PREFIX + " ")):
        return None
    if len(text.encode("utf-8")) > MEMO_MAX_BYTES:
        return Invalid("memo too long")
    if "\n" in text or "\r" in text:
        return Invalid("an Adal memo is one line")
    parts = text.split(" ", 2)
    if len(parts) < 3:
        return Invalid("missing fields")
    kind, rest = parts[1], parts[2]
    try:
        if kind == "C":
            if not _SLUG_RE.match(rest):
                raise ProtocolError("bad slug")
            return Claim(rest)
        if kind == "N":
            text = clean_text(rest)
            if not text:
                raise ProtocolError("empty update")
            return News(text)
        if kind == "P":
            fields = rest.split(" ", 2)
            if len(fields) != 3:
                raise ProtocolError("missing fields")
            pid = _int(fields[0], "proposal id")
            close_height = _int(fields[1], "close height")
            pieces = [clean_text(p) for p in fields[2].split("|")]
            question, options = pieces[0], pieces[1:]
            _validate_proposal(pid, close_height, question, options)
            return Proposal(pid, close_height, question, tuple(options))
        if kind == "S":
            return SpendNote(*_spend_fields(rest))
        if kind == "E":
            txid, _, tail = rest.partition(" ")
            if not _HEX64_RE.match(txid):
                raise ProtocolError("bad txid")
            return Explain(txid, *_spend_fields(tail))
        if kind == "D":
            fields = rest.split(" ", 1)
            pk = _pk(fields[0])
            message = clean_text(fields[1]) if len(fields) > 1 else ""
            return DonationTag(pk, message)
        if kind == "V":
            fields = rest.split(" ")
            if len(fields) != 5:
                raise ProtocolError("a vote has 5 fields")
            pid = _int(fields[0], "proposal id")
            choice = _int(fields[1], "choice")
            seq = _int(fields[2], "sequence")
            pk = _pk(fields[3])
            sig = b64url_decode(fields[4])
            if len(sig) != 64:
                raise ProtocolError("signature must be 64 bytes")
            return Vote(pid, choice, seq, pk, sig)
        return Invalid(f"unknown message type {kind!r}")
    except ProtocolError as exc:
        return Invalid(str(exc))


def _spend_fields(rest: str) -> tuple[int | None, str | None, str]:
    fields = rest.split(" ", 2)
    if len(fields) != 3:
        raise ProtocolError("missing fields")
    pid = None if fields[0] == "-" else _int(fields[0], "proposal id")
    receipt = None if fields[1] == "-" else fields[1]
    if receipt is not None and not _HEX64_RE.match(receipt):
        raise ProtocolError("bad receipt hash")
    description = clean_text(fields[2])
    if not description:
        raise ProtocolError("empty description")
    return pid, receipt, description


def decode_memo(memo_hex: str | None, memo_str: str | None) -> str | None:
    """Text of a ZIP 302 memo from zecd's memo/memoStr fields.

    Returns None for "no memo" and for binary (non-text) memos.
    """
    if memo_str is not None:
        return memo_str.rstrip("\x00") or None
    if not memo_hex:
        return None
    try:
        raw = bytes.fromhex(memo_hex)
    except ValueError:
        return None
    if not raw or raw[0] > 0xF4:  # 0xF5..0xFF: not a text memo (ZIP 302)
        return None
    return raw.rstrip(b"\x00").decode("utf-8", errors="replace") or None


# ---------------------------------------------------------------------------
# ZIP 321 payment requests
# ---------------------------------------------------------------------------


def format_zec(zat: int) -> str:
    """Zatoshi to a ZIP 321 decimal amount: no exponent, no trailing zeros."""
    if zat < 0 or zat > MAX_MONEY_ZAT:
        raise ProtocolError("amount out of range")
    whole, frac = divmod(zat, ZAT_PER_ZEC)
    if frac == 0:
        return str(whole)
    return f"{whole}.{frac:08d}".rstrip("0")


def parse_zec(text: str) -> int:
    """Decimal ZEC (up to 8 places) to zatoshi."""
    text = text.strip()
    if len(text) > 64 or not re.match(r"^[0-9]+(\.[0-9]{1,8})?$", text):
        raise ProtocolError("bad amount")
    try:
        zat = int(Decimal(text) * ZAT_PER_ZEC)
    except InvalidOperation as exc:  # pragma: no cover - guarded by the regex
        raise ProtocolError("bad amount") from exc
    if zat > MAX_MONEY_ZAT:
        raise ProtocolError("amount out of range")
    return zat


def payment_uri(address: str, amount_zat: int | None = None, memo: str | None = None) -> str:
    """A single-payment ZIP 321 URI.

    Only address, amount and memo are used: the Applied Zcash survey found
    wallets that ignore or reject extra payments and parameters.
    """
    if not _ADDRESS_RE.fullmatch(address):
        raise ProtocolError("bad address")
    if memo and address[0] == "t":
        raise ProtocolError("a transparent address cannot receive a memo")
    params = []
    if amount_zat is not None:
        if amount_zat <= 0:
            raise ProtocolError("some wallets refuse a zero amount")
        params.append("amount=" + format_zec(amount_zat))
    if memo:
        params.append("memo=" + b64url_encode(_check_size(memo).encode("utf-8")))
    return f"zcash:{address}" + ("?" + "&".join(params) if params else "")


@dataclass(frozen=True)
class PaymentRequest:
    address: str
    amount_zat: int | None
    memo: str | None


def parse_payment_uri(uri: str) -> PaymentRequest:
    """Parse a single-payment ZIP 321 URI (used by the demo chain and tests)."""
    # Deliberately accept only the unambiguous single-payment subset we emit.
    # General URL decoders accept escapes in amounts and silently merge fields.
    if not uri.startswith("zcash:") or len(uri) > 2048:
        raise ProtocolError("invalid Zcash request")
    address, sep, query = uri[6:].partition("?")
    fields: dict[str, str] = {}
    for item in query.split("&") if sep else ():
        key, eq, value = item.partition("=")
        if not eq or key not in {"amount", "memo"} or key in fields or not value:
            raise ProtocolError("unsupported or duplicate payment field")
        fields[key] = value
    amount = None
    if "amount" in fields:
        raw = fields["amount"]
        if raw != raw.strip():
            raise ProtocolError("bad amount")
        amount = parse_zec(raw)
    memo = None
    if "memo" in fields:
        try:
            memo = b64url_decode(fields["memo"]).decode("utf-8")
        except UnicodeError as exc:
            raise ProtocolError("expected a UTF-8 memo") from exc
    payment_uri(address, amount, memo)  # same structural checks in both directions
    return PaymentRequest(address, amount, memo)


def quote_text(text: str) -> str:
    return quote(text, safe="")

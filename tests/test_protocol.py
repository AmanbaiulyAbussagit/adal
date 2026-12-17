import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from adal import protocol as p

SK = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
PK = SK.public_key().public_bytes_raw()
CID = p.campaign_id("uview1example")


# -- ZIP 321 ---------------------------------------------------------------


def test_zip321_memo_matches_spec_vector():
    # ZIP 321 example: memo "This is a simple memo." -> VGhpcyBpcyBhIHNpbXBsZSBtZW1vLg
    uri = p.payment_uri("ztestsapling10yy2ex5dcqkclhc7z7yrnjq2z6feyjad56ptwlfgmy77dmaqqrl9gyhprdx59qgmsnyfska2kez",
                        100_000_000, "This is a simple memo.")
    assert uri == ("zcash:ztestsapling10yy2ex5dcqkclhc7z7yrnjq2z6feyjad56ptwlfgmy77dmaqqrl9gyhprdx59qgmsnyfska2kez"
                   "?amount=1&memo=VGhpcyBpcyBhIHNpbXBsZSBtZW1vLg")


@pytest.mark.parametrize("zat,text", [(1, "0.00000001"), (10_000, "0.0001"), (123_456_000_000, "1234.56"),
                                      (100_000_000, "1"), (0, "0")])
def test_format_and_parse_zec(zat, text):
    assert p.format_zec(zat) == text
    assert p.parse_zec(text) == zat


@pytest.mark.parametrize("bad", ["", "1e3", "-1", "0.000000001", "1,5", "21000001"])
def test_parse_zec_rejects(bad):
    with pytest.raises(p.ProtocolError):
        p.parse_zec(bad)


def test_payment_uri_roundtrip_utf8_memo():
    memo = p.memo_donation(PK, "Удачи, держитесь!")
    uri = p.payment_uri("u1" + "a" * 60, 2_500_000, memo)
    req = p.parse_payment_uri(uri)
    assert (req.amount_zat, req.memo) == (2_500_000, memo)


def test_payment_uri_refuses_zero_amount_and_memo_to_transparent():
    with pytest.raises(p.ProtocolError):
        p.payment_uri("u1" + "a" * 60, 0)
    with pytest.raises(p.ProtocolError):
        p.payment_uri("t1" + "A" * 33, 1000, "hello")


def test_memo_size_limit():
    with pytest.raises(p.ProtocolError):
        p.memo_donation(PK, "я" * 300)  # 600 bytes of UTF-8


# -- memo grammar ----------------------------------------------------------


def test_roundtrip_all_types():
    assert p.parse_memo(p.memo_claim("dog-shelter")) == p.Claim("dog-shelter")
    assert p.parse_memo(p.memo_news("Купили корм")) == p.News("Купили корм")
    assert p.parse_memo(p.memo_proposal(1, 3_700_000, "На что потратить?", ["Корм", "Лекарства"])) == \
        p.Proposal(1, 3_700_000, "На что потратить?", ("Корм", "Лекарства"))
    h = "ab" * 32
    assert p.parse_memo(p.memo_spend(1, h, "Корм 200 кг")) == p.SpendNote(1, h, "Корм 200 кг")
    assert p.parse_memo(p.memo_spend(None, None, "Аренда")) == p.SpendNote(None, None, "Аренда")
    assert p.parse_memo(p.memo_explain("cd" * 32, None, h, "Оплата клинике")) == \
        p.Explain("cd" * 32, None, h, "Оплата клинике")
    assert p.parse_memo(p.memo_donation(PK, "привет")) == p.DonationTag(PK, "привет")
    vote = p.parse_memo(p.sign_vote(SK, CID, 1, 2, 1))
    assert isinstance(vote, p.Vote) and vote.pk == PK and (vote.pid, vote.choice, vote.seq) == (1, 2, 1)


def test_protocol_tokens_are_ascii():
    for memo in (p.memo_claim("abc"), p.sign_vote(SK, CID, 3, 1, 7), p.memo_donation(PK)):
        assert memo.isascii() and memo.isprintable()


@pytest.mark.parametrize("memo", [None, "", "thanks!", "ADAL10 C x", "adal1 C abc"])
def test_non_adal_memos(memo):
    assert p.parse_memo(memo) is None


@pytest.mark.parametrize("memo", [
    "ADAL1", "ADAL1 C", "ADAL1 C Bad_Slug", "ADAL1 X something",
    "ADAL1 P 1 3700000 Only question", "ADAL1 P 0 3700000 Q|a|b", "ADAL1 P 01 3700000 Q|a|b",
    "ADAL1 P 1 3700000 Q|a|", "ADAL1 P 1 3700000 Q|1|2|3|4|5|6|7|8|9",
    "ADAL1 S 1 nothex desc", "ADAL1 S 1 - ", "ADAL1 E short - - d",
    "ADAL1 D tooshort", "ADAL1 D " + "A" * 44,
    "ADAL1 V 1 1 1 abc def", "ADAL1 V 1 1 1", "ADAL1 C abc\nxyz",
])
def test_invalid_adal_memos(memo):
    assert isinstance(p.parse_memo(memo), p.Invalid)


def test_non_canonical_base64_key_rejected():
    good = p.b64url_encode(PK)
    # Flip the unused low bits of the last character: same bytes, other spelling.
    last = good[-1]
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    alt = alphabet[alphabet.index(last) ^ 1]
    assert isinstance(p.parse_memo(f"ADAL1 D {good[:-1]}{alt}"), p.Invalid)


def test_control_characters_flattened():
    msg = p.parse_memo("ADAL1 N line one\tand\x07 two")
    assert msg == p.News("line one and two")


# -- signatures ------------------------------------------------------------


def test_vote_signature_binds_every_field():
    vote = p.parse_memo(p.sign_vote(SK, CID, 1, 2, 5))
    assert p.verify_vote(CID, vote)
    for changed in (
        p.Vote(1, 1, 5, vote.pk, vote.sig),      # other choice
        p.Vote(2, 2, 5, vote.pk, vote.sig),      # other proposal
        p.Vote(1, 2, 6, vote.pk, vote.sig),      # other seq
    ):
        assert not p.verify_vote(CID, changed)
    assert not p.verify_vote(p.campaign_id("uview1other"), vote)  # replay in another campaign
    other = Ed25519PrivateKey.generate().public_key().public_bytes_raw()
    assert not p.verify_vote(CID, p.Vote(1, 2, 5, other, vote.sig))


def test_decode_memo():
    assert p.decode_memo(None, "hello") == "hello"
    assert p.decode_memo("68656c6c6f" + "00" * 507, None) == "hello"
    assert p.decode_memo("f6" + "00" * 511, None) is None  # "no memo"
    assert p.decode_memo("ff" + "00" * 511, None) is None  # arbitrary data
    assert p.decode_memo(None, None) is None


def test_documented_vectors():
    """The vectors in docs/protocol.md."""
    cid = p.campaign_id("uview1example")
    assert cid == "900bdb46d1afc22f"
    assert p.b64url_encode(PK) == "A6EHv_POEL4dcN0Y50vAmWfk1jCbpQ1fHdyGZBJVMbg"
    assert p.sign_vote(SK, cid, 1, 2, 1) == (
        "ADAL1 V 1 2 1 A6EHv_POEL4dcN0Y50vAmWfk1jCbpQ1fHdyGZBJVMbg "
        "wH8l_x6AiEMwCilYG81DE8bnl3FoTEohx6T2wTw35Q5_71WAM3dhX3QSC8mJbjWdTtP0WYPOoXidIAdjYXKzBw")


def test_donation_proof_roundtrip_and_tampering():
    cid, txid = "900bdb46d1afc22f", "ab" * 32
    token = p.make_proof(SK, cid, txid, 5_000_000)
    proof = p.parse_proof(token)
    assert proof.pk == PK and proof.zat == 5_000_000 and p.verify_proof(proof)
    parts = token.split(".")
    for i, bad in [(3, "5000001"), (2, "cd" * 32), (1, "0" * 16)]:
        forged = parts.copy()
        forged[i] = bad
        assert not p.verify_proof(p.parse_proof(".".join(forged)))
    for junk in ["", "adalproof1", "adalproof1.x.y.z.w.v", token.replace("adalproof1", "adalproof2"),
                 ".".join(parts[:3] + ["0"] + parts[4:]), ".".join(parts[:3] + ["-5"] + parts[4:])]:
        with pytest.raises(p.ProtocolError):
            p.parse_proof(junk)

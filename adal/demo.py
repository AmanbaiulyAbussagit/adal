"""Seed data for the offline demo: one honest campaign and one with red flags."""

from __future__ import annotations

import hashlib

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from . import protocol as p
from .fakechain import FakeChain
from .store import Campaign, Store

ZEC = p.ZAT_PER_ZEC
VENDOR_BUILD = "u1demovendorbuild" + "7" * 50
VENDOR_FOOD = "u1demovendorfood" + "3" * 51
VET_TRANSPARENT = "t1DemoVetClinicTransparentAddr9"
UNKNOWN = "u1demounknown" + "9" * 54


def _key(n: int) -> Ed25519PrivateKey:
    return Ed25519PrivateKey.from_private_bytes(hashlib.sha256(f"adal-demo-donor-{n}".encode()).digest())


def _pk(n: int) -> bytes:
    return _key(n).public_key().public_bytes_raw()


def _campaign(chain: FakeChain, store: Store, slug: str, ufvk: str, **meta) -> Campaign:
    cid = p.campaign_id(ufvk)
    wallet = f"c-{cid}"
    chain.create_wallet(wallet, ufvk, chain.height - 10)
    address = chain.new_address(wallet)
    c = Campaign(slug=slug, ufvk=ufvk, birthday=chain.height - 10, wallet=wallet, address=address, **meta)
    store.add(c)
    return c


def seed(chain: FakeChain, store: Store) -> None:
    honest = _campaign(
        chain, store, "warm-winter-shelter", "uviewdemo1warmwintershelter2026",
        title="Тёплая зима для приюта «Верные друзья»",
        organizer="Приют «Верные друзья», Астана",
        description=(
            "В приюте живут 140 собак. Зимой в Астане до −35 °C, и старые вольеры не держат тепло.\n"
            "Собираем на утепление вольеров, корм и лечение. Каждая трата публикуется в мемо с хешем чека, "
            "а на что потратить деньги, решают сами доноры."
        ),
        goal_zat=3 * ZEC,
        deadline="2027-01-31",
    )
    w, cid = honest.wallet, honest.cid
    chain.self_send(w, 1000, p.memo_claim(honest.slug))
    chain.mine()
    for n, zat, msg in [
        (1, 50_000_000, "Держитесь! Спасибо за вашу работу"),
        (None, 20_000_000, None),
        (2, 30_000_000, "Сәттілік! Аман болыңыздар"),
        (3, 15_000_000, ""),
        (None, 10_000_000, "на корм"),
        (4, 25_000_000, "От выпускников ЕНУ"),
        (5, 40_000_000, ""),
    ]:
        memo = p.memo_donation(_pk(n), msg) if n else msg
        chain.receive(w, zat, memo)
        chain.mine()
    chain.self_send(w, 1000, p.memo_news("Спасибо всем! Открываем первое голосование: что купить в первую очередь."))
    chain.mine()
    chain.self_send(w, 1000, p.memo_proposal(
        1, chain.height + 30, "Что купить в первую очередь?",
        ["Корм на 3 месяца", "Утепление вольеров", "Стерилизация 10 собак"]))
    chain.mine()
    for n, choice, seq in [(1, 2, 1), (2, 1, 1), (3, 2, 1), (4, 3, 1), (4, 2, 2), (5, 2, 1)]:
        chain.receive(w, p.ZAT_PER_ZEC // 10_000, p.sign_vote(_key(n), cid, 1, choice, seq))
        chain.mine()
    chain.mine(30)
    chain.spend(w, VENDOR_BUILD, 90_000_000, p.memo_spend(
        1, hashlib.sha256(b"demo receipt: insulation").hexdigest(),
        "Утеплитель и доски для 12 вольеров, ТОО «СтройМаркет»"))
    chain.mine()
    chain.spend(w, VENDOR_FOOD, 30_000_000, p.memo_spend(
        None, hashlib.sha256(b"demo receipt: food").hexdigest(), "Корм 150 кг, ИП «Зоомир»"))
    chain.mine()
    vet_tx = chain.spend(w, VET_TRANSPARENT, 12_000_000, None)
    chain.mine(3)
    chain.self_send(w, 1000, p.memo_explain(
        vet_tx, None, hashlib.sha256(b"demo receipt: vet").hexdigest(),
        "Ветклиника «Айболит»: прививки 20 собакам (у клиники прозрачный адрес, мемо невозможно)"))
    chain.mine()
    chain.self_send(w, 1000, p.memo_news("Вольеры утеплены, фото и чеки — в нашем Telegram-канале."))
    chain.mine()
    chain.self_send(w, 1000, p.memo_proposal(
        2, chain.height + 2000, "Как потратить остаток?", ["Корм на зиму", "Лечение и стерилизация"]))
    chain.mine()
    chain.receive(w, 5_000_000, p.memo_donation(_pk(6), "Спасибо за прозрачность!"))
    chain.mine()

    shady = _campaign(
        chain, store, "urgent-treatment", "uviewdemo1urgenttreatment2026",
        title="Срочный сбор на лечение (пример с нарушениями)",
        organizer="Неизвестный организатор",
        description=(
            "Демонстрация: так Adal показывает подозрительный сбор. Организатор не подтвердил кошелёк, "
            "одна трата без пояснения, а часть денег ушла со счёта без читаемой записи."
        ),
        goal_zat=2 * ZEC,
    )
    s = shady.wallet
    for zat, memo in [(80_000_000, "Выздоравливай!"), (40_000_000, None), (30_000_000, None)]:
        chain.receive(s, zat, memo)
        chain.mine()
    chain.spend(s, UNKNOWN, 50_000_000, None)
    chain.mine()
    chain.hidden_spend(s, 40_000_000)
    chain.mine()

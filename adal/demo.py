"""Seed data for the offline demo: one honest campaign and one with red flags."""

from __future__ import annotations

import hashlib

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from . import protocol as p
from .fakechain import FakeChain
from .store import Campaign, Store

ZEC = p.ZAT_PER_ZEC
ORGANIZER_ZAT = 10_000  # as in app.py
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


TEXTS = {
    "ru": {'h_title': 'Тёплая зима для приюта «Верные друзья»',
     'h_org': 'Приют «Верные друзья», Астана',
     'h_desc': 'В приюте живут 140 собак. Зимой в Астане до −35 °C, и старые вольеры не держат тепло.\n'
               'Собираем на утепление вольеров, корм и лечение. Каждая трата публикуется в мемо с хешем чека, а '
               'на что потратить деньги, решают сами доноры.',
     'd1': 'Держитесь! Спасибо за вашу работу',
     'd2': 'Сәттілік! Аман болыңыздар',
     'd_food': 'на корм',
     'd4': 'От выпускников ЕНУ',
     'd6': 'Спасибо за прозрачность!',
     'news1': 'Спасибо всем! Открываем первое голосование: что купить в первую очередь.',
     'q1': 'Что купить в первую очередь?',
     'o1': ['Корм на 3 месяца', 'Утепление вольеров', 'Стерилизация 10 собак'],
     's1': 'Утеплитель и доски для 12 вольеров, ТОО «СтройМаркет»',
     's2': 'Корм 150 кг, ИП «Зоомир»',
     'e1': 'Ветклиника «Айболит»: прививки 20 собакам (у клиники прозрачный адрес, мемо невозможно)',
     'news2': 'Вольеры утеплены, фото и чеки — в нашем Telegram-канале.',
     'q2': 'Как потратить остаток?',
     'o2': ['Корм на зиму', 'Лечение и стерилизация'],
     'x_title': 'Срочный сбор на лечение (пример с нарушениями)',
     'x_org': 'Неизвестный организатор',
     'x_desc': 'Демонстрация: так Adal показывает подозрительный сбор. Организатор не подтвердил кошелёк, одна '
               'трата без пояснения, а часть денег ушла со счёта без читаемой записи.',
     'x_d1': 'Выздоравливай!'},
    "en": {'h_title': 'Warm winter for the Loyal Friends shelter',
     'h_org': 'Loyal Friends animal shelter, Astana',
     'h_desc': 'The shelter is home to 140 dogs. Winter in Astana drops to −35 °C, and the old enclosures do not '
               'hold heat.\n'
               'We are raising money to insulate the enclosures, for food and for vet care. Every spend is '
               "published in a memo with the receipt's hash, and the donors decide what the money goes to.",
     'd1': 'Hang in there! Thank you for your work',
     'd2': 'Сәттілік! Аман болыңыздар',
     'd_food': 'for food',
     'd4': 'From ENU alumni',
     'd6': 'Thank you for the transparency!',
     'news1': 'Thank you all! Our first vote is open: what should we buy first?',
     'q1': 'What should we buy first?',
     'o1': ['Food for 3 months', 'Insulating the enclosures', 'Spaying 10 dogs'],
     's1': 'Insulation and boards for 12 enclosures, StroyMarket LLP',
     's2': '150 kg of dog food, Zoomir',
     'e1': 'Aibolit vet clinic: vaccinations for 20 dogs (the clinic has a transparent address, so no memo was '
           'possible)',
     'news2': 'The enclosures are insulated; photos and receipts are in our Telegram channel.',
     'q2': 'How should we spend the rest?',
     'o2': ['Food for the winter', 'Vet care and spaying'],
     'x_title': 'Urgent appeal for treatment (example with red flags)',
     'x_org': 'Unknown organizer',
     'x_desc': 'Demonstration: this is how Adal shows a suspicious campaign. The organizer never confirmed the '
               'wallet, one spend has no explanation, and part of the money left the wallet without a readable '
               'record.',
     'x_d1': 'Get well soon!'},
}


def seed(chain: FakeChain, store: Store, lang: str = "ru") -> None:
    """Seed both demo campaigns; `lang` picks the language the organizers wrote in (ru or en)."""
    T = TEXTS.get(lang, TEXTS["ru"])
    honest = _campaign(
        chain, store, "warm-winter-shelter", "uviewdemo1warmwintershelter2026",
        title=T["h_title"],
        organizer=T["h_org"],
        description=T["h_desc"],
        goal_zat=3 * ZEC,
        deadline="2027-01-31",
    )
    w, cid = honest.wallet, honest.cid
    chain.self_send(w, ORGANIZER_ZAT, p.memo_claim(honest.slug))
    chain.mine()
    for n, zat, msg in [
        (1, 50_000_000, T["d1"]),
        (None, 20_000_000, None),
        (2, 30_000_000, T["d2"]),
        (3, 15_000_000, ""),
        (None, 10_000_000, T["d_food"]),
        (4, 25_000_000, T["d4"]),
        (5, 40_000_000, ""),
    ]:
        memo = p.memo_donation(_pk(n), msg) if n else msg
        chain.receive(w, zat, memo)
        chain.mine()
    chain.self_send(w, ORGANIZER_ZAT, p.memo_news(T["news1"]))
    chain.mine()
    chain.self_send(w, ORGANIZER_ZAT, p.memo_proposal(
        1, chain.height + 30, T["q1"], T["o1"]))
    chain.mine()
    for n, choice, seq in [(1, 2, 1), (2, 1, 1), (3, 2, 1), (4, 3, 1), (4, 2, 2), (5, 2, 1)]:
        chain.receive(w, p.ZAT_PER_ZEC // 10_000, p.sign_vote(_key(n), cid, 1, choice, seq))
        chain.mine()
    chain.mine(30)
    chain.spend(w, VENDOR_BUILD, 90_000_000, p.memo_spend(
        1, hashlib.sha256(b"demo receipt: insulation").hexdigest(),
        T["s1"]))
    chain.mine()
    chain.spend(w, VENDOR_FOOD, 30_000_000, p.memo_spend(
        None, hashlib.sha256(b"demo receipt: food").hexdigest(), T["s2"]))
    chain.mine()
    vet_tx = chain.spend(w, VET_TRANSPARENT, 12_000_000, None)
    chain.mine(3)
    chain.self_send(w, ORGANIZER_ZAT, p.memo_explain(
        vet_tx, None, hashlib.sha256(b"demo receipt: vet").hexdigest(),
        T["e1"]))
    chain.mine()
    chain.self_send(w, ORGANIZER_ZAT, p.memo_news(T["news2"]))
    chain.mine()
    chain.self_send(w, ORGANIZER_ZAT, p.memo_proposal(
        2, chain.height + 2000, T["q2"], T["o2"]))
    chain.mine()
    chain.receive(w, 5_000_000, p.memo_donation(_pk(6), T["d6"]))
    chain.mine()

    shady = _campaign(
        chain, store, "urgent-treatment", "uviewdemo1urgenttreatment2026",
        title=T["x_title"],
        organizer=T["x_org"],
        description=T["x_desc"],
        goal_zat=2 * ZEC,
    )
    s = shady.wallet
    for zat, memo in [(80_000_000, T["x_d1"]), (40_000_000, None), (30_000_000, None)]:
        chain.receive(s, zat, memo)
        chain.mine()
    chain.spend(s, UNKNOWN, 50_000_000, None)
    chain.mine()
    chain.hidden_spend(s, 40_000_000)
    chain.mine()

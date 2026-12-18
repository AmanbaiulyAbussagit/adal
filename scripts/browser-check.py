"""Run against a *fresh local simulator only*. Never clicks a real wallet link."""
import io
import time
from urllib.parse import urlsplit

import httpx
import zxingcpp
from PIL import Image
from playwright.sync_api import sync_playwright

from adal import protocol as p

BASE = 'http://127.0.0.1:8001'
SLUG = 'warm-winter-shelter'


def wait_state(test):
    with httpx.Client(base_url=BASE) as client:
        for _ in range(40):
            state = client.get('/api/c/' + SLUG).json()['state']
            if test(state):
                return state
            time.sleep(0.4)
    raise AssertionError('No confirmed state change')


def read_qr(page, selector):
    box = page.locator(selector)
    box.wait_for(state='visible')
    box.locator("img.qr").evaluate("img => img.decode()")
    screenshot = box.locator('img.qr').screenshot()
    result = zxingcpp.read_barcode(Image.open(io.BytesIO(screenshot)))
    assert result and result.text == box.locator('.pay-link').get_attribute('href')
    return p.parse_payment_uri(result.text)


def main():
    health = httpx.get(BASE + '/healthz').json()
    assert health['demo'] and health['network'] == 'simulation'
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(reduced_motion='reduce')
        errors, requests = [], []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.on('request', lambda r: requests.append(r.url))
        page.goto(BASE + '/c/' + SLUG)
        start = wait_state(lambda s: s['balance_checked'])
        page.fill('#donate-form [name=amount]', '0,05')
        page.fill('#donate-form [name=message]', 'Сәттілік!')
        page.click('#donate-form button[type=submit]')
        req = read_qr(page, '#donate-pay')
        gift = p.parse_memo(req.memo)
        assert req.amount_zat == 5000000 and gift.message == 'Сәттілік!'
        page.click('#donate-pay .btn-demo')
        wait_state(lambda s: s['raised_zat'] == start['raised_zat'] + 5000000)
        page.click('[data-tab=votes]')
        page.click('[data-vote-pid="2"]')
        page.check('#vote-form input[value="1"]')
        page.click('#vote-form button[type=submit]')
        req = read_qr(page, '#vote-pay')
        vote = p.parse_memo(req.memo)
        assert vote.pk == gift.pk and p.verify_vote(start['cid'], vote)
        page.click('#vote-pay .btn-demo')
        result = wait_state(lambda s: s['votes_count'] == start['votes_count'] + 1)
        assert result['raised_zat'] == start['raised_zat'] + 5010000
        assert not errors, errors
        assert all(urlsplit(u).netloc in ('', '127.0.0.1:8001') for u in requests)
        assert not any('/request' in u or '/qr.svg' in u or 'memo=' in u for u in requests)
        browser.close()
    print('PASS: Chromium donation, screen QR decode, signed vote, tally and local-only requests')


if __name__ == '__main__':
    main()

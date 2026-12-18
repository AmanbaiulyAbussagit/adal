# Licenses and credits

Adal code: MIT, see [LICENSE](../LICENSE). Version pins: [runtime/test lock](../requirements.lock)
and [optional browser tools](../requirements-browser.txt). Direct dependencies:

| Component | License / use |
|---|---|
| FastAPI, httpx, Uvicorn, Jinja2, python-multipart | MIT, BSD-3-Clause, BSD-3-Clause, BSD-3-Clause, Apache-2.0 respectively; web service |
| cryptography | Apache-2.0 OR BSD-3-Clause; Ed25519 |
| python-mnemonic | MIT; isolated regtest initialization only |
| pytest, Playwright, Pillow, zxing-cpp | MIT, Apache-2.0, HPND / MIT-CMU, Apache-2.0; test tools |
| [qrcode-generator 2.0.4](https://github.com/kazuhikoarase/qrcode-generator) | MIT, Kazuhiko Arase. Unmodified `dist/qrcode.js` vendored in `adal/static/` with its header. License below. |
| [zecd](https://github.com/zecrocks/zecd) and [Zebra](https://github.com/ZcashFoundation/zebra) | MIT / Apache-2.0; downloaded separately, not committed |

Patterns: [Applied Zcash](https://appliedzcash.com), ZIP-302 and ZIP-321. No commercial affiliation.

## QR Code Generator for JavaScript

Copyright (c) 2009 Kazuhiko Arase

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

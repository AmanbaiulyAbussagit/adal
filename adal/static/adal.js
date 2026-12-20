/* Adal browser code: donor key, vote signing, payment QR, live refresh.
 *
 * The donor key is an Ed25519 key made with WebCrypto and kept in
 * localStorage. It is a voting pseudonym, not a wallet key: it holds no
 * funds and is never sent anywhere except as a public key inside memos.
 */
(function () {
  "use strict";
  document.documentElement.classList.add("js");
  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));

  // -- what scrolls into view fades in -------------------------------------------------------
  // Only blocks that start below the first screen are hidden, so nothing flickers on load, and nothing
  // is hidden without JS. With "reduce motion" on, the stylesheet keeps it to a fade without movement.
  (function reveal() {
    if (!("IntersectionObserver" in window)) return;
    const sel = "main .band > h2, .flow-step, .stat, .stat-src, .law, .entries > li, .prose > :not(h1), .description, #live, .donate, .org-grid > *, table.sheet";
    const below = $$(sel).filter((el) => el.getBoundingClientRect().top > innerHeight * 0.92);
    if (!below.length) return;
    const io = new IntersectionObserver((entries) => {
      let n = 0;
      entries.forEach((en) => {
        if (!en.isIntersecting) return;
        const el = en.target;
        el.style.transitionDelay = n++ * 90 + "ms"; // siblings arriving together come in one after another
        el.classList.add("in");
        el.addEventListener("transitionend", () => (el.style.transitionDelay = ""), { once: true });
        io.unobserve(el);
      });
    }, { rootMargin: "0px 0px -6% 0px", threshold: 0.06 });
    below.forEach((el) => {
      el.classList.add("reveal");
      io.observe(el);
    });
  })();
  const SEQ_EPOCH = 1767225600; // 2026-01-01T00:00:00Z: vote sequence numbers count seconds from here

  // -- base64url --------------------------------------------------------------
  function b64url(bytes) {
    let s = "";
    new Uint8Array(bytes).forEach((b) => (s += String.fromCharCode(b)));
    return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }

  // -- donor key ----------------------------------------------------------------
  const keyName = (cid) => "adal.key." + cid;

  function storedKey(cid) {
    try { return JSON.parse(localStorage.getItem(keyName(cid)) || "null"); } catch (e) { return null; }
  }

  async function donorKey(cid, create) {
    let jwk = storedKey(cid);
    if (!jwk) {
      if (!create) return null;
      const pair = await crypto.subtle.generateKey({ name: "Ed25519" }, true, ["sign", "verify"]);
      jwk = await crypto.subtle.exportKey("jwk", pair.privateKey);
      localStorage.setItem(keyName(cid), JSON.stringify(jwk));
    }
    const priv = await crypto.subtle.importKey("jwk", jwk, { name: "Ed25519" }, false, ["sign"]);
    return { priv: priv, pk: jwk.x };
  }

  async function signVote(key, cid, pid, choice, seq) {
    const msg = new TextEncoder().encode(["ADAL1", "VOTE", cid, pid, choice, seq].join(" "));
    return b64url(await crypto.subtle.sign({ name: "Ed25519" }, key.priv, msg));
  }

  function nextSeq(cid, pid) {
    const name = "adal.seq." + cid + "." + pid;
    const prev = parseInt(localStorage.getItem(name) || "0", 10);
    const seq = Math.max(prev + 1, Math.floor(Date.now() / 1000) - SEQ_EPOCH);
    localStorage.setItem(name, String(seq));
    return seq;
  }

  function cryptoMissing() {
    return !(window.crypto && crypto.subtle);
  }

  // -- payment requests -------------------------------------------------------------
  // The entire donor request stays in this tab until the wallet is opened
  // or the user explicitly submits a valueless demo payment.
  function requestPayment(body) {
    const address = donate.dataset.address;
    const input = body.type === "vote" ? donate.dataset.voteAmount : body.amount;
    if (!/^\d{1,8}(?:\.\d{1,8})?$/.test(input)) throw new Error(donate.dataset.badAmount);
    const [whole, fraction = ""] = input.split(".");
    const zat = BigInt(whole + fraction.padEnd(8, "0"));
    if (zat <= 0n || zat > 2100000000000000n) throw new Error(donate.dataset.badAmount);
    const amount = BigInt(whole).toString() + ("." + fraction).replace(/0+$/, "").replace(/\.$/, "");
    const memo = body.type === "vote"
      ? ["ADAL1", "V", body.pid, body.choice, body.seq, body.pk, body.sig].join(" ")
      : ("ADAL1 D " + body.pk + " " + body.message.replace(/[\x00-\x1f\x7f]/g, " ").trim().replace(/ +/g, " ")).trim();
    const bytes = new TextEncoder().encode(memo);
    if (bytes.length > 512) throw new Error(donate.dataset.longMemo);
    return { address, amount, memo, uri: `zcash:${address}?amount=${amount}&memo=${b64url(bytes)}` };
  }

  function renderQR(img, uri) {
    const qr = qrcode(0, "M");
    qr.addData(uri, "Byte");
    qr.make();
    img.src = qr.createDataURL(4, 16);
  }
  $$("img[data-qr]").forEach(img => renderQR(img, img.dataset.qr));

  function showPay(box, req) {
    renderQR($(".qr", box), req.uri);
    box.hidden = false;
    box.dataset.uri = req.uri;
    $(".pay-link", box).href = req.uri;
    $(".pay-address", box).textContent = req.address;
    $(".pay-amount", box).textContent = req.amount;
    $(".pay-memo", box).textContent = req.memo;
    const status = $(".demo-status", box);
    if (status && status.dataset.original) status.textContent = status.dataset.original;
  }

  function fail(el, err) {
    let note = $(".error-note", el);
    if (!note) {
      note = document.createElement("p");
      note.className = "alert bad error-note";
      el.prepend(note);
    }
    note.textContent = String(err && err.message ? err.message : err);
  }

  // -- donate -------------------------------------------------------------------------
  const donate = $("#donate");
  if (donate) {
    const slug = donate.dataset.slug;
    const cid = donate.dataset.cid;
    $("#donate-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const form = e.currentTarget;
      $("#donate-pay").hidden = true;
      try {
        if (cryptoMissing()) throw new Error("WebCrypto unavailable: open the page over HTTPS");
        const key = await donorKey(cid, true);
        const req = requestPayment({
          type: "donation",
          amount: form.amount.value.trim().replace(",", "."),
          message: form.message.value,
          pk: key.pk,
        });
        const old = $(".error-note", donate);
        if (old) old.remove();
        showPay($("#donate-pay"), req);
        markMine();
      } catch (err) {
        fail(donate, err);
      }
    });

    // key backup / restore
    document.addEventListener("click", (e) => {
      if (!e.target.closest('[data-action="key-backup"]')) return;
      const jwk = storedKey(cid);
      if (!jwk) return;
      const blob = new Blob([JSON.stringify({ adal: 1, cid: cid, campaign: slug, jwk: jwk }, null, 1)], { type: "application/json" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = "adal-key-" + slug + ".json";
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    });
    const restore = $('[data-action="key-restore"]');
    if (restore) restore.addEventListener("change", async () => {
      const status = $(".key-status", donate);
      try {
        const data = JSON.parse(await restore.files[0].text());
        if (data.cid !== cid || !data.jwk || data.jwk.crv !== "Ed25519" || !data.jwk.d) throw new Error("wrong key file");
        const priv = await crypto.subtle.importKey("jwk", data.jwk, "Ed25519", false, ["sign"]);
        const pub = await crypto.subtle.importKey("jwk", { kty: "OKP", crv: "Ed25519", x: data.jwk.x }, "Ed25519", false, ["verify"]);
        const check = crypto.getRandomValues(new Uint8Array(32));
        if (!await crypto.subtle.verify("Ed25519", pub, await crypto.subtle.sign("Ed25519", priv, check), check)) throw new Error("Invalid key pair");
        if (storedKey(cid) && storedKey(cid).x !== data.jwk.x && !confirm(donate.dataset.replaceKey)) return;
        localStorage.setItem(keyName(cid), JSON.stringify(data.jwk));
        $("#donate-pay").hidden = true;
        status.textContent = "✓ " + status.dataset.restored;
        markMine();
      } catch (err) {
        status.textContent = String(err.message || err);
      }
    });
  }

  // -- vote ---------------------------------------------------------------------------
  const dialog = $("#vote-dialog");
  if (dialog && donate) {
    const cid = donate.dataset.cid;
    document.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-vote-pid]");
      if (!btn) return;
      dialog.dataset.pid = btn.dataset.votePid;
      $(".vote-question", dialog).textContent = btn.dataset.question;
      const box = $(".vote-options", dialog);
      box.textContent = "";
      JSON.parse(btn.dataset.options).forEach((text, i) => {
        const label = document.createElement("label");
        const input = document.createElement("input");
        input.type = "radio";
        input.name = "choice";
        input.value = String(i + 1);
        input.required = true;
        label.append(input, document.createTextNode(" " + (i + 1) + ". " + text));
        box.append(label);
      });
      $("#vote-pay").hidden = true;
      $(".vote-nokey", dialog).hidden = !!storedKey(cid);
      const old = $(".error-note", dialog);
      if (old) old.remove();
      dialog.showModal();
    });
    $("#vote-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const key = await donorKey(cid, false);
        if (!key) {
          $(".vote-nokey", dialog).hidden = false;
          return;
        }
        const pid = parseInt(dialog.dataset.pid, 10);
        const choice = parseInt(e.currentTarget.choice.value, 10);
        const seq = nextSeq(cid, pid);
        const sig = await signVote(key, cid, pid, choice, seq);
        const req = requestPayment({ type: "vote", pk: key.pk, pid: pid, choice: choice, seq: seq, sig: sig });
        showPay($("#vote-pay"), req);
      } catch (err) {
        fail(dialog, err);
      }
    });
  }

  for (const kind of ["vote", "donate"]) {
    const form = $("#" + kind + "-form");
    if (form) form.addEventListener("input", () => { $("#" + kind + "-pay").hidden = true; });
  }

  // -- your donations ----------------------------------------------------------------
  function markMine() {
    if (!donate) return;
    const jwk = storedKey(donate.dataset.cid);
    if (!jwk) return;
    $$("[data-pk]").forEach((el) => {
      const mine = el.dataset.pk === jwk.x;
      el.classList.toggle("mine", mine);
      const label = $(".mine-label", el);
      if (label) label.hidden = !mine;
      const proof = $(".proof-btn", el);
      if (proof) proof.hidden = !(mine && el.dataset.mined);
    });
  }

  // -- donation proof: the donor signs "this donation was mine" for one person -------------
  const proofDialog = $("#proof-dialog");
  if (proofDialog && donate) {
    document.addEventListener("click", async (e) => {
      const btn = e.target.closest('[data-action="proof"]');
      if (!btn) return;
      e.preventDefault(); // the button sits in a <summary>: do not fold the row's journey open or shut
      const item = btn.closest("[data-pk]");
      const cid = donate.dataset.cid;
      try {
        const key = await donorKey(cid, false);
        if (!key) return;
        const msg = new TextEncoder().encode(["ADAL1", "PROOF", cid, item.dataset.txid, item.dataset.zat].join(" "));
        const sig = b64url(await crypto.subtle.sign({ name: "Ed25519" }, key.priv, msg));
        const token = ["adalproof1", cid, item.dataset.txid, item.dataset.zat, key.pk, sig].join(".");
        $(".proof-token", proofDialog).textContent = token;
        $(".proof-link", proofDialog).href = "/proof?t=" + encodeURIComponent(token);
        proofDialog.showModal();
      } catch (err) {
        fail(donate, err);
      }
    });
  }

  // -- tabs and live refresh ------------------------------------------------------------
  const tabKey = "adal.tab." + location.pathname;
  let currentTab = sessionStorage.getItem(tabKey);
  function applyTabs() {
    const buttons = $$("[data-tab]");
    if (!buttons.length) return;
    if (!currentTab) {
      const nav = $("[data-default-tab]");
      currentTab = nav ? nav.dataset.defaultTab : "votes";
    }
    if (!buttons.some((b) => b.dataset.tab === currentTab)) currentTab = buttons[0].dataset.tab;
    buttons.forEach((b) => b.setAttribute("aria-selected", String(b.dataset.tab === currentTab)));
    $$("[data-panel]").forEach((p) => (p.hidden = p.dataset.panel !== currentTab));
  }
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-tab]");
    if (!b) return;
    currentTab = b.dataset.tab;
    sessionStorage.setItem(tabKey, currentTab);
    applyTabs();
  });

  const live = $("#live");
  if (live) {
    // The blocks of the live view as the server sent them, before any script touched them. A refresh
    // replaces only the blocks whose markup changed: a new block number does not rebuild the lists.
    let lastParts = Array.from(live.children, (n) => n.outerHTML);
    let lastHtml = null;
    applyTabs();
    markMine();
    const every = parseInt(live.dataset.every || "10000", 10);
    let busy = false;
    async function refresh() {
      if (busy || document.hidden) return;
      busy = true;
      try {
        const r = await fetch(live.dataset.src, { cache: "no-store" });
        if (!r.ok) throw new Error("refresh failed");
        $("#offline").hidden = true;
        {
          const html = await r.text();
          if (html === lastHtml) return; // nothing new on chain
          lastHtml = html;
          const tpl = document.createElement("template");
          tpl.innerHTML = html;
          const fresh = Array.from(tpl.content.children);
          const freshParts = fresh.map((n) => n.outerHTML);
          // Keep the journeys the reader opened, and keyboard focus on the row it was on.
          const open = $$("details[open][data-journey]", live).map((d) => d.dataset.journey);
          const focused = document.activeElement && document.activeElement.closest("[data-journey]");
          const focusKey = focused && live.contains(focused) ? focused.dataset.journey : null;
          const current = Array.from(live.children);
          if (current.length === fresh.length && lastParts.length === fresh.length) {
            fresh.forEach((node, i) => {
              if (freshParts[i] !== lastParts[i]) current[i].replaceWith(node);
            });
          } else {
            live.replaceChildren(...fresh);
          }
          lastParts = freshParts;
          const find = (k) => live.querySelector('details[data-journey="' + CSS.escape(k) + '"]');
          open.forEach((k) => {
            const d = find(k);
            if (d) d.open = true;
          });
          const back = focusKey && find(focusKey);
          if (back) $("summary", back).focus({ preventScroll: true });
          applyTabs();
          markMine();
        }
      } catch (e) {
        $("#offline").hidden = false;
      } finally {
        busy = false;
      }
    }
    setInterval(refresh, every);
    document.addEventListener("visibilitychange", refresh);
    window.adalRefresh = refresh;
  }

  // -- copy buttons -----------------------------------------------------------------------
  document.addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-copy]");
    if (!btn) return;
    const scope = btn.closest(".copy-list") || document;
    const target = $(btn.dataset.copy, scope);
    if (!target) return;
    try {
      await navigator.clipboard.writeText(target.textContent.trim());
      const old = btn.textContent;
      btn.textContent = document.body.dataset.copied || "✓";
      setTimeout(() => (btn.textContent = old), 1500);
    } catch (err) {
      const range = document.createRange();
      range.selectNodeContents(target);
      const sel = window.getSelection();
      sel.removeAllRanges();
      sel.addRange(range);
    }
  });

  // -- receipt hashing (the file never leaves the browser) --------------------------------
  $$("input[type=file][data-hash-into]").forEach((input) => {
    input.addEventListener("change", async () => {
      const form = input.closest("form");
      const out = form.querySelector('[name="' + input.dataset.hashInto + '"]');
      if (!input.files.length) { out.value = ""; return; }
      const digest = await crypto.subtle.digest("SHA-256", await input.files[0].arrayBuffer());
      out.value = Array.from(new Uint8Array(digest)).map((b) => b.toString(16).padStart(2, "0")).join("");
      let note = input.parentElement.querySelector(".hash-note");
      if (!note) {
        note = document.createElement("code");
        note.className = "hash-note small";
        input.parentElement.append(note);
      }
      note.textContent = "SHA-256 " + out.value;
    });
  });

  // -- demo-only payments -------------------------------------------------------------------
  // The demo organizer key (regtest demos) stays in this tab only and goes out as a header, never in a URL.
  const orgKeyName = "adal:organizer-key";
  document.querySelectorAll("[data-organizer-key]").forEach((input) => {
    input.value = sessionStorage.getItem(orgKeyName) || "";
    input.addEventListener("input", () => {
      const v = input.value.trim();
      if (v) sessionStorage.setItem(orgKeyName, v); else sessionStorage.removeItem(orgKeyName);
    });
  });
  document.addEventListener("click", async (e) => {
    const btn = e.target.closest('[data-action="demo-pay"], [data-action="demo-org-pay"]');
    if (!btn) return;
    const organizer = btn.dataset.action === "demo-org-pay";
    const box = organizer ? btn.closest(".result") : btn.closest(".pay-box");
    const uri = organizer ? btn.dataset.uri : box.dataset.uri;
    const slug = organizer ? btn.dataset.slug : donate.dataset.slug;
    const status = $(".demo-status", box);
    btn.disabled = true;
    const headers = { "Content-Type": "application/json" };
    const orgKey = organizer ? sessionStorage.getItem(orgKeyName) : null;
    if (orgKey) headers["X-Adal-Organizer"] = orgKey;
    try {
      const r = await fetch("/demo/pay/" + encodeURIComponent(slug), {
        method: "POST",
        headers: headers,
        body: JSON.stringify({ uri: uri, organizer: organizer }),
      });
      const data = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(data.detail || ("HTTP " + r.status));
      if (status) {
        status.dataset.original = status.dataset.original || status.textContent;
        status.textContent = status.dataset.paid + " tx " + data.txid.slice(0, 10) + "…";
      }
      if (window.adalRefresh) setTimeout(window.adalRefresh, 300);
    } catch (err) {
      if (status) status.textContent = String(err.message || err);
    } finally {
      btn.disabled = false;
    }
  });
  // Report page: print / save as PDF (no inline handlers under the CSP).
  document.querySelectorAll('[data-action="print"]').forEach((b) => b.addEventListener("click", () => window.print()));
  // Round preset amounts: they are harder to match with an exchange withdrawal.
  document.querySelectorAll("[data-amount]").forEach((b) => b.addEventListener("click", () => {
    const input = document.querySelector('#donate-form input[name="amount"]');
    if (input) { input.value = b.dataset.amount; input.dispatchEvent(new Event("input", { bubbles: true })); input.focus(); }
  }));
})();

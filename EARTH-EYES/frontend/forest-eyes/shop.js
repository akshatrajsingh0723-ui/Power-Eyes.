/**
 * Forest Eyes — Tree Shop (shop.js)
 * =================================
 * Loaded after leaderboard.js. A modal storefront where visitors browse the
 * admin-managed tree catalogue (names + prices in ₹ set only from /admin27),
 * build a cart, and place an order via /api/v1/shop/order. Prices and totals
 * are authoritative on the server — this UI only displays them.
 */
(function () {
  'use strict';

  const $ = id => document.getElementById(id);
  const triggerBtn = $('shop-btn');
  if (!triggerBtn) return;

  const API_BASE = window.FORESTEYES_API_BASE || '';

  const TAG_LABELS = {
    native: 'Native', fruit: 'Fruit', flowering: 'Flowering', timber: 'Timber',
    medicinal: 'Medicinal', shade: 'Shade', other: 'Other',
  };

  const escapeHtml = s => String(s ?? '').replace(/[&<>"']/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));

  const fmtMoney = n => {
    const v = Number(n || 0);
    const hasPaise = Math.round(v * 100) % 100 !== 0;
    return '₹' + v.toLocaleString('en-IN', {
      minimumFractionDigits: hasPaise ? 2 : 0,
      maximumFractionDigits: 2,
    });
  };

  let overlay = null;
  let modal = null;
  let lastFocus = null;

  let catalog = [];          // [{ id, name, scientificName, price, description, tag }]
  let ordersEnabled = true;
  let loadState = 'idle';    // idle | loading | ready | error
  let loadError = '';
  let cart = new Map();      // productId -> qty
  let submitting = false;
  let checkoutOpen = false;
  let lastOrder = null;

  const ui = {};

  function tellShell(open) {
    if (window.parent !== window) {
      window.parent.postMessage({ type: 'APP_MODAL', open }, location.origin);
    }
  }

  function build() {
    overlay = document.createElement('div');
    overlay.className = 'shop-overlay hidden';
    overlay.innerHTML = `
      <section class="shop-modal" role="dialog" aria-modal="true" aria-labelledby="shop-title" tabindex="-1">
        <header class="shop-head">
          <div class="shop-titles">
            <h2 class="shop-title" id="shop-title">Buy Trees</h2>
            <p class="shop-sub">Order saplings to plant — prices set by the Earth Eyes team</p>
          </div>
          <button type="button" class="shop-close" id="shop-close" aria-label="Close shop">×</button>
        </header>

        <div class="shop-body">
          <div class="shop-catalog-pane">
            <div class="shop-catalog-head">
              <span id="shop-catalog-count">Loading…</span>
            </div>
            <div class="shop-grid" id="shop-grid"></div>
          </div>

          <aside class="shop-cart-pane" aria-label="Your cart">
            <h3 class="shop-cart-title">Your Order</h3>
            <div class="shop-cart-items" id="shop-cart-items"></div>

            <div class="shop-cart-summary" id="shop-cart-summary" hidden>
              <div class="shop-summary-row">
                <span>Trees</span>
                <strong id="shop-sum-trees">0</strong>
              </div>
              <div class="shop-summary-row shop-summary-total">
                <span>Total</span>
                <strong id="shop-sum-total">₹0</strong>
              </div>
            </div>

            <button type="button" class="shop-checkout-btn" id="shop-checkout-btn" hidden>Proceed to order</button>

            <form id="shop-form" class="shop-form hidden" novalidate>
              <div class="shop-field">
                <span class="shop-label">You are</span>
                <div class="shop-seg" role="group" aria-label="Buyer type">
                  <button type="button" class="shop-seg-btn active" data-buyer="individual" aria-pressed="true">Individual</button>
                  <button type="button" class="shop-seg-btn" data-buyer="ngo" aria-pressed="false">NGO</button>
                </div>
              </div>
              <div class="shop-field">
                <label class="shop-label" for="shop-name">Full name</label>
                <input type="text" id="shop-name" class="shop-input" maxlength="80" placeholder="e.g. Ananya Sharma" autocomplete="name" />
              </div>
              <div class="shop-field">
                <label class="shop-label" for="shop-contact">Email or phone</label>
                <input type="text" id="shop-contact" class="shop-input" maxlength="120" placeholder="you@example.com or +91 98765 43210" autocomplete="email" />
              </div>
              <div class="shop-field">
                <label class="shop-label" for="shop-location">Delivery / planting location <span class="shop-optional">(optional)</span></label>
                <input type="text" id="shop-location" class="shop-input" maxlength="120" placeholder="e.g. Dehradun, Uttarakhand" autocomplete="off" />
              </div>
              <div class="shop-field">
                <label class="shop-label" for="shop-note">Note <span class="shop-optional">(optional)</span></label>
                <textarea id="shop-note" class="shop-input shop-textarea" rows="2" maxlength="300" placeholder="Anything we should know?"></textarea>
              </div>
              <div class="shop-status hidden" id="shop-form-status" role="status" aria-live="polite"></div>
              <div class="shop-form-actions">
                <button type="button" class="shop-back-btn" id="shop-back-btn">Back</button>
                <button type="submit" class="shop-submit" id="shop-submit">Place order</button>
              </div>
            </form>

            <div class="shop-empty" id="shop-cart-empty">Your cart is empty. Add trees from the left to get started.</div>
            <div class="shop-paused-note hidden" id="shop-paused-note">Ordering is currently paused by the administrator. You can still browse the catalogue.</div>

            <div class="shop-confirm hidden" id="shop-confirm">
              <div class="shop-confirm-check" aria-hidden="true">✓</div>
              <h3>Order placed!</h3>
              <p id="shop-confirm-text"></p>
              <p class="shop-confirm-ref" id="shop-confirm-ref"></p>
              <button type="button" class="shop-checkout-btn" id="shop-confirm-done">Browse more trees</button>
            </div>
          </aside>
        </div>
      </section>
    `;
    document.body.appendChild(overlay);

    modal = overlay.querySelector('.shop-modal');
    ui.closeBtn = $('shop-close');
    ui.catalogCount = $('shop-catalog-count');
    ui.grid = $('shop-grid');
    ui.cartItems = $('shop-cart-items');
    ui.cartSummary = $('shop-cart-summary');
    ui.sumTrees = $('shop-sum-trees');
    ui.sumTotal = $('shop-sum-total');
    ui.checkoutBtn = $('shop-checkout-btn');
    ui.form = $('shop-form');
    ui.segBtns = [...overlay.querySelectorAll('.shop-seg-btn')];
    ui.nameInput = $('shop-name');
    ui.contactInput = $('shop-contact');
    ui.locationInput = $('shop-location');
    ui.noteInput = $('shop-note');
    ui.formStatus = $('shop-form-status');
    ui.backBtn = $('shop-back-btn');
    ui.submitBtn = $('shop-submit');
    ui.cartEmpty = $('shop-cart-empty');
    ui.pausedNote = $('shop-paused-note');
    ui.confirm = $('shop-confirm');
    ui.confirmText = $('shop-confirm-text');
    ui.confirmRef = $('shop-confirm-ref');
    ui.confirmDone = $('shop-confirm-done');

    ui.closeBtn.addEventListener('click', close);
    overlay.addEventListener('mousedown', e => { if (e.target === overlay) close(); });
    overlay.addEventListener('keydown', onKeyDown);

    // Catalog add / stepper (delegated)
    ui.grid.addEventListener('click', e => {
      const btn = e.target.closest('button[data-shop-add], button[data-retry]');
      if (!btn) return;
      if (btn.dataset.retry !== undefined) { fetchCatalog(); return; }
      const id = btn.dataset.shopAdd;
      addToCart(id, 1);
    });

    // Cart steppers / remove (delegated)
    ui.cartItems.addEventListener('click', e => {
      const btn = e.target.closest('button[data-cart-act]');
      if (!btn) return;
      const id = btn.dataset.id;
      const act = btn.dataset.cartAct;
      if (act === 'inc') addToCart(id, 1);
      else if (act === 'dec') addToCart(id, -1);
      else if (act === 'remove') { cart.delete(id); renderCart(); }
    });

    ui.segBtns.forEach(btn => btn.addEventListener('click', () => setBuyerType(btn.dataset.buyer)));
    ui.checkoutBtn.addEventListener('click', () => { checkoutOpen = true; renderCart(); ui.nameInput.focus(); });
    ui.backBtn.addEventListener('click', () => { checkoutOpen = false; renderCart(); });
    ui.form.addEventListener('submit', onSubmit);
    ui.confirmDone.addEventListener('click', () => { lastOrder = null; renderCart(); });
  }

  let buyerType = 'individual';
  function setBuyerType(type) {
    buyerType = type === 'ngo' ? 'ngo' : 'individual';
    ui.segBtns.forEach(btn => {
      const on = btn.dataset.buyer === buyerType;
      btn.classList.toggle('active', on);
      btn.setAttribute('aria-pressed', String(on));
    });
    ui.nameInput.placeholder = buyerType === 'ngo' ? 'e.g. Green Canopy Trust' : 'e.g. Ananya Sharma';
  }

  function onKeyDown(e) {
    if (e.key === 'Escape') { e.stopPropagation(); close(); return; }
    if (e.key === 'Tab') trapFocus(e);
  }

  function trapFocus(e) {
    const focusables = [...modal.querySelectorAll('button, input, textarea, [tabindex="0"]')]
      .filter(el => !el.disabled && el.offsetParent !== null);
    if (!focusables.length) return;
    const first = focusables[0];
    const last = focusables[focusables.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  }

  function open() {
    if (!overlay) build();
    lastFocus = document.activeElement;
    overlay.classList.remove('hidden');
    document.body.classList.add('shop-open');
    triggerBtn.setAttribute('aria-expanded', 'true');
    tellShell(true);
    checkoutOpen = false;
    lastOrder = null;
    setFormStatus(null);
    modal.focus();
    fetchCatalog();
    renderCart();
  }

  function close() {
    if (!overlay || overlay.classList.contains('hidden')) return;
    overlay.classList.add('hidden');
    document.body.classList.remove('shop-open');
    triggerBtn.setAttribute('aria-expanded', 'false');
    tellShell(false);
    (lastFocus && document.contains(lastFocus) ? lastFocus : triggerBtn).focus();
  }

  async function fetchCatalog() {
    loadState = catalog.length ? loadState : 'loading';
    if (loadState === 'loading') renderGrid();
    try {
      const res = await fetch(`${API_BASE}/api/v1/shop`, {
        headers: { Accept: 'application/json' },
        cache: 'no-store',
        signal: AbortSignal.timeout(10000),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
      catalog = Array.isArray(data.products) ? data.products : [];
      ordersEnabled = data.ordersEnabled !== false;
      // Drop any cart items no longer in the catalogue.
      for (const id of [...cart.keys()]) {
        if (!catalog.find(p => p.id === id)) cart.delete(id);
      }
      loadState = 'ready';
      loadError = '';
      renderGrid();
      renderCart();
    } catch (err) {
      if (!catalog.length) {
        loadState = 'error';
        loadError = err.message || 'Could not load the tree shop.';
      }
      renderGrid();
    }
  }

  function renderGrid() {
    if (!ui.grid) return;

    if (loadState === 'loading' && !catalog.length) {
      ui.catalogCount.textContent = 'Loading…';
      ui.grid.innerHTML = '<div class="shop-state"><div class="spinner"></div><span>Loading trees…</span></div>';
      return;
    }
    if (loadState === 'error' && !catalog.length) {
      ui.catalogCount.textContent = '';
      ui.grid.innerHTML = `<div class="shop-state shop-state-err"><p>${escapeHtml(loadError)}</p><button type="button" class="shop-mini-btn" data-retry>Try again</button></div>`;
      return;
    }
    if (!catalog.length) {
      ui.catalogCount.textContent = '0 trees';
      ui.grid.innerHTML = '<div class="shop-state"><p>No trees are available right now. Please check back soon.</p></div>';
      return;
    }

    ui.catalogCount.textContent = `${catalog.length} ${catalog.length === 1 ? 'tree' : 'trees'} available`;
    ui.grid.innerHTML = catalog.map(p => {
      const inCart = cart.get(p.id) || 0;
      const sci = p.scientificName ? `<div class="shop-card-sci">${escapeHtml(p.scientificName)}</div>` : '';
      const desc = p.description ? `<p class="shop-card-desc">${escapeHtml(p.description)}</p>` : '';
      const addLabel = inCart ? `In cart (${inCart}) · Add more` : 'Add to cart';
      return `
        <article class="shop-card${inCart ? ' in-cart' : ''}">
          <div class="shop-card-top">
            <span class="shop-tag">${escapeHtml(TAG_LABELS[p.tag] || 'Tree')}</span>
            <span class="shop-card-price">${fmtMoney(p.price)}</span>
          </div>
          <h4 class="shop-card-name">${escapeHtml(p.name)}</h4>
          ${sci}
          ${desc}
          <button type="button" class="shop-add-btn" data-shop-add="${escapeHtml(p.id)}">${escapeHtml(addLabel)}</button>
        </article>`;
    }).join('');
  }

  function addToCart(id, delta) {
    const product = catalog.find(p => p.id === id);
    if (!product) return;
    const next = (cart.get(id) || 0) + delta;
    if (next <= 0) cart.delete(id);
    else cart.set(id, Math.min(next, 100000));
    if (lastOrder) lastOrder = null;
    renderGrid();
    renderCart();
  }

  function cartLines() {
    const lines = [];
    for (const [id, qty] of cart) {
      const product = catalog.find(p => p.id === id);
      if (product) lines.push({ product, qty, lineTotal: Math.round(product.price * qty * 100) / 100 });
    }
    return lines;
  }

  function renderCart() {
    if (!ui.cartItems) return;

    // Confirmation screen takes over the aside once an order is placed.
    if (lastOrder) {
      ui.confirm.classList.remove('hidden');
      ui.cartItems.style.display = 'none';
      ui.cartSummary.hidden = true;
      ui.checkoutBtn.hidden = true;
      ui.form.classList.add('hidden');
      ui.cartEmpty.style.display = 'none';
      ui.pausedNote.classList.add('hidden');
      const o = lastOrder;
      ui.confirmText.textContent = `Thanks ${o.buyerName}! We received your order for ${o.totalTrees} ${o.totalTrees === 1 ? 'tree' : 'trees'} (${fmtMoney(o.total)}). Our team will contact you at ${o.contact} to arrange it.`;
      ui.confirmRef.textContent = `Reference: ${o.reference}`;
      return;
    }
    ui.confirm.classList.add('hidden');
    ui.cartItems.style.display = '';

    const lines = cartLines();
    const empty = lines.length === 0;

    ui.cartEmpty.style.display = empty ? '' : 'none';
    // Show the paused note only when ordering is disabled and the cart has items.
    ui.pausedNote.classList.toggle('hidden', ordersEnabled || empty);

    if (empty) {
      ui.cartItems.innerHTML = '';
      ui.cartSummary.hidden = true;
      ui.checkoutBtn.hidden = true;
      ui.form.classList.add('hidden');
      return;
    }

    ui.cartItems.innerHTML = lines.map(({ product, qty, lineTotal }) => `
      <div class="shop-cart-item">
        <div class="shop-cart-item-info">
          <div class="shop-cart-item-name">${escapeHtml(product.name)}</div>
          <div class="shop-cart-item-price">${fmtMoney(product.price)} each</div>
        </div>
        <div class="shop-qty">
          <button type="button" class="shop-qty-btn" data-cart-act="dec" data-id="${escapeHtml(product.id)}" aria-label="Decrease quantity">−</button>
          <span class="shop-qty-val">${qty}</span>
          <button type="button" class="shop-qty-btn" data-cart-act="inc" data-id="${escapeHtml(product.id)}" aria-label="Increase quantity">+</button>
        </div>
        <div class="shop-cart-item-total">${fmtMoney(lineTotal)}</div>
        <button type="button" class="shop-cart-remove" data-cart-act="remove" data-id="${escapeHtml(product.id)}" aria-label="Remove ${escapeHtml(product.name)}">×</button>
      </div>
    `).join('');

    const totalTrees = lines.reduce((s, l) => s + l.qty, 0);
    const total = Math.round(lines.reduce((s, l) => s + l.lineTotal, 0) * 100) / 100;
    ui.sumTrees.textContent = totalTrees.toLocaleString('en-IN');
    ui.sumTotal.textContent = fmtMoney(total);
    ui.cartSummary.hidden = false;

    if (!ordersEnabled) {
      ui.checkoutBtn.hidden = true;
      ui.form.classList.add('hidden');
      return;
    }

    ui.checkoutBtn.hidden = checkoutOpen;
    ui.form.classList.toggle('hidden', !checkoutOpen);
  }

  function setFormStatus(type, message) {
    if (!ui.formStatus) return;
    if (!type || !message) {
      ui.formStatus.className = 'shop-status hidden';
      ui.formStatus.textContent = '';
      return;
    }
    ui.formStatus.className = `shop-status ${type}`;
    ui.formStatus.textContent = message;
  }

  async function onSubmit(e) {
    e.preventDefault();
    if (submitting) return;

    const lines = cartLines();
    if (!lines.length) { setFormStatus('error', 'Your cart is empty.'); return; }

    const name = ui.nameInput.value.replace(/\s+/g, ' ').trim();
    const contact = ui.contactInput.value.trim();
    const location = ui.locationInput.value.replace(/\s+/g, ' ').trim();
    const note = ui.noteInput.value.replace(/\s+/g, ' ').trim();

    if (name.length < 2 || name.length > 80) {
      setFormStatus('error', 'Enter your name (2 to 80 characters).');
      ui.nameInput.focus();
      return;
    }
    const looksEmail = /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(contact);
    const looksPhone = /^[+()\d][\d\s()+-]{4,}$/.test(contact);
    if (!looksEmail && !looksPhone) {
      setFormStatus('error', 'Enter a valid email address or phone number.');
      ui.contactInput.focus();
      return;
    }

    submitting = true;
    ui.submitBtn.disabled = true;
    ui.submitBtn.textContent = 'Placing…';
    setFormStatus('info', 'Placing your order…');

    try {
      const payload = {
        buyerName: name,
        buyerType,
        contact,
        location,
        note,
        items: lines.map(l => ({ productId: l.product.id, qty: l.qty })),
      };
      const res = await fetch(`${API_BASE}/api/v1/shop/order`, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify(payload),
        signal: AbortSignal.timeout(12000),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);

      lastOrder = data.order;
      cart.clear();
      checkoutOpen = false;
      ui.nameInput.value = '';
      ui.contactInput.value = '';
      ui.locationInput.value = '';
      ui.noteInput.value = '';
      setFormStatus(null);
      renderGrid();
      renderCart();
    } catch (err) {
      setFormStatus('error', err.message || 'Could not place your order. Please try again.');
      // Catalogue may have changed (e.g. a tree was withdrawn) — refresh it.
      if (/available|catalogue|not in/i.test(err.message || '')) fetchCatalog();
    } finally {
      submitting = false;
      ui.submitBtn.disabled = false;
      ui.submitBtn.textContent = 'Place order';
    }
  }

  function syncShopEnabled() {
    const enabled = window.__earthSiteConfig?.features?.treeShop !== false;
    triggerBtn.style.display = enabled ? '' : 'none';
    if (!enabled && overlay && !overlay.classList.contains('hidden')) close();
  }
  window.addEventListener('site-config-loaded', syncShopEnabled);

  triggerBtn.addEventListener('click', () => open());
})();

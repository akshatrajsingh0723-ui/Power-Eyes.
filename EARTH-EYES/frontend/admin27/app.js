/**
 * Earth Eyes Admin Panel (/admin27/app.js)
 * =======================================
 * Manages live site config (branding, banner, maintenance, features,
 * Forest Eyes defaults, Hazard Lens presets) and Leaderboard CRUD.
 */
(function () {
  'use strict';

  const $ = id => document.getElementById(id);

  const escapeHtml = s => String(s ?? '').replace(/[&<>"']/g, c => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  }[c]));

  const fmtNum = n => Number(n || 0).toLocaleString('en-US');

  const fmtMoney = n => {
    const v = Number(n || 0);
    const hasPaise = Math.round(v * 100) % 100 !== 0;
    return '₹' + v.toLocaleString('en-IN', {
      minimumFractionDigits: hasPaise ? 2 : 0,
      maximumFractionDigits: 2,
    });
  };

  const TAG_LABELS = {
    native: 'Native', fruit: 'Fruit', flowering: 'Flowering', timber: 'Timber',
    medicinal: 'Medicinal', shade: 'Shade', other: 'Other',
  };
  const STATUS_LABELS = {
    pending: 'Pending', confirmed: 'Confirmed', fulfilled: 'Fulfilled', cancelled: 'Cancelled',
  };

  let state = {
    config: null,
    leaderboard: null,
    records: [],
    health: null,
    lbFilter: 'all',
    lbSearch: '',
    presetTab: 'river',
    presetsDraft: { river: [], forest: [] },
    pendingDeleteId: null,
    shop: { products: [], orders: [], stats: null },
    orderFilter: 'all',
    pendingTreeDeleteId: null,
    pendingOrderDeleteId: null,
  };

  let toastTimer = null;

  function showToast(type, message) {
    const el = $('admin-toast');
    if (!el) return;
    el.className = `admin-toast ${type || ''}`;
    el.textContent = message;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add('hidden'), 3800);
  }

  function setInlineStatus(id, type, message) {
    const el = $(id);
    if (!el) return;
    el.className = `inline-status ${type || ''}`;
    el.textContent = message || '';
  }

  // On a public server the admin API needs the ADMIN_TOKEN from the server settings. It is asked for
  // once and kept for this browser tab only (sessionStorage).
  const TOKEN_KEY = 'admin27-token';
  async function api(url, options = {}, retried = false) {
    const token = sessionStorage.getItem(TOKEN_KEY) || '';
    const res = await fetch(url, {
      headers: {
        'content-type': 'application/json', Accept: 'application/json',
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      cache: 'no-store',
      ...options,
    });
    const data = await res.json().catch(() => ({}));
    if (res.status === 401 && !retried) {
      const entered = window.prompt('Admin token (ADMIN_TOKEN in the server settings):');
      if (entered && entered.trim()) {
        sessionStorage.setItem(TOKEN_KEY, entered.trim());
        return api(url, options, true);
      }
    }
    if (res.status === 401) sessionStorage.removeItem(TOKEN_KEY);
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }

  function formatUptime(sec) {
    const s = Number(sec) || 0;
    if (s < 60) return `${s}s`;
    const m = Math.floor(s / 60);
    if (m < 60) return `${m}m ${s % 60}s`;
    const h = Math.floor(m / 60);
    return `${h}h ${m % 60}m`;
  }

  function switchSection(name) {
    document.querySelectorAll('.nav-item').forEach(btn => {
      btn.classList.toggle('active', btn.dataset.section === name);
    });
    document.querySelectorAll('.admin-section').forEach(sec => {
      sec.classList.toggle('active', sec.id === `sec-${name}`);
    });
  }

  async function loadOverview() {
    try {
      const data = await api('/api/admin27/overview');
      state.config = data.config;
      state.leaderboard = data.leaderboard;
      state.records = data.records || [];
      state.health = data.health;
      if (data.shop) state.shop = data.shop;
      state.presetsDraft = {
        river: structuredClone(data.config?.hazardPresets?.river || []),
        forest: structuredClone(data.config?.hazardPresets?.forest || []),
      };
      renderAll();
    } catch (err) {
      $('hdr-status-dot').className = 'status-dot error';
      $('hdr-status-text').textContent = 'Offline';
      showToast('error', `Failed to load admin data: ${err.message}`);
    }
  }

  function renderAll() {
    renderHeader();
    renderOverview();
    renderBrandingForm();
    renderFeaturesForm();
    renderLeaderboardTable();
    renderShop();
    renderPresets();
  }

  function renderHeader() {
    const h = state.health;
    const dot = $('hdr-status-dot');
    const txt = $('hdr-status-text');
    if (h && h.status === 'HEALTHY') {
      dot.className = 'status-dot online';
      txt.textContent = `Online · up ${formatUptime(h.uptimeSec)}`;
    } else {
      dot.className = 'status-dot error';
      txt.textContent = 'Unavailable';
    }
  }

  function renderOverview() {
    const lb = state.leaderboard;
    const cfg = state.config;
    const h = state.health;

    if (lb?.totals) {
      $('kpi-trees').textContent = fmtNum(lb.totals.allTrees);
      $('kpi-trees-sub').textContent = `${fmtNum(lb.totals.ngo.trees)} NGO · ${fmtNum(lb.totals.individual.trees)} Individual`;
      const totalDrives = (lb.totals.ngo.drives || 0) + (lb.totals.individual.drives || 0);
      $('kpi-drives').textContent = fmtNum(totalDrives);
      $('kpi-drives-sub').textContent = `${lb.totals.ngo.participants} NGOs · ${lb.totals.individual.participants} Individuals`;
    }

    if (cfg?.features) {
      const vals = Object.values(cfg.features);
      const enabledCount = vals.filter(Boolean).length;
      $('kpi-modules').textContent = `${enabledCount} / ${vals.length}`;
      $('kpi-modules-sub').textContent = cfg.maintenance?.enabled ? 'Maintenance mode ON' : 'Public site live';
      $('qa-banner').checked = Boolean(cfg.banner?.enabled);
      $('qa-submissions').checked = cfg.features.leaderboardSubmissions !== false;
      $('qa-maintenance').checked = Boolean(cfg.maintenance?.enabled);
    }

    if (h) {
      $('kpi-health').textContent = h.status;
      const aiCount = Array.isArray(h.ai) ? h.ai.length : 0;
      $('kpi-health-sub').textContent = `${h.node} · ${aiCount} AI ${aiCount === 1 ? 'model' : 'models'} · port ${h.port}`;
    }

    const recent = state.records.slice(0, 5);
    const tbody = $('overview-recent-body');
    if (!recent.length) {
      tbody.innerHTML = '<tr><td colspan="4" class="empty-cell">No planting drives yet.</td></tr>';
      return;
    }
    tbody.innerHTML = recent.map(r => `
      <tr>
        <td class="td-strong">${escapeHtml(r.name)}</td>
        <td><span class="cat-badge ${r.category === 'ngo' ? 'ngo' : 'individual'}">${r.category === 'ngo' ? 'NGO' : 'Individual'}</span></td>
        <td>${escapeHtml(r.location)}</td>
        <td class="num">${fmtNum(r.trees)}</td>
      </tr>
    `).join('');
  }

  function renderBrandingForm() {
    const cfg = state.config;
    if (!cfg) return;
    $('cfg-site-title').value = cfg.branding?.siteTitle || '';
    $('cfg-forest-title').value = cfg.branding?.forestTitle || '';
    $('cfg-river-title').value = cfg.branding?.riverTitle || '';
    $('cfg-hazard-title').value = cfg.branding?.hazardTitle || '';
    $('cfg-default-mode').value = cfg.branding?.defaultMode === 'river' ? 'river' : 'forest';

    $('cfg-banner-enabled').checked = Boolean(cfg.banner?.enabled);
    $('cfg-banner-text').value = cfg.banner?.text || '';
    $('cfg-banner-tone').value = ['info', 'success', 'warning'].includes(cfg.banner?.tone) ? cfg.banner.tone : 'info';
    $('cfg-banner-link-label').value = cfg.banner?.linkLabel || '';
    $('cfg-banner-link-url').value = cfg.banner?.linkUrl || '';

    $('cfg-maint-enabled').checked = Boolean(cfg.maintenance?.enabled);
    $('cfg-maint-message').value = cfg.maintenance?.message || '';
    updateBannerPreview();
  }

  function updateBannerPreview() {
    const preview = $('banner-preview');
    const textEl = $('banner-preview-text');
    const linkEl = $('banner-preview-link');
    const tone = $('cfg-banner-tone').value;
    const text = $('cfg-banner-text').value.trim();
    const linkLabel = $('cfg-banner-link-label').value.trim();
    const linkUrl = $('cfg-banner-link-url').value.trim();

    preview.className = `banner-preview ${['info', 'success', 'warning'].includes(tone) ? tone : 'info'}`;
    textEl.textContent = text || 'Enter a banner message above to preview it here.';
    if (linkUrl) {
      linkEl.textContent = linkLabel || 'Learn more';
      linkEl.hidden = false;
    } else {
      linkEl.hidden = true;
    }
  }

  function renderFeaturesForm() {
    const cfg = state.config;
    if (!cfg) return;
    $('ft-hazard-lens').checked = cfg.features?.hazardLens !== false;
    $('ft-leaderboard').checked = cfg.features?.leaderboard !== false;
    $('ft-lb-submissions').checked = cfg.features?.leaderboardSubmissions !== false;
    $('ft-tree-planner').checked = cfg.features?.treePlanner !== false;
    $('ft-treeko').checked = cfg.features?.treeko !== false;
    $('ft-aqua').checked = cfg.features?.aqua !== false;
    $('ft-tree-shop').checked = cfg.features?.treeShop !== false;
    $('ft-shop-orders').checked = cfg.features?.shopOrders !== false;

    $('cfg-radius').value = cfg.forest?.defaultRadiusKm ?? 10;
    $('cfg-lat').value = cfg.forest?.defaultLat ?? 20;
    $('cfg-lon').value = cfg.forest?.defaultLon ?? 0;
    $('cfg-zoom').value = cfg.forest?.defaultZoom ?? 3;
  }

  function renderLeaderboardTable() {
    const tbody = $('lb-admin-body');
    const q = state.lbSearch.toLowerCase();
    const rows = state.records.filter(r => {
      if (state.lbFilter !== 'all' && r.category !== state.lbFilter) return false;
      if (!q) return true;
      return r.name.toLowerCase().includes(q) || r.location.toLowerCase().includes(q);
    });

    if (!rows.length) {
      tbody.innerHTML = '<tr><td colspan="6" class="empty-cell">No matching planting drives.</td></tr>';
      return;
    }

    tbody.innerHTML = rows.map(r => {
      const coords = Number.isFinite(r.lat) && Number.isFinite(r.lon)
        ? `${Number(r.lat).toFixed(4)}, ${Number(r.lon).toFixed(4)}`
        : '—';
      const confirming = state.pendingDeleteId === r.id;
      const actionsHtml = confirming
        ? `
          <div class="row-actions">
            <button type="button" class="btn btn-danger btn-sm" data-act="confirm-del" data-id="${escapeHtml(r.id)}">Confirm</button>
            <button type="button" class="btn btn-secondary btn-sm" data-act="cancel-del">Cancel</button>
          </div>`
        : `
          <div class="row-actions">
            <button type="button" class="btn btn-secondary btn-sm" data-act="edit" data-id="${escapeHtml(r.id)}">Edit</button>
            <button type="button" class="btn btn-danger-outline btn-sm" data-act="ask-del" data-id="${escapeHtml(r.id)}">Delete</button>
          </div>`;
      return `
        <tr>
          <td class="td-strong">${escapeHtml(r.name)}</td>
          <td><span class="cat-badge ${r.category === 'ngo' ? 'ngo' : 'individual'}">${r.category === 'ngo' ? 'NGO' : 'Individual'}</span></td>
          <td class="num">${fmtNum(r.trees)}</td>
          <td>${escapeHtml(r.location)}</td>
          <td class="td-mono">${coords}</td>
          <td class="num">${actionsHtml}</td>
        </tr>
      `;
    }).join('');
  }

  function renderPresets() {
    const list = state.presetsDraft[state.presetTab] || [];
    $('presets-count-note').textContent = `${list.length} / 12 presets`;
    const container = $('preset-rows');
    if (!list.length) {
      container.innerHTML = '<div class="empty-cell">No presets in this category. Add one below.</div>';
      return;
    }
    container.innerHTML = list.map((p, idx) => `
      <div class="preset-row" data-idx="${idx}">
        <input type="text" class="input preset-name" value="${escapeHtml(p.name)}" maxlength="80" aria-label="Preset name" />
        <input type="number" class="input preset-lat" value="${p.lat}" min="-85" max="85" step="any" aria-label="Preset latitude" />
        <input type="number" class="input preset-lon" value="${p.lon}" min="-180" max="180" step="any" aria-label="Preset longitude" />
        <button type="button" class="btn btn-danger-outline btn-sm" data-remove-preset="${idx}">Remove</button>
      </div>
    `).join('');
  }

  function renderShop() {
    const shop = state.shop || {};
    const stats = shop.stats || {};

    // KPIs
    if ($('shop-kpi-products')) {
      $('shop-kpi-products').textContent = fmtNum(stats.availableProducts ?? 0);
      $('shop-kpi-products-sub').textContent = `${fmtNum(stats.products ?? 0)} total in catalogue`;
      $('shop-kpi-orders').textContent = fmtNum(stats.orders ?? 0);
      $('shop-kpi-orders-sub').textContent = `${fmtNum(stats.treesOrdered ?? 0)} trees ordered`;
      $('shop-kpi-pending').textContent = fmtNum(stats.pendingOrders ?? 0);
      $('shop-kpi-revenue').textContent = fmtMoney(stats.revenue ?? 0);
    }

    renderShopProducts();
    renderShopOrders();
  }

  function renderShopProducts() {
    const tbody = $('shop-products-body');
    if (!tbody) return;
    const products = state.shop?.products || [];
    if (!products.length) {
      tbody.innerHTML = '<tr><td colspan="5" class="empty-cell">No trees in the catalogue yet. Add one above.</td></tr>';
      return;
    }
    tbody.innerHTML = products.map(p => {
      const confirming = state.pendingTreeDeleteId === p.id;
      const actions = confirming
        ? `<div class="row-actions">
             <button type="button" class="btn btn-danger btn-sm" data-shop-act="confirm-del-tree" data-id="${escapeHtml(p.id)}">Confirm</button>
             <button type="button" class="btn btn-secondary btn-sm" data-shop-act="cancel-del-tree">Cancel</button>
           </div>`
        : `<div class="row-actions">
             <button type="button" class="btn btn-secondary btn-sm" data-shop-act="edit-tree" data-id="${escapeHtml(p.id)}">Edit</button>
             <button type="button" class="btn btn-danger-outline btn-sm" data-shop-act="ask-del-tree" data-id="${escapeHtml(p.id)}">Delete</button>
           </div>`;
      const sci = p.scientificName ? `<div class="td-sub">${escapeHtml(p.scientificName)}</div>` : '';
      const statusBadge = p.available
        ? '<span class="cat-badge ngo">Available</span>'
        : '<span class="cat-badge individual">Hidden</span>';
      return `
        <tr>
          <td class="td-strong">${escapeHtml(p.name)}${sci}</td>
          <td><span class="tag-badge">${escapeHtml(TAG_LABELS[p.tag] || p.tag || 'Other')}</span></td>
          <td class="num td-mono">${fmtMoney(p.price)}</td>
          <td>${statusBadge}</td>
          <td class="num">${actions}</td>
        </tr>`;
    }).join('');
  }

  function renderShopOrders() {
    const tbody = $('shop-orders-body');
    if (!tbody) return;
    const all = state.shop?.orders || [];
    const orders = state.orderFilter === 'all' ? all : all.filter(o => o.status === state.orderFilter);
    if (!orders.length) {
      tbody.innerHTML = '<tr><td colspan="6" class="empty-cell">No orders in this view.</td></tr>';
      return;
    }
    tbody.innerHTML = orders.map(o => {
      const itemsSummary = (o.items || [])
        .map(i => `${escapeHtml(i.name)} ×${fmtNum(i.qty)}`)
        .join(', ');
      const confirming = state.pendingOrderDeleteId === o.id;
      const statusSelect = `
        <select class="input input-sm order-status-select" data-order-id="${escapeHtml(o.id)}" aria-label="Order status">
          ${(state.shop?.statuses || ['pending', 'confirmed', 'fulfilled', 'cancelled']).map(s =>
            `<option value="${s}" ${o.status === s ? 'selected' : ''}>${STATUS_LABELS[s] || s}</option>`).join('')}
        </select>`;
      const delAction = confirming
        ? `<div class="row-actions">
             <button type="button" class="btn btn-danger btn-sm" data-shop-act="confirm-del-order" data-id="${escapeHtml(o.id)}">Confirm</button>
             <button type="button" class="btn btn-secondary btn-sm" data-shop-act="cancel-del-order">Cancel</button>
           </div>`
        : `<button type="button" class="btn btn-danger-outline btn-sm" data-shop-act="ask-del-order" data-id="${escapeHtml(o.id)}">Delete</button>`;
      const contact = escapeHtml(o.contact || '');
      const loc = o.location ? ` · ${escapeHtml(o.location)}` : '';
      const note = o.note ? `<div class="td-sub">Note: ${escapeHtml(o.note)}</div>` : '';
      const date = o.createdAt ? new Date(o.createdAt).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' }) : '';
      return `
        <tr class="order-row status-${escapeHtml(o.status)}">
          <td class="td-mono">${escapeHtml(o.reference || o.id.slice(0, 8))}<div class="td-sub">${escapeHtml(date)}</div></td>
          <td class="td-strong">${escapeHtml(o.buyerName)}
            <div class="td-sub">${escapeHtml(o.buyerType === 'ngo' ? 'NGO' : 'Individual')} · ${contact}${loc}</div>
            ${note}
          </td>
          <td>${fmtNum(o.totalTrees)}<div class="td-sub">${itemsSummary}</div></td>
          <td class="num td-mono">${fmtMoney(o.total)}</td>
          <td>${statusSelect}</td>
          <td class="num">${delAction}</td>
        </tr>`;
    }).join('');
  }

  function openTreeEditor(product = null) {
    const card = $('tree-editor-card');
    card.classList.remove('hidden');
    setInlineStatus('status-tree', '', '');
    if (product) {
      $('tree-editor-title').textContent = `Edit Tree: ${product.name}`;
      $('tree-id').value = product.id;
      $('tree-name').value = product.name;
      $('tree-sci').value = product.scientificName || '';
      $('tree-price').value = product.price;
      $('tree-tag').value = product.tag || 'other';
      $('tree-available').value = String(product.available !== false);
      $('tree-desc').value = product.description || '';
    } else {
      $('tree-editor-title').textContent = 'Add Tree';
      $('tree-id').value = '';
      $('tree-name').value = '';
      $('tree-sci').value = '';
      $('tree-price').value = '';
      $('tree-tag').value = 'native';
      $('tree-available').value = 'true';
      $('tree-desc').value = '';
    }
    $('tree-name').focus();
  }

  function closeTreeEditor() {
    $('tree-editor-card').classList.add('hidden');
    $('tree-id').value = '';
    setInlineStatus('status-tree', '', '');
  }

  async function refreshShop() {
    try {
      const data = await api('/api/admin27/shop');
      state.shop = data;
      renderShop();
    } catch (err) {
      showToast('error', `Failed to load shop: ${err.message}`);
    }
  }

  function syncPresetsFromDom() {
    const rows = [...$('preset-rows').querySelectorAll('.preset-row')];
    state.presetsDraft[state.presetTab] = rows.map(row => ({
      name: row.querySelector('.preset-name').value.trim(),
      lat: Number(row.querySelector('.preset-lat').value),
      lon: Number(row.querySelector('.preset-lon').value),
    }));
  }

  async function saveConfigPatch(patch, statusId, buttonEl, successMsg) {
    if (buttonEl) buttonEl.disabled = true;
    if (statusId) setInlineStatus(statusId, 'info', 'Saving…');
    try {
      const data = await api('/api/admin27/config', {
        method: 'PUT',
        body: JSON.stringify(patch),
      });
      state.config = data.config;
      state.presetsDraft = {
        river: structuredClone(data.config?.hazardPresets?.river || []),
        forest: structuredClone(data.config?.hazardPresets?.forest || []),
      };
      renderOverview();
      renderBrandingForm();
      renderFeaturesForm();
      renderPresets();
      if (statusId) setInlineStatus(statusId, 'success', successMsg);
      showToast('success', successMsg);
    } catch (err) {
      if (statusId) setInlineStatus(statusId, 'error', err.message);
      showToast('error', err.message);
      renderOverview();
    } finally {
      if (buttonEl) buttonEl.disabled = false;
    }
  }

  function openDriveEditor(record = null) {
    const card = $('lb-editor-card');
    card.classList.remove('hidden');
    setInlineStatus('status-drive', '', '');
    if (record) {
      $('lb-editor-title').textContent = `Edit Drive: ${record.name}`;
      $('drive-id').value = record.id;
      $('drive-category').value = record.category;
      $('drive-name').value = record.name;
      $('drive-trees').value = record.trees;
      $('drive-location').value = record.location;
      $('drive-lat').value = Number.isFinite(record.lat) ? record.lat : '';
      $('drive-lon').value = Number.isFinite(record.lon) ? record.lon : '';
    } else {
      $('lb-editor-title').textContent = 'Add Planting Drive';
      $('drive-id').value = '';
      $('drive-category').value = state.lbFilter === 'individual' ? 'individual' : 'ngo';
      $('drive-name').value = '';
      $('drive-trees').value = '';
      $('drive-location').value = '';
      $('drive-lat').value = '';
      $('drive-lon').value = '';
    }
    $('drive-name').focus();
  }

  function closeDriveEditor() {
    $('lb-editor-card').classList.add('hidden');
    $('drive-id').value = '';
    setInlineStatus('status-drive', '', '');
  }

  function bindEvents() {
    document.querySelectorAll('.nav-item').forEach(btn => {
      btn.addEventListener('click', () => switchSection(btn.dataset.section));
    });

    $('btn-refresh-overview').addEventListener('click', loadOverview);
    $('btn-goto-lb').addEventListener('click', () => switchSection('leaderboard'));

    // Quick controls
    $('qa-banner').addEventListener('change', e => {
      const enabled = e.target.checked;
      if (enabled && !state.config?.banner?.text) {
        e.target.checked = false;
        switchSection('branding');
        setInlineStatus('status-branding', 'info', 'Enter a banner message first, then save.');
        $('cfg-banner-text').focus();
        return;
      }
      saveConfigPatch({ banner: { enabled } }, null, null, enabled ? 'Announcement banner enabled.' : 'Announcement banner hidden.');
    });

    $('qa-submissions').addEventListener('change', e => {
      const enabled = e.target.checked;
      saveConfigPatch({ features: { leaderboardSubmissions: enabled } }, null, null, enabled ? 'Public submissions enabled.' : 'Public submissions paused.');
    });

    $('qa-maintenance').addEventListener('change', e => {
      const enabled = e.target.checked;
      saveConfigPatch({ maintenance: { enabled } }, null, null, enabled ? 'Maintenance mode enabled.' : 'Maintenance mode disabled.');
    });

    // Live banner preview inputs
    ['cfg-banner-text', 'cfg-banner-tone', 'cfg-banner-link-label', 'cfg-banner-link-url'].forEach(id => {
      $(id).addEventListener('input', updateBannerPreview);
      $(id).addEventListener('change', updateBannerPreview);
    });

    // Branding form save
    $('form-branding').addEventListener('submit', e => {
      e.preventDefault();
      const patch = {
        branding: {
          siteTitle: $('cfg-site-title').value,
          forestTitle: $('cfg-forest-title').value,
          riverTitle: $('cfg-river-title').value,
          hazardTitle: $('cfg-hazard-title').value,
          defaultMode: $('cfg-default-mode').value,
        },
        banner: {
          enabled: $('cfg-banner-enabled').checked,
          text: $('cfg-banner-text').value,
          tone: $('cfg-banner-tone').value,
          linkLabel: $('cfg-banner-link-label').value,
          linkUrl: $('cfg-banner-link-url').value,
        },
        maintenance: {
          enabled: $('cfg-maint-enabled').checked,
          message: $('cfg-maint-message').value,
        },
      };
      saveConfigPatch(patch, 'status-branding', $('btn-save-branding'), 'Site branding and banner updated.');
    });

    // Reset site config (two-step inline)
    $('btn-reset-config').addEventListener('click', () => {
      $('btn-reset-config').classList.add('hidden');
      $('confirm-reset-config').classList.remove('hidden');
    });
    $('btn-reset-config-no').addEventListener('click', () => {
      $('confirm-reset-config').classList.add('hidden');
      $('btn-reset-config').classList.remove('hidden');
    });
    $('btn-reset-config-yes').addEventListener('click', async () => {
      $('btn-reset-config-yes').disabled = true;
      try {
        const data = await api('/api/admin27/config/reset', { method: 'POST', body: '{}' });
        state.config = data.config;
        state.presetsDraft = {
          river: structuredClone(data.config?.hazardPresets?.river || []),
          forest: structuredClone(data.config?.hazardPresets?.forest || []),
        };
        renderAll();
        setInlineStatus('status-branding', 'success', 'Site configuration reset to defaults.');
        showToast('success', 'Site configuration reset to defaults.');
      } catch (err) {
        setInlineStatus('status-branding', 'error', err.message);
        showToast('error', err.message);
      } finally {
        $('btn-reset-config-yes').disabled = false;
        $('confirm-reset-config').classList.add('hidden');
        $('btn-reset-config').classList.remove('hidden');
      }
    });

    // Features & Defaults form save
    $('form-features').addEventListener('submit', e => {
      e.preventDefault();
      const patch = {
        features: {
          hazardLens: $('ft-hazard-lens').checked,
          leaderboard: $('ft-leaderboard').checked,
          leaderboardSubmissions: $('ft-lb-submissions').checked,
          treePlanner: $('ft-tree-planner').checked,
          treeko: $('ft-treeko').checked,
          aqua: $('ft-aqua').checked,
          treeShop: $('ft-tree-shop').checked,
          shopOrders: $('ft-shop-orders').checked,
        },
        forest: {
          defaultRadiusKm: $('cfg-radius').value,
          defaultLat: $('cfg-lat').value,
          defaultLon: $('cfg-lon').value,
          defaultZoom: $('cfg-zoom').value,
        },
      };
      saveConfigPatch(patch, 'status-features', $('btn-save-features'), 'Features and map defaults saved.');
    });

    // Leaderboard filters & search
    document.querySelectorAll('[data-lb-filter]').forEach(btn => {
      btn.addEventListener('click', () => {
        state.lbFilter = btn.dataset.lbFilter;
        document.querySelectorAll('[data-lb-filter]').forEach(b => b.classList.toggle('active', b === btn));
        renderLeaderboardTable();
      });
    });

    $('lb-admin-search').addEventListener('input', e => {
      state.lbSearch = e.target.value.trim();
      renderLeaderboardTable();
    });

    $('btn-open-add-drive').addEventListener('click', () => openDriveEditor(null));
    $('btn-cancel-drive').addEventListener('click', closeDriveEditor);

    // Save Drive (Add or Edit)
    $('form-drive').addEventListener('submit', async e => {
      e.preventDefault();
      const id = $('drive-id').value.trim();
      const latRaw = $('drive-lat').value.trim();
      const lonRaw = $('drive-lon').value.trim();
      const payload = {
        category: $('drive-category').value,
        name: $('drive-name').value.trim(),
        trees: $('drive-trees').value.trim(),
        location: $('drive-location').value.trim(),
        ...(latRaw !== '' || lonRaw !== '' ? { lat: latRaw, lon: lonRaw } : { lat: null, lon: null }),
      };

      const btn = $('btn-save-drive');
      btn.disabled = true;
      setInlineStatus('status-drive', 'info', 'Saving drive…');
      try {
        const data = id
          ? await api(`/api/admin27/leaderboard/${encodeURIComponent(id)}`, { method: 'PUT', body: JSON.stringify(payload) })
          : await api('/api/admin27/leaderboard', { method: 'POST', body: JSON.stringify(payload) });
        state.leaderboard = data.leaderboard;
        state.records = data.records || [];
        renderOverview();
        renderLeaderboardTable();
        closeDriveEditor();
        showToast('success', id ? 'Planting drive updated.' : 'Planting drive added.');
      } catch (err) {
        setInlineStatus('status-drive', 'error', err.message);
      } finally {
        btn.disabled = false;
      }
    });

    // Table Edit / Delete inline actions
    $('lb-admin-body').addEventListener('click', async e => {
      const btn = e.target.closest('button[data-act]');
      if (!btn) return;
      const act = btn.dataset.act;
      const id = btn.dataset.id;

      if (act === 'edit') {
        const rec = state.records.find(r => r.id === id);
        if (rec) openDriveEditor(rec);
        return;
      }
      if (act === 'ask-del') {
        state.pendingDeleteId = id;
        renderLeaderboardTable();
        return;
      }
      if (act === 'cancel-del') {
        state.pendingDeleteId = null;
        renderLeaderboardTable();
        return;
      }
      if (act === 'confirm-del') {
        btn.disabled = true;
        try {
          const data = await api(`/api/admin27/leaderboard/${encodeURIComponent(id)}`, { method: 'DELETE' });
          state.pendingDeleteId = null;
          state.leaderboard = data.leaderboard;
          state.records = data.records || [];
          renderOverview();
          renderLeaderboardTable();
          showToast('success', 'Planting drive deleted.');
        } catch (err) {
          showToast('error', err.message);
          btn.disabled = false;
        }
      }
    });

    // Reset leaderboard to seed (two-step inline)
    $('btn-reset-lb').addEventListener('click', () => {
      $('btn-reset-lb').classList.add('hidden');
      $('confirm-reset-lb').classList.remove('hidden');
    });
    $('btn-reset-lb-no').addEventListener('click', () => {
      $('confirm-reset-lb').classList.add('hidden');
      $('btn-reset-lb').classList.remove('hidden');
    });
    $('btn-reset-lb-yes').addEventListener('click', async () => {
      $('btn-reset-lb-yes').disabled = true;
      try {
        const data = await api('/api/admin27/leaderboard/reset', { method: 'POST', body: '{}' });
        state.leaderboard = data.leaderboard;
        state.records = data.records || [];
        state.pendingDeleteId = null;
        closeDriveEditor();
        renderOverview();
        renderLeaderboardTable();
        showToast('success', 'Leaderboard restored to seed entries.');
      } catch (err) {
        showToast('error', err.message);
      } finally {
        $('btn-reset-lb-yes').disabled = false;
        $('confirm-reset-lb').classList.add('hidden');
        $('btn-reset-lb').classList.remove('hidden');
      }
    });

    // ===== Tree Shop =====
    $('btn-refresh-shop').addEventListener('click', refreshShop);
    $('btn-open-add-tree').addEventListener('click', () => openTreeEditor(null));
    $('btn-cancel-tree').addEventListener('click', closeTreeEditor);

    // Save Tree (add or edit)
    $('form-tree').addEventListener('submit', async e => {
      e.preventDefault();
      const id = $('tree-id').value.trim();
      const payload = {
        name: $('tree-name').value.trim(),
        scientificName: $('tree-sci').value.trim(),
        price: $('tree-price').value.trim(),
        tag: $('tree-tag').value,
        available: $('tree-available').value === 'true',
        description: $('tree-desc').value.trim(),
      };
      const btn = $('btn-save-tree');
      btn.disabled = true;
      setInlineStatus('status-tree', 'info', 'Saving tree…');
      try {
        const data = id
          ? await api(`/api/admin27/shop/products/${encodeURIComponent(id)}`, { method: 'PUT', body: JSON.stringify(payload) })
          : await api('/api/admin27/shop/products', { method: 'POST', body: JSON.stringify(payload) });
        state.shop.products = data.products || state.shop.products;
        state.shop.stats = data.stats || state.shop.stats;
        renderShop();
        closeTreeEditor();
        showToast('success', id ? 'Tree updated.' : 'Tree added to the shop.');
      } catch (err) {
        setInlineStatus('status-tree', 'error', err.message);
      } finally {
        btn.disabled = false;
      }
    });

    // Product table actions
    $('shop-products-body').addEventListener('click', async e => {
      const btn = e.target.closest('button[data-shop-act]');
      if (!btn) return;
      const act = btn.dataset.shopAct;
      const id = btn.dataset.id;
      if (act === 'edit-tree') {
        const p = state.shop.products.find(x => x.id === id);
        if (p) openTreeEditor(p);
        return;
      }
      if (act === 'ask-del-tree') { state.pendingTreeDeleteId = id; renderShopProducts(); return; }
      if (act === 'cancel-del-tree') { state.pendingTreeDeleteId = null; renderShopProducts(); return; }
      if (act === 'confirm-del-tree') {
        btn.disabled = true;
        try {
          const data = await api(`/api/admin27/shop/products/${encodeURIComponent(id)}`, { method: 'DELETE' });
          state.pendingTreeDeleteId = null;
          state.shop.products = data.products || [];
          state.shop.stats = data.stats || state.shop.stats;
          renderShop();
          showToast('success', 'Tree removed from the shop.');
        } catch (err) {
          showToast('error', err.message);
          btn.disabled = false;
        }
      }
    });

    // Reset catalogue (two-step)
    $('btn-reset-shop').addEventListener('click', () => {
      $('btn-reset-shop').classList.add('hidden');
      $('confirm-reset-shop').classList.remove('hidden');
    });
    $('btn-reset-shop-no').addEventListener('click', () => {
      $('confirm-reset-shop').classList.add('hidden');
      $('btn-reset-shop').classList.remove('hidden');
    });
    $('btn-reset-shop-yes').addEventListener('click', async () => {
      $('btn-reset-shop-yes').disabled = true;
      try {
        const data = await api('/api/admin27/shop/products/reset', { method: 'POST', body: '{}' });
        state.shop.products = data.products || [];
        state.shop.stats = data.stats || state.shop.stats;
        state.pendingTreeDeleteId = null;
        closeTreeEditor();
        renderShop();
        showToast('success', 'Tree catalogue reset to defaults.');
      } catch (err) {
        showToast('error', err.message);
      } finally {
        $('btn-reset-shop-yes').disabled = false;
        $('confirm-reset-shop').classList.add('hidden');
        $('btn-reset-shop').classList.remove('hidden');
      }
    });

    // Order status filter
    document.querySelectorAll('[data-order-filter]').forEach(b => {
      b.addEventListener('click', () => {
        state.orderFilter = b.dataset.orderFilter;
        document.querySelectorAll('[data-order-filter]').forEach(x => x.classList.toggle('active', x === b));
        renderShopOrders();
      });
    });

    // Order status change (event delegation on change)
    $('shop-orders-body').addEventListener('change', async e => {
      const sel = e.target.closest('.order-status-select');
      if (!sel) return;
      const id = sel.dataset.orderId;
      const status = sel.value;
      sel.disabled = true;
      try {
        const data = await api(`/api/admin27/shop/orders/${encodeURIComponent(id)}`, { method: 'PUT', body: JSON.stringify({ status }) });
        state.shop.orders = data.orders || state.shop.orders;
        state.shop.stats = data.stats || state.shop.stats;
        renderShop();
        showToast('success', `Order marked ${STATUS_LABELS[status] || status}.`);
      } catch (err) {
        showToast('error', err.message);
        renderShopOrders();
      }
    });

    // Order delete actions
    $('shop-orders-body').addEventListener('click', async e => {
      const btn = e.target.closest('button[data-shop-act]');
      if (!btn) return;
      const act = btn.dataset.shopAct;
      const id = btn.dataset.id;
      if (act === 'ask-del-order') { state.pendingOrderDeleteId = id; renderShopOrders(); return; }
      if (act === 'cancel-del-order') { state.pendingOrderDeleteId = null; renderShopOrders(); return; }
      if (act === 'confirm-del-order') {
        btn.disabled = true;
        try {
          const data = await api(`/api/admin27/shop/orders/${encodeURIComponent(id)}`, { method: 'DELETE' });
          state.pendingOrderDeleteId = null;
          state.shop.orders = data.orders || [];
          state.shop.stats = data.stats || state.shop.stats;
          renderShop();
          showToast('success', 'Order deleted.');
        } catch (err) {
          showToast('error', err.message);
          btn.disabled = false;
        }
      }
    });

    // Hazard Presets tabs, add, remove, save
    document.querySelectorAll('[data-preset-tab]').forEach(btn => {
      btn.addEventListener('click', () => {
        syncPresetsFromDom();
        state.presetTab = btn.dataset.presetTab;
        document.querySelectorAll('[data-preset-tab]').forEach(b => b.classList.toggle('active', b === btn));
        renderPresets();
      });
    });

    $('preset-rows').addEventListener('click', e => {
      const btn = e.target.closest('button[data-remove-preset]');
      if (!btn) return;
      syncPresetsFromDom();
      const idx = Number(btn.dataset.removePreset);
      state.presetsDraft[state.presetTab].splice(idx, 1);
      renderPresets();
    });

    $('btn-add-preset').addEventListener('click', () => {
      syncPresetsFromDom();
      const name = $('new-preset-name').value.trim();
      const lat = Number($('new-preset-lat').value);
      const lon = Number($('new-preset-lon').value);
      if (name.length < 2 || name.length > 80) {
        setInlineStatus('status-presets', 'error', 'Preset name must be 2 to 80 characters.');
        return;
      }
      if (!Number.isFinite(lat) || lat < -85 || lat > 85 || !Number.isFinite(lon) || lon < -180 || lon > 180) {
        setInlineStatus('status-presets', 'error', 'Enter valid latitude (-85..85) and longitude (-180..180).');
        return;
      }
      if (state.presetsDraft[state.presetTab].length >= 12) {
        setInlineStatus('status-presets', 'error', 'Maximum of 12 presets per mode.');
        return;
      }
      state.presetsDraft[state.presetTab].push({
        name,
        lat: Number(lat.toFixed(5)),
        lon: Number(lon.toFixed(5)),
      });
      $('new-preset-name').value = '';
      $('new-preset-lat').value = '';
      $('new-preset-lon').value = '';
      setInlineStatus('status-presets', 'info', 'Preset added to list. Click Save Presets to publish.');
      renderPresets();
    });

    $('btn-save-presets').addEventListener('click', () => {
      syncPresetsFromDom();
      saveConfigPatch(
        { hazardPresets: state.presetsDraft },
        'status-presets',
        $('btn-save-presets'),
        'Hazard presets saved.'
      );
    });
  }

  bindEvents();
  loadOverview();
})();

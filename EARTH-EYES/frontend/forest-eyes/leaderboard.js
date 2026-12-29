/**
 * Forest Eyes — Planting Leaderboard (leaderboard.js)
 * ==================================================
 * Loaded after app.js. Provides a modal leaderboard with two categories
 * (NGOs and Individuals), ranking contributors by total trees planted and
 * location, plus a submission form backed by /api/v1/leaderboard.
 */
(function () {
  'use strict';

  const $ = id => document.getElementById(id);
  const triggerBtn = $('leaderboard-btn');
  const plantingLogBtn = $('planting-log-btn');
  if (!triggerBtn) return;

  const API_BASE = window.FORESTEYES_API_BASE || '';
  const NOMINATIM_SEARCH = 'https://nominatim.openstreetmap.org/search';
  const MAX_TREES = 10_000_000;

  const PIN_SVG =
    '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<path d="M21 10c0 7-9 13-9 13s-9-6-9-13a9 9 0 0 1 18 0z"></path>' +
    '<circle cx="12" cy="10" r="3"></circle>' +
    '</svg>';

  const escapeHtml = s => String(s ?? '').replace(/[&<>"']/g, c => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  }[c]));

  const fmtNum = n => Number(n || 0).toLocaleString('en-US');

  let overlay = null;
  let modal = null;
  let lastFocus = null;

  let activeTab = 'ngo';
  let formCategory = 'ngo';
  let searchQuery = '';
  let leaderboardData = null;
  let loadState = 'idle'; // 'idle' | 'loading' | 'ready' | 'error'
  let loadError = '';
  let highlightKey = null;
  let highlightTimer = null;

  let formCoords = null; // { lat, lon } or null
  let suggestTimer = null;
  let suggestSeq = 0;
  let submitting = false;

  // Cached DOM references inside the modal
  const ui = {};

  function tellShell(open) {
    if (window.parent !== window) {
      window.parent.postMessage({ type: 'APP_MODAL', open }, location.origin);
    }
  }

  function currentMapPlace() {
    const lat = parseFloat($('lat-input')?.value);
    const lon = parseFloat($('lng-input')?.value);
    if (!Number.isFinite(lat) || !Number.isFinite(lon) || Math.abs(lat) > 85 || Math.abs(lon) > 180) {
      return null;
    }
    const coordsLabel = `${lat.toFixed(4)}, ${lon.toFixed(4)}`;
    const named = (typeof lastName !== 'undefined' && lastName) ? String(lastName).trim() : '';
    const searchVal = $('location-search')?.value?.trim() || '';
    const location = named || searchVal || coordsLabel;
    return { lat: Number(lat.toFixed(5)), lon: Number(lon.toFixed(5)), location };
  }

  function build() {
    overlay = document.createElement('div');
    overlay.className = 'lb-overlay hidden';
    overlay.innerHTML = `
      <section class="lb-modal" role="dialog" aria-modal="true" aria-labelledby="lb-title" tabindex="-1">
        <header class="lb-head">
          <div class="lb-titles">
            <h2 class="lb-title" id="lb-title">Planting Leaderboard</h2>
            <p class="lb-sub">Trees planted by NGOs and individuals across locations</p>
          </div>
          <button type="button" class="lb-close" id="lb-close" aria-label="Close leaderboard">×</button>
        </header>

        <div class="lb-toolbar">
          <div class="lb-tabs" role="tablist" aria-label="Leaderboard categories">
            <button type="button" class="lb-tab active" id="lb-tab-ngo" data-cat="ngo" role="tab" aria-selected="true">
              <span>NGOs</span>
              <span class="lb-tab-count" id="lb-count-ngo">0</span>
            </button>
            <button type="button" class="lb-tab" id="lb-tab-individual" data-cat="individual" role="tab" aria-selected="false">
              <span>Individuals</span>
              <span class="lb-tab-count" id="lb-count-individual">0</span>
            </button>
          </div>
          <div class="lb-search-wrap">
            <input type="search" class="lb-search" id="lb-search" placeholder="Filter by name or location..." aria-label="Filter leaderboard by name or location" autocomplete="off" />
          </div>
        </div>

        <div class="lb-summary" id="lb-summary">
          <div class="lb-metric">
            <span class="lb-metric-label">Trees planted</span>
            <strong class="lb-metric-val" id="lb-sum-trees">—</strong>
          </div>
          <div class="lb-metric">
            <span class="lb-metric-label" id="lb-sum-who-label">NGOs</span>
            <strong class="lb-metric-val" id="lb-sum-who">—</strong>
          </div>
          <div class="lb-metric">
            <span class="lb-metric-label">Locations</span>
            <strong class="lb-metric-val" id="lb-sum-locs">—</strong>
          </div>
        </div>

        <div class="lb-body">
          <div class="lb-grid">
            <div class="lb-list-pane">
              <div class="lb-table-head" id="lb-table-head">
                <span>Rank</span>
                <span id="lb-col-who">NGO</span>
                <span>Location</span>
                <span class="lb-col-right">Trees planted</span>
              </div>
              <div class="lb-rows" id="lb-rows" role="list"></div>
            </div>

            <aside class="lb-form-pane" aria-labelledby="lb-form-heading">
              <h3 class="lb-form-title" id="lb-form-heading">Log planted trees</h3>
              <p class="lb-form-desc">Record a completed planting drive to update the live rankings.</p>

              <form id="lb-form" class="lb-form" novalidate>
                <div class="lb-field">
                  <span class="lb-label">Category</span>
                  <div class="lb-seg" role="group" aria-label="Contributor category">
                    <button type="button" class="lb-seg-btn active" data-form-cat="ngo" aria-pressed="true">NGO</button>
                    <button type="button" class="lb-seg-btn" data-form-cat="individual" aria-pressed="false">Individual</button>
                  </div>
                </div>

                <div class="lb-field">
                  <label class="lb-label" for="lb-name" id="lb-name-label">NGO / Organization name</label>
                  <input type="text" id="lb-name" class="lb-input" maxlength="80" placeholder="e.g. Green Canopy Trust" autocomplete="organization" />
                </div>

                <div class="lb-field">
                  <label class="lb-label" for="lb-trees">Trees planted</label>
                  <input type="number" id="lb-trees" class="lb-input" min="1" max="10000000" step="1" inputmode="numeric" placeholder="e.g. 1250" />
                </div>

                <div class="lb-field lb-loc-field">
                  <div class="lb-label-row">
                    <label class="lb-label" for="lb-location">Location</label>
                    <button type="button" class="lb-use-map" id="lb-use-map">Use map spot</button>
                  </div>
                  <input type="text" id="lb-location" class="lb-input" maxlength="120" placeholder="e.g. Dehradun, Uttarakhand" autocomplete="off" />
                  <div class="lb-suggestions hidden" id="lb-loc-suggestions" role="listbox" aria-label="Location suggestions"></div>
                  <div class="lb-coords-note hidden" id="lb-coords-note"></div>
                </div>

                <div class="lb-status hidden" id="lb-form-status" role="status" aria-live="polite"></div>

                <button type="submit" class="lb-submit" id="lb-submit">Add to Leaderboard</button>
              </form>
              <div class="lb-paused-note hidden" id="lb-paused-note">Public submissions are currently paused by the administrator.</div>
            </aside>
          </div>
        </div>
      </section>
    `;
    document.body.appendChild(overlay);

    modal = overlay.querySelector('.lb-modal');
    ui.closeBtn = $('lb-close');
    ui.tabNgo = $('lb-tab-ngo');
    ui.tabInd = $('lb-tab-individual');
    ui.countNgo = $('lb-count-ngo');
    ui.countInd = $('lb-count-individual');
    ui.search = $('lb-search');
    ui.sumTrees = $('lb-sum-trees');
    ui.sumWhoLabel = $('lb-sum-who-label');
    ui.sumWho = $('lb-sum-who');
    ui.sumLocs = $('lb-sum-locs');
    ui.colWho = $('lb-col-who');
    ui.rows = $('lb-rows');
    ui.form = $('lb-form');
    ui.segBtns = [...overlay.querySelectorAll('.lb-seg-btn')];
    ui.nameLabel = $('lb-name-label');
    ui.nameInput = $('lb-name');
    ui.treesInput = $('lb-trees');
    ui.useMapBtn = $('lb-use-map');
    ui.locationInput = $('lb-location');
    ui.suggestions = $('lb-loc-suggestions');
    ui.coordsNote = $('lb-coords-note');
    ui.formStatus = $('lb-form-status');
    ui.submitBtn = $('lb-submit');
    ui.pausedNote = $('lb-paused-note');

    ui.closeBtn.addEventListener('click', close);
    overlay.addEventListener('mousedown', e => {
      if (e.target === overlay) close();
    });
    overlay.addEventListener('keydown', onKeyDown);

    ui.tabNgo.addEventListener('click', () => setActiveTab('ngo'));
    ui.tabInd.addEventListener('click', () => setActiveTab('individual'));

    ui.search.addEventListener('input', () => {
      searchQuery = ui.search.value.trim().toLowerCase();
      renderList();
    });

    ui.segBtns.forEach(btn => {
      btn.addEventListener('click', () => setFormCategory(btn.dataset.formCat));
    });

    ui.useMapBtn.addEventListener('click', fillFromMapSpot);

    ui.locationInput.addEventListener('input', () => {
      formCoords = null;
      renderCoordsNote();
      clearTimeout(suggestTimer);
      const q = ui.locationInput.value.trim();
      if (q.length < 3) {
        hideSuggestions();
        return;
      }
      suggestTimer = setTimeout(() => fetchSuggestions(q), 350);
    });

    overlay.addEventListener('click', e => {
      if (!ui.suggestions.contains(e.target) && e.target !== ui.locationInput) {
        hideSuggestions();
      }
    });

    ui.form.addEventListener('submit', onSubmit);

    ui.rows.addEventListener('click', e => {
      const retryBtn = e.target.closest('.lb-retry-btn');
      if (retryBtn) {
        fetchLeaderboard();
        return;
      }
      const clearBtn = e.target.closest('.lb-clear-btn');
      if (clearBtn) {
        searchQuery = '';
        ui.search.value = '';
        renderList();
        ui.search.focus();
        return;
      }
      const locBtn = e.target.closest('.lb-loc-btn');
      if (locBtn) {
        const lat = Number(locBtn.dataset.lat);
        const lon = Number(locBtn.dataset.lon);
        const loc = locBtn.dataset.location || '';
        if (Number.isFinite(lat) && Number.isFinite(lon)) {
          jumpToMap(lat, lon, loc);
        }
      }
    });
  }

  function onKeyDown(e) {
    if (e.key === 'Escape') {
      e.stopPropagation();
      if (ui.suggestions && !ui.suggestions.classList.contains('hidden')) {
        hideSuggestions();
        return;
      }
      close();
      return;
    }
    if (e.key === 'Tab') {
      trapFocus(e);
    }
  }

  function trapFocus(e) {
    const focusables = [...modal.querySelectorAll('button, input, [tabindex="0"]')]
      .filter(el => !el.disabled && el.offsetParent !== null);
    if (!focusables.length) return;
    const first = focusables[0];
    const last = focusables[focusables.length - 1];
    if (e.shiftKey && document.activeElement === first) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first.focus();
    }
  }

  function open(options = {}) {
    if (!overlay) build();
    lastFocus = document.activeElement;
    overlay.classList.remove('hidden');
    document.body.classList.add('lb-open');
    triggerBtn.setAttribute('aria-expanded', 'true');
    tellShell(true);

    if (options.prefillFromMap) {
      fillFromMapSpot({ silentIfMissing: true });
      setFormStatus(null);
      syncSubmissionsAllowed();
      modal.focus();
      setTimeout(() => ui.nameInput?.focus(), 0);
    } else {
      setFormStatus(null);
      syncSubmissionsAllowed();
      modal.focus();
    }

    fetchLeaderboard();
  }

  function syncSubmissionsAllowed() {
    if (!ui.form || !ui.pausedNote) return;
    const allowed = window.__earthSiteConfig?.features?.leaderboardSubmissions !== false;
    ui.form.classList.toggle('hidden', !allowed);
    ui.pausedNote.classList.toggle('hidden', allowed);
  }

  window.addEventListener('site-config-loaded', syncSubmissionsAllowed);

  function close() {
    if (!overlay || overlay.classList.contains('hidden')) return;
    hideSuggestions();
    overlay.classList.add('hidden');
    document.body.classList.remove('lb-open');
    triggerBtn.setAttribute('aria-expanded', 'false');
    tellShell(false);
    (lastFocus && document.contains(lastFocus) ? lastFocus : triggerBtn).focus();
  }

  function setActiveTab(cat) {
    activeTab = cat === 'individual' ? 'individual' : 'ngo';
    ui.tabNgo.classList.toggle('active', activeTab === 'ngo');
    ui.tabNgo.setAttribute('aria-selected', String(activeTab === 'ngo'));
    ui.tabInd.classList.toggle('active', activeTab === 'individual');
    ui.tabInd.setAttribute('aria-selected', String(activeTab === 'individual'));

    // Keep the form category aligned until the user starts typing a name
    if (!ui.nameInput.value.trim()) {
      setFormCategory(activeTab);
    }
    render();
  }

  function setFormCategory(cat) {
    formCategory = cat === 'individual' ? 'individual' : 'ngo';
    ui.segBtns.forEach(btn => {
      const on = btn.dataset.formCat === formCategory;
      btn.classList.toggle('active', on);
      btn.setAttribute('aria-pressed', String(on));
    });
    if (formCategory === 'ngo') {
      ui.nameLabel.textContent = 'NGO / Organization name';
      ui.nameInput.placeholder = 'e.g. Green Canopy Trust';
      ui.nameInput.setAttribute('autocomplete', 'organization');
    } else {
      ui.nameLabel.textContent = 'Full name';
      ui.nameInput.placeholder = 'e.g. Ananya Sharma';
      ui.nameInput.setAttribute('autocomplete', 'name');
    }
  }

  function setFormStatus(type, message) {
    if (!ui.formStatus) return;
    if (!type || !message) {
      ui.formStatus.className = 'lb-status hidden';
      ui.formStatus.textContent = '';
      return;
    }
    ui.formStatus.className = `lb-status ${type}`;
    ui.formStatus.textContent = message;
  }

  function renderCoordsNote() {
    if (!ui.coordsNote) return;
    if (!formCoords) {
      ui.coordsNote.classList.add('hidden');
      ui.coordsNote.textContent = '';
      return;
    }
    ui.coordsNote.classList.remove('hidden');
    ui.coordsNote.textContent = `Pinned coordinates: ${formCoords.lat.toFixed(4)}, ${formCoords.lon.toFixed(4)}`;
  }

  function fillFromMapSpot(opts = {}) {
    hideSuggestions();
    const place = currentMapPlace();
    if (!place) {
      if (!opts.silentIfMissing) {
        setFormStatus('info', 'No map location selected yet. Search a place or click the map first, or type a location below.');
      }
      return;
    }
    ui.locationInput.value = place.location;
    formCoords = { lat: place.lat, lon: place.lon };
    renderCoordsNote();
    if (!opts.silentIfMissing) {
      setFormStatus('info', `Location set from map (${place.location}).`);
    }
  }

  function hideSuggestions() {
    clearTimeout(suggestTimer);
    suggestSeq++;
    if (ui.suggestions) {
      ui.suggestions.classList.add('hidden');
      ui.suggestions.innerHTML = '';
    }
  }

  async function fetchSuggestions(query) {
    const seq = ++suggestSeq;
    try {
      const url = `${NOMINATIM_SEARCH}?q=${encodeURIComponent(query)}&format=json&limit=5`;
      const res = await fetch(url, {
        headers: { 'Accept-Language': 'en' },
        signal: AbortSignal.timeout(8000),
      });
      if (!res.ok) return;
      const items = await res.json();
      if (seq !== suggestSeq || ui.locationInput.value.trim() !== query) return;
      if (!Array.isArray(items) || !items.length) {
        hideSuggestions();
        return;
      }
      ui.suggestions.innerHTML = '';
      items.forEach(item => {
        const label = String(item.display_name || '').split(',').slice(0, 3).map(s => s.trim()).filter(Boolean).join(', ');
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'lb-suggestion';
        btn.setAttribute('role', 'option');
        btn.textContent = label || item.display_name;
        btn.addEventListener('click', () => {
          ui.locationInput.value = (label || item.display_name).slice(0, 120);
          const lat = parseFloat(item.lat);
          const lon = parseFloat(item.lon);
          formCoords = (Number.isFinite(lat) && Number.isFinite(lon))
            ? { lat: Number(lat.toFixed(5)), lon: Number(lon.toFixed(5)) }
            : null;
          renderCoordsNote();
          hideSuggestions();
        });
        ui.suggestions.appendChild(btn);
      });
      ui.suggestions.classList.remove('hidden');
    } catch {
      hideSuggestions();
    }
  }

  async function fetchLeaderboard() {
    loadState = leaderboardData ? loadState : 'loading';
    if (loadState === 'loading') render();
    try {
      const res = await fetch(`${API_BASE}/api/v1/leaderboard`, {
        headers: { Accept: 'application/json' },
        signal: AbortSignal.timeout(10000),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
      leaderboardData = data;
      loadState = 'ready';
      loadError = '';
      render();
    } catch (err) {
      if (!leaderboardData) {
        loadState = 'error';
        loadError = err.message || 'Could not load leaderboard.';
      }
      render();
    }
  }

  function render() {
    if (!overlay) return;

    const ngoCount = leaderboardData?.totals?.ngo?.participants ?? 0;
    const indCount = leaderboardData?.totals?.individual?.participants ?? 0;
    ui.countNgo.textContent = fmtNum(ngoCount);
    ui.countInd.textContent = fmtNum(indCount);

    const catTotals = activeTab === 'ngo' ? leaderboardData?.totals?.ngo : leaderboardData?.totals?.individual;
    ui.sumTrees.textContent = catTotals ? fmtNum(catTotals.trees) : '—';
    ui.sumWhoLabel.textContent = activeTab === 'ngo' ? 'NGOs' : 'Individuals';
    ui.sumWho.textContent = catTotals ? fmtNum(catTotals.participants) : '—';
    ui.sumLocs.textContent = catTotals ? fmtNum(catTotals.locations) : '—';
    ui.colWho.textContent = activeTab === 'ngo' ? 'NGO' : 'Individual';

    renderList();
  }

  function renderList() {
    if (!ui.rows) return;

    if (loadState === 'loading' && !leaderboardData) {
      ui.rows.innerHTML = '<div class="lb-state"><div class="spinner"></div><span>Loading rankings…</span></div>';
      return;
    }

    if (loadState === 'error' && !leaderboardData) {
      ui.rows.innerHTML = `
        <div class="lb-state lb-state-err">
          <p>${escapeHtml(loadError)}</p>
          <button type="button" class="btn-secondary lb-retry-btn">Try again</button>
        </div>`;
      return;
    }

    const list = activeTab === 'ngo' ? (leaderboardData?.ngos || []) : (leaderboardData?.individuals || []);
    const topTrees = list.length ? Math.max(1, list[0].trees) : 1;

    const filtered = searchQuery
      ? list.filter(entry =>
          entry.name.toLowerCase().includes(searchQuery) ||
          entry.location.toLowerCase().includes(searchQuery) ||
          (Array.isArray(entry.locations) && entry.locations.some(l => l.toLowerCase().includes(searchQuery)))
        )
      : list;

    if (!filtered.length) {
      ui.rows.innerHTML = searchQuery
        ? `
          <div class="lb-state">
            <p>No ${activeTab === 'ngo' ? 'NGOs' : 'individuals'} match "${escapeHtml(searchQuery)}".</p>
            <button type="button" class="btn-secondary lb-clear-btn">Clear filter</button>
          </div>`
        : `<div class="lb-state"><p>No entries recorded yet. Use the form to add the first planting drive.</p></div>`;
      return;
    }

    ui.rows.innerHTML = filtered.map(entry => {
      const rankClass = entry.rank <= 3 ? ` r${entry.rank}` : '';
      const rankLabel = entry.rank <= 3 ? `#${entry.rank}` : `${entry.rank}`;
      const isHighlight = highlightKey && entry.key === highlightKey;
      const pct = Math.max(4, Math.min(100, Math.round((entry.trees / topTrees) * 100)));
      const drivesText = `${entry.drives} ${entry.drives === 1 ? 'drive' : 'drives'}`;
      const extraLocs = Array.isArray(entry.locations) && entry.locations.length > 1
        ? ` · +${entry.locations.length - 1} ${entry.locations.length - 1 === 1 ? 'location' : 'locations'}`
        : '';

      const hasCoords = Number.isFinite(entry.lat) && Number.isFinite(entry.lon);
      const locHtml = hasCoords
        ? `<button type="button" class="lb-loc-btn" data-lat="${entry.lat}" data-lon="${entry.lon}" data-location="${escapeHtml(entry.location)}" title="View ${escapeHtml(entry.location)} on map">${PIN_SVG}<span>${escapeHtml(entry.location)}</span></button>`
        : `<span class="lb-loc-static">${PIN_SVG}<span>${escapeHtml(entry.location)}</span></span>`;

      return `
        <div class="lb-row${isHighlight ? ' lb-row-highlight' : ''}" role="listitem" data-key="${escapeHtml(entry.key)}">
          <div class="lb-cell-rank">
            <span class="lb-rank${rankClass}">${rankLabel}</span>
          </div>
          <div class="lb-cell-name">
            <div class="lb-name">${escapeHtml(entry.name)}</div>
            <div class="lb-meta">${escapeHtml(drivesText + extraLocs)}</div>
          </div>
          <div class="lb-cell-loc">${locHtml}</div>
          <div class="lb-cell-trees">
            <span class="lb-trees-val">${fmtNum(entry.trees)}</span>
            <div class="lb-bar-track" aria-hidden="true">
              <div class="lb-bar-fill" style="width: ${pct}%"></div>
            </div>
          </div>
        </div>
      `;
    }).join('');

    if (highlightKey) {
      const highlighted = [...ui.rows.querySelectorAll('.lb-row')].find(el => el.dataset.key === highlightKey);
      if (highlighted) {
        highlighted.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
      }
    }
  }

  function jumpToMap(lat, lon, locationName) {
    close();
    if (typeof applyLocation === 'function') {
      applyLocation(lat, lon, locationName);
    }
    if (typeof setStatus === 'function') {
      setStatus('ready', `Loaded ${locationName} from leaderboard`);
    }
  }

  async function onSubmit(e) {
    e.preventDefault();
    if (submitting) return;
    hideSuggestions();

    const name = ui.nameInput.value.replace(/\s+/g, ' ').trim();
    const rawTrees = ui.treesInput.value.trim();
    const location = ui.locationInput.value.replace(/\s+/g, ' ').trim();

    if (name.length < 2 || name.length > 80) {
      setFormStatus('error', `Enter ${formCategory === 'ngo' ? 'an NGO' : 'a'} name (2 to 80 characters).`);
      ui.nameInput.focus();
      return;
    }

    if (!/^\d+$/.test(rawTrees)) {
      setFormStatus('error', 'Enter a whole number of trees planted (at least 1).');
      ui.treesInput.focus();
      return;
    }
    const trees = Number(rawTrees);
    if (!Number.isSafeInteger(trees) || trees < 1 || trees > MAX_TREES) {
      setFormStatus('error', `Trees planted must be between 1 and ${fmtNum(MAX_TREES)}.`);
      ui.treesInput.focus();
      return;
    }

    if (location.length < 2 || location.length > 120) {
      setFormStatus('error', 'Enter a planting location (2 to 120 characters).');
      ui.locationInput.focus();
      return;
    }

    submitting = true;
    ui.submitBtn.disabled = true;
    ui.submitBtn.textContent = 'Saving…';
    setFormStatus('info', 'Recording planting drive…');

    try {
      const payload = {
        category: formCategory,
        name,
        trees,
        location,
        ...(formCoords ? { lat: formCoords.lat, lon: formCoords.lon } : {}),
      };

      const res = await fetch(`${API_BASE}/api/v1/leaderboard`, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify(payload),
        signal: AbortSignal.timeout(12000),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);

      leaderboardData = data.leaderboard;
      loadState = 'ready';
      highlightKey = data.participant?.key || null;
      clearTimeout(highlightTimer);
      highlightTimer = setTimeout(() => { highlightKey = null; }, 6000);

      // Clear search if it would hide the newly added entry
      if (searchQuery) {
        searchQuery = '';
        ui.search.value = '';
      }

      // Switch leaderboard tab to match the submitted category and re-render
      setActiveTab(formCategory);

      const catLabel = formCategory === 'ngo' ? 'NGOs' : 'Individuals';
      const rankStr = data.participant?.rank ? ` — now #${data.participant.rank} in ${catLabel}` : '';
      setFormStatus('success', `Added ${fmtNum(trees)} trees for ${data.participant?.name || name}${rankStr}.`);

      ui.nameInput.value = '';
      ui.treesInput.value = '';
      ui.locationInput.value = '';
      formCoords = null;
      renderCoordsNote();
    } catch (err) {
      setFormStatus('error', err.message || 'Could not save entry. Please try again.');
    } finally {
      submitting = false;
      ui.submitBtn.disabled = false;
      ui.submitBtn.textContent = 'Add to Leaderboard';
    }
  }

  triggerBtn.addEventListener('click', () => open());
  if (plantingLogBtn) {
    plantingLogBtn.addEventListener('click', () => open({ prefillFromMap: true }));
  }
})();

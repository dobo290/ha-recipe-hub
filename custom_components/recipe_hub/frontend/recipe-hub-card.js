/**
 * recipe-hub-card.js — Searchable Recipe Hub Card for Home Assistant (Glass Aurora)
 * Works seamlessly with the Recipe Hub custom integration (via hass.callApi, no proxy needed)
 * OR with the standalone Recipe Hub add-on (via api_url option).
 *
 * Features:
 *  - Open providers: TheMealDB, optional self-hosted Mealie / Tandoor
 *  - Paste any public http(s) recipe URL into the search bar for JSON-LD import
 *  - Random recipe button (respects active filter)
 *  - Live portion scaler (decimals, fractions, Unicode ½¼¾, ranges like 10–12)
 *  - Checkable cooking ingredients + persistent favorites
 * Zero external dependencies. Isolated Shadow DOM.
 */

(() => {
  const CARD_TAG = 'recipe-hub-card';
  const VERSION = '1.1.2';

  const DIFF_LABELS = { 1: 'Einfach', 2: 'Normal', 3: 'Pfiffig' };
  const UNICODE_FRACS = { '½': 0.5, '¼': 0.25, '¾': 0.75, '⅓': 1 / 3, '⅔': 2 / 3, '⅛': 0.125 };

  function esc(v) {
    return String(v ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function safeUrl(v) {
    if (!v) return '';
    try {
      const u = new URL(String(v).trim());
      return (u.protocol === 'http:' || u.protocol === 'https:') ? u.href : '';
    } catch (_err) {
      return '';
    }
  }

  function parseQty(tok) {
    const s = String(tok || '').trim().replace(',', '.');
    if (!s) return null;
    if (UNICODE_FRACS[s] !== undefined) return UNICODE_FRACS[s];
    let m = s.match(/^(\d+)\s+([½¼¾⅓⅔⅛])$/);
    if (m) return Number(m[1]) + UNICODE_FRACS[m[2]];
    m = s.match(/^(\d+)\s+(\d+)\/(\d+)$/);
    if (m && Number(m[3])) return Number(m[1]) + Number(m[2]) / Number(m[3]);
    m = s.match(/^(\d+)\/(\d+)$/);
    if (m && Number(m[2])) return Number(m[1]) / Number(m[2]);
    const n = parseFloat(s);
    return Number.isFinite(n) ? n : null;
  }

  function formatScaled(num) {
    if (!Number.isFinite(num)) return '';
    if (Math.abs(num - Math.round(num)) < 0.04) return String(Math.round(num));
    if (num < 1) return num.toFixed(2).replace(/0$/, '').replace('.', ',');
    if (num < 10) return num.toFixed(1).replace(/\.0$/, '').replace('.', ',');
    return String(Math.round(num));
  }

  function scaleAmount(amtStr, factor) {
    if (!amtStr) return '';
    const s = String(amtStr).trim();
    if (factor === 1) return s;
    const range = s.match(/^(.+?)\s*[-–—]\s*(.+)$/);
    if (range) {
      const a = parseQty(range[1]);
      const b = parseQty(range[2]);
      if (a !== null && b !== null) return `${formatScaled(a * factor)}–${formatScaled(b * factor)}`;
    }
    const val = parseQty(s);
    return val === null ? s : formatScaled(val * factor);
  }

  function splitFallbackIng(name) {
    const m = String(name || '').match(/^(\d+\s+[½¼¾⅓⅔⅛]|\d+\s+\d+\/\d+|\d+\/\d+|[½¼¾⅓⅔⅛]|\d+(?:[.,]\d+)?(?:\s*[-–—]\s*\d+(?:[.,]\d+)?)?)\s*(.*)$/);
    if (!m || !m[2]) return { amount: '', name };
    return { amount: m[1].trim(), name: m[2].trim() };
  }

  function fmtTime(mins) {
    if (!mins || !Number.isFinite(Number(mins))) return '';
    const m = Math.round(Number(mins));
    if (m < 60) return `${m} Min`;
    const h = Math.floor(m / 60);
    const r = m % 60;
    return r ? `${h} Std ${r} Min` : `${h} Std`;
  }

  function getStyles() {
    return `
      :host { display: block; width: 100%; height: 100%; font-family: var(--ha-font-family-body, Roboto, system-ui, -apple-system, sans-serif); color: #f2f5fc; }
      * { box-sizing: border-box; }
      .shell {
        height: 100vh; max-height: 100vh; width: 100%; padding: 14px 18px 16px;
        display: grid; grid-template-rows: auto auto 1fr; gap: 11px;
        background:
          radial-gradient(60% 55% at 15% 12%, rgba(249,115,22,0.14), transparent 68%),
          radial-gradient(50% 60% at 88% 82%, rgba(45,212,191,0.1), transparent 72%),
          linear-gradient(160deg, #0b1020 0%, #070a14 100%);
        overflow: hidden;
      }
      .topbar { display: flex; align-items: center; gap: 10px; flex-wrap: nowrap; }
      .search-wrap { position: relative; flex: 1; min-width: 160px; display: flex; align-items: center; }
      .search-in {
        width: 100%; border: 1px solid rgba(255,255,255,0.18); background: rgba(16,21,36,0.85);
        color: #f8fafc; border-radius: 13px; padding: 10px 38px 10px 14px; font-size: 15px; outline: none;
      }
      .search-in:focus { border-color: #f97316; box-shadow: 0 0 0 2px rgba(249,115,22,0.22); }
      .search-in::placeholder { color: #7c89a6; }
      .clear-btn {
        position: absolute; right: 9px; width: 24px; height: 24px; border: none; border-radius: 50%;
        background: rgba(255,255,255,0.14); color: #f8fafc; font-size: 15px; cursor: pointer;
        display: none; align-items: center; justify-content: center; padding: 0;
      }
      .clear-btn.show { display: inline-flex; }
      .clear-btn:hover { background: rgba(255,255,255,0.26); }
      .go-btn, .rnd-btn {
        appearance: none; border-radius: 12px; padding: 10px 16px; font-size: 14px; font-weight: 700;
        cursor: pointer; white-space: nowrap; flex-shrink: 0;
      }
      .go-btn { border: 1px solid rgba(249,115,22,0.55); background: rgba(249,115,22,0.24); color: #ffedd5; }
      .go-btn:hover { background: rgba(249,115,22,0.34); }
      .rnd-btn { border: 1px solid rgba(45,212,191,0.45); background: rgba(45,212,191,0.16); color: #ccfbf1; }
      .rnd-btn:hover { background: rgba(45,212,191,0.28); }
      .chips { display: flex; align-items: center; gap: 7px; overflow-x: auto; padding-bottom: 2px; }
      .chip {
        appearance: none; border: 1px solid rgba(255,255,255,0.11); background: rgba(255,255,255,0.05);
        color: #b2bbd4; border-radius: 999px; padding: 6px 13px; font-size: 12.5px; font-weight: 600;
        cursor: pointer; white-space: nowrap; flex-shrink: 0;
      }
      .chip.active { border-color: rgba(249,115,22,0.55); background: rgba(249,115,22,0.2); color: #fed7aa; }
      .chip.fav.active { border-color: rgba(250,204,21,0.5); background: rgba(250,204,21,0.18); color: #fef08a; }
      .status-txt { margin-left: auto; font-size: 12px; color: #94a3b8; white-space: nowrap; }
      .main { display: grid; grid-template-columns: minmax(290px, 360px) 1fr; gap: 14px; min-height: 0; overflow: hidden; }
      .panel {
        border-radius: 20px; border: 1px solid rgba(255,255,255,0.1); background: rgba(16,21,36,0.78);
        box-shadow: 0 12px 34px rgba(0,0,0,0.38); min-height: 0; overflow: hidden; display: flex; flex-direction: column;
      }
      .results { overflow-y: auto; padding: 10px; display: flex; flex-direction: column; gap: 8px; }
      .results::-webkit-scrollbar, .detail-scroll::-webkit-scrollbar { width: 6px; }
      .results::-webkit-scrollbar-thumb, .detail-scroll::-webkit-scrollbar-thumb { background: rgba(255,255,255,0.18); border-radius: 999px; }
      .r-card {
        display: grid; grid-template-columns: 76px 1fr; gap: 10px; padding: 8px; border-radius: 14px;
        border: 1px solid rgba(255,255,255,0.06); background: rgba(255,255,255,0.03);
        cursor: pointer; align-items: center;
      }
      .r-card:hover { background: rgba(255,255,255,0.075); }
      .r-card.sel { background: rgba(249,115,22,0.16); border-color: rgba(249,115,22,0.48); }
      .r-thumb {
        width: 76px; height: 60px; border-radius: 10px; object-fit: cover;
        background: linear-gradient(135deg, #1e293b, #0f172a); display: flex; align-items: center; justify-content: center; font-size: 24px;
      }
      .r-info { min-width: 0; display: flex; flex-direction: column; gap: 3px; }
      .r-title { font-size: 13.5px; font-weight: 700; color: #f8fafc; line-height: 1.25; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
      .r-meta { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; font-size: 11px; color: #9aa5c1; }
      .src-badge { padding: 1px 6px; border-radius: 6px; font-size: 10px; font-weight: 700; background: rgba(255,255,255,0.08); color: #cbd5e1; }
      .src-badge.themealdb { background: rgba(245,158,11,0.18); color: #fde68a; }
      .src-badge.mealie { background: rgba(34,197,94,0.18); color: #86efac; }
      .src-badge.tandoor { background: rgba(56,189,248,0.18); color: #bae6fd; }
      .src-badge.url { background: rgba(167,139,250,0.2); color: #ddd6fe; }
      .detail-scroll { overflow-y: auto; height: 100%; }
      .hero-img-wrap { position: relative; width: 100%; height: 215px; background: linear-gradient(135deg, #1e293b 0%, #0f172a 100%); overflow: hidden; }
      .hero-img { width: 100%; height: 100%; object-fit: cover; display: block; }
      .hero-scrim {
        position: absolute; inset: 0; background: linear-gradient(180deg, rgba(7,10,20,0.18) 0%, rgba(10,14,24,0.92) 96%);
        display: flex; flex-direction: column; justify-content: flex-end; padding: 16px 20px; gap: 6px;
      }
      .d-title { font-size: 26px; font-weight: 800; line-height: 1.15; color: #fff; text-shadow: 0 2px 12px rgba(0,0,0,0.6); }
      .d-sub { font-size: 13.5px; color: #cbd5e1; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
      .d-bar { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; padding: 12px 20px; border-bottom: 1px solid rgba(255,255,255,0.08); }
      .stat-pill { padding: 4px 10px; border-radius: 999px; font-size: 12px; font-weight: 600; background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.09); color: #e2e8f0; }
      .d-actions { margin-left: auto; display: flex; align-items: center; gap: 7px; }
      .act-btn {
        appearance: none; text-decoration: none; border: 1px solid rgba(255,255,255,0.15); background: rgba(255,255,255,0.07);
        color: #f1f5f9; border-radius: 10px; padding: 6px 11px; font-size: 12px; font-weight: 600; cursor: pointer;
      }
      .act-btn.fav-on { border-color: rgba(250,204,21,0.55); background: rgba(250,204,21,0.2); color: #fef08a; }
      .d-body { display: grid; grid-template-columns: minmax(220px, 0.85fr) minmax(280px, 1.35fr); gap: 20px; padding: 16px 20px 24px; }
      .sec-head { display: flex; align-items: center; justify-content: space-between; font-size: 13px; font-weight: 700; letter-spacing: 0.04em; text-transform: uppercase; color: #fdba74; margin-bottom: 10px; }
      .serv-ctrl { display: inline-flex; align-items: center; gap: 6px; text-transform: none; letter-spacing: 0; color: #e2e8f0; }
      .serv-btn { width: 24px; height: 24px; border-radius: 7px; border: 1px solid rgba(255,255,255,0.16); background: rgba(255,255,255,0.07); color: #fff; font-size: 15px; cursor: pointer; line-height: 1; }
      .ing-group-h { font-size: 12px; font-weight: 700; color: #94a3b8; margin: 10px 0 6px; }
      .ing-item { display: flex; align-items: flex-start; gap: 8px; padding: 6px 8px; border-radius: 9px; font-size: 13.5px; line-height: 1.3; cursor: pointer; border-bottom: 1px solid rgba(255,255,255,0.04); }
      .ing-item:hover { background: rgba(255,255,255,0.05); }
      .ing-item.done { opacity: 0.42; text-decoration: line-through; }
      .ing-amt { min-width: 68px; font-weight: 700; color: #fdba74; font-variant-numeric: tabular-nums; flex-shrink: 0; }
      .step { display: grid; grid-template-columns: 28px 1fr; gap: 10px; margin-bottom: 12px; align-items: start; }
      .step-num { width: 26px; height: 26px; border-radius: 50%; background: rgba(249,115,22,0.2); border: 1px solid rgba(249,115,22,0.45); color: #fed7aa; font-size: 12px; font-weight: 700; display: grid; place-items: center; }
      .step-txt { font-size: 14.5px; line-height: 1.5; color: #e9edf8; }
      .step-h { font-size: 13px; font-weight: 700; color: #7dd3fc; margin: 10px 0 6px; }
      .empty { height: 100%; display: flex; flex-direction: column; align-items: center; justify-content: center; text-align: center; gap: 10px; padding: 28px; color: #9aa5c1; }
      .quick-tags { display: flex; flex-wrap: wrap; justify-content: center; gap: 8px; margin-top: 6px; }
      .qtag { appearance: none; border: 1px solid rgba(255,255,255,0.14); background: rgba(255,255,255,0.06); color: #e2e8f0; border-radius: 999px; padding: 7px 14px; font-size: 13px; font-weight: 600; cursor: pointer; }
      .qtag:hover { background: rgba(249,115,22,0.2); border-color: rgba(249,115,22,0.45); }
      @media (max-width: 900px) {
        .shell { height: auto; max-height: none; overflow-y: auto; }
        .main { grid-template-columns: 1fr; overflow: visible; }
        .results { max-height: 280px; }
        .d-body { grid-template-columns: 1fr; }
      }
    `;
  }

  class RecipeHubCard extends HTMLElement {
    constructor() {
      super();
      this.attachShadow({ mode: 'open' });
      this._config = {};
      this._hass = null;
      this._query = '';
      this._source = 'all';
      this._sources = [{ id: 'themealdb', label: 'TheMealDB' }];
      this._results = [];
      this._favorites = [];
      this._selected = null;
      this._detail = null;
      this._servings = 4;
      this._checked = new Set();
      this._loadingList = false;
      this._loadingDetail = false;
      this._error = '';
      this._booted = false;
    }

    setConfig(config) {
      this._config = config || {};
      this._render();
    }

    set hass(hass) {
      this._hass = hass;
      if (!this._booted && hass) {
        this._booted = true;
        this._loadSources();
        this._loadFavorites();
        const dq = (this._config.default_query || '').trim();
        if (dq) this._runSearch(dq, false);
      }
    }

    getCardSize() { return 12; }

    async _api(method, path, body = undefined) {
      if (this._config.api_url) {
        const base = String(this._config.api_url).replace(/\/$/, '');
        const r = await fetch(`${base}/${path}`, {
          method,
          headers: body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
          body: body !== undefined ? JSON.stringify(body) : undefined,
        });
        const data = await r.json();
        if (!r.ok || data.error) throw new Error(data.error || `HTTP ${r.status}`);
        return data;
      }
      if (!this._hass) throw new Error('Home Assistant not ready');
      return await this._hass.callApi(method, `recipe_hub/${path}`, body);
    }

    _isFav(source, id) {
      return this._favorites.some((f) => f.source === source && String(f.id) === String(id));
    }

    async _loadSources() {
      try {
        const j = await this._api('GET', 'sources');
        if (Array.isArray(j.sources) && j.sources.length) {
          this._sources = j.sources;
          this._renderChips();
        }
      } catch (_) {}
    }

    async _loadFavorites() {
      try {
        const j = await this._api('GET', 'favorites');
        this._favorites = Array.isArray(j.favorites) ? j.favorites : [];
        this._updateFavBtn();
      } catch (_) {}
    }

    async _runSearch(q, focusFirst = true) {
      const term = (q || '').trim();
      if (/^https?:\/\//i.test(term)) {
        await this._importUrl(term);
        return;
      }
      this._query = term;
      this._loadingList = true;
      this._error = '';
      this._renderList();
      this._syncHeader();
      try {
        const data = await this._api(
          'GET',
          `search?q=${encodeURIComponent(this._query)}&source=${encodeURIComponent(this._source)}&limit=28`,
        );
        this._results = Array.isArray(data.results) ? data.results : [];
        if (focusFirst && this._results.length > 0) this._openRecipe(this._results[0]);
      } catch (err) {
        this._error = `Suche fehlgeschlagen: ${err.message}`;
        this._results = [];
      } finally {
        this._loadingList = false;
        this._renderList();
        this._syncHeader();
      }
    }

    async _importUrl(url) {
      this._query = url;
      this._loadingDetail = true;
      this._checked = new Set();
      this._renderDetail();
      this._syncHeader();
      try {
        const rec = await this._api('POST', 'import', { url });
        this._detail = rec;
        this._servings = rec.servings || 4;
        this._selected = rec;
        this._results = [rec, ...this._results.filter((x) => x.id !== rec.id)].slice(0, 28);
      } catch (err) {
        this._detail = { error: err.message, title: 'URL-Import', url, sourceLabel: 'JSON-LD' };
      } finally {
        this._loadingDetail = false;
        this._renderList();
        this._renderDetail();
        this._syncHeader();
      }
    }

    async _runRandom() {
      this._loadingDetail = true;
      this._error = '';
      this._renderDetail();
      try {
        const data = await this._api('GET', `random?source=${encodeURIComponent(this._source)}`);
        const item = data.result;
        if (!item) throw new Error('Kein Zufallsrezept erhalten');
        this._results = [item, ...this._results.filter((x) => !(x.source === item.source && String(x.id) === String(item.id)))].slice(0, 28);
        this._syncHeader();
        await this._openRecipe(item);
      } catch (err) {
        this._loadingDetail = false;
        this._detail = { error: err.message, title: 'Zufallsrezept', sourceLabel: 'Recipe Hub' };
        this._renderDetail();
      }
    }

    async _openRecipe(item) {
      this._selected = item;
      this._loadingDetail = true;
      this._checked = new Set();
      this._renderList();
      this._renderDetail();
      try {
        const data = await this._api(
          'GET',
          `recipe?source=${encodeURIComponent(item.source)}&id=${encodeURIComponent(item.id)}`,
        );
        this._detail = data;
        this._servings = data.servings || 4;
      } catch (err) {
        this._detail = { error: err.message, title: item.title, url: item.url, sourceLabel: item.sourceLabel };
      } finally {
        this._loadingDetail = false;
        this._renderDetail();
      }
    }

    async _toggleFav() {
      const d = this._detail || this._selected;
      if (!d || !d.source || !d.id) return;
      try {
        const j = await this._api('POST', 'favorites', d);
        this._favorites = Array.isArray(j.favorites) ? j.favorites : [];
        this._updateFavBtn();
        if (this._source === 'favorites') this._runSearch(this._query, false);
      } catch (_) {}
    }

    _updateFavBtn() {
      const btn = this.shadowRoot.querySelector('[data-fav="1"]');
      if (!btn || !this._detail) return;
      const saved = this._isFav(this._detail.source, this._detail.id);
      btn.classList.toggle('fav-on', saved);
      btn.textContent = saved ? '★ Gespeichert' : '☆ Merken';
    }

    _syncHeader() {
      const inp = this.shadowRoot.querySelector('[data-q="1"]');
      const clr = this.shadowRoot.querySelector('[data-clr="1"]');
      const st = this.shadowRoot.querySelector('[data-st="1"]');
      if (inp && this.shadowRoot.activeElement !== inp) inp.value = this._query;
      if (clr) clr.classList.toggle('show', Boolean(this._query));
      if (st) {
        st.textContent = this._loadingList
          ? 'Suche läuft…'
          : `${this._results.length} Rezept${this._results.length === 1 ? '' : 'e'}`;
      }
      this.shadowRoot.querySelectorAll('[data-src]').forEach((b) => {
        b.classList.toggle('active', b.getAttribute('data-src') === this._source);
      });
    }

    _renderChips() {
      const box = this.shadowRoot.querySelector('[data-chips="1"]');
      if (!box) return;
      const allChips = [
        ['all', 'Alle'],
        ...this._sources.map((s) => [s.id, s.label]),
        ['favorites', '★ Favoriten'],
      ];
      box.innerHTML = `${allChips.map(([k, lbl]) => `
        <button type="button" class="chip ${k === 'favorites' ? 'fav' : ''} ${this._source === k ? 'active' : ''}" data-src="${k}">${esc(lbl)}</button>
      `).join('')}<span class="status-txt" data-st="1">Bereit</span>`;
      box.querySelectorAll('[data-src]').forEach((b) => {
        b.addEventListener('click', () => {
          this._source = b.getAttribute('data-src');
          this._syncHeader();
          this._runSearch(this._query, true);
        });
      });
      this._syncHeader();
    }

    _render() {
      if (this.shadowRoot.querySelector('.shell')) {
        this._syncHeader();
        return;
      }
      this.shadowRoot.innerHTML = `
        <style>${getStyles()}</style>
        <div class="shell">
          <div class="topbar">
            <div class="search-wrap">
              <input class="search-in" type="text" data-q="1" placeholder="Rezept suchen oder https://-Rezept-URL einfügen…" autocomplete="off"/>
              <button class="clear-btn" type="button" data-clr="1" aria-label="Suche löschen">×</button>
            </div>
            <button class="go-btn" type="button" data-go="1">Suchen</button>
            <button class="rnd-btn" type="button" data-rnd="1">🎲 Zufall</button>
          </div>
          <div class="chips" data-chips="1"></div>
          <div class="main">
            <div class="panel"><div class="results" data-list="1"></div></div>
            <div class="panel"><div class="detail-scroll" data-detail="1"></div></div>
          </div>
        </div>
      `;
      const inp = this.shadowRoot.querySelector('[data-q="1"]');
      const clr = this.shadowRoot.querySelector('[data-clr="1"]');
      inp.addEventListener('input', () => {
        this._query = inp.value;
        clr.classList.toggle('show', Boolean(this._query));
      });
      inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') this._runSearch(inp.value, true); });
      clr.addEventListener('click', () => { this._query = ''; inp.value = ''; clr.classList.remove('show'); inp.focus(); });
      this.shadowRoot.querySelector('[data-go="1"]').addEventListener('click', () => this._runSearch(inp.value, true));
      this.shadowRoot.querySelector('[data-rnd="1"]').addEventListener('click', () => this._runRandom());
      this._renderChips();
      this._renderList();
      this._renderDetail();
    }

    _renderList() {
      const box = this.shadowRoot.querySelector('[data-list="1"]');
      if (!box) return;
      if (this._loadingList) {
        box.innerHTML = `<div class="empty"><div>🍳 Suche Rezepte…</div></div>`;
        return;
      }
      if (this._error) {
        box.innerHTML = `<div class="empty"><div style="color:#fca5a5">${esc(this._error)}</div></div>`;
        return;
      }
      if (!this._results.length) {
        const msg = this._query ? 'Keine Rezepte gefunden.' : 'Suche starten, URL einfügen oder Idee wählen:';
        box.innerHTML = `<div class="empty"><div>${msg}</div><div class="quick-tags">${['Pasta', 'Chicken', 'Soup', 'Curry', 'Cake', 'Salad'].map((t) => `<button type="button" class="qtag" data-qt="${t}">${t}</button>`).join('')}</div></div>`;
        box.querySelectorAll('[data-qt]').forEach((b) => b.addEventListener('click', () => this._runSearch(b.getAttribute('data-qt'), true)));
        return;
      }
      box.innerHTML = this._results.map((item, idx) => {
        const isSel = this._selected && this._selected.source === item.source && String(this._selected.id) === String(item.id);
        const thumb = item.image ? `<img class="r-thumb" src="${esc(item.image)}" loading="lazy" alt=""/>` : `<div class="r-thumb">🍽️</div>`;
        const meta = [`<span class="src-badge ${esc(item.source)}">${esc(item.sourceLabel)}</span>`];
        if (item.rating) meta.push(`<span>⭐ ${esc(String(item.rating).replace('.', ','))}</span>`);
        if (item.totalTime) meta.push(`<span>⏱ ${esc(fmtTime(item.totalTime))}</span>`);
        return `<div class="r-card ${isSel ? 'sel' : ''}" data-idx="${idx}" role="button">${thumb}<div class="r-info"><div class="r-title">${esc(item.title)}</div><div class="r-meta">${meta.join('')}</div></div></div>`;
      }).join('');
      box.querySelectorAll('[data-idx]').forEach((el) => {
        el.addEventListener('click', () => {
          const item = this._results[Number(el.getAttribute('data-idx'))];
          if (item) this._openRecipe(item);
        });
      });
    }

    _renderDetail() {
      const box = this.shadowRoot.querySelector('[data-detail="1"]');
      if (!box) return;
      if (this._loadingDetail) {
        box.innerHTML = `<div class="empty"><div>⏳ Lade Rezept…</div></div>`;
        return;
      }
      const d = this._detail;
      if (!d) {
        box.innerHTML = `<div class="empty"><div style="font-size:40px">👨‍🍳</div><div style="font-size:18px;font-weight:700;color:#f8fafc">Worauf hast du Lust?</div><div>Suche nach einem Gericht, würfle per 🎲 Zufall oder füge eine Rezept-URL (JSON-LD) ein.</div></div>`;
        return;
      }
      if (d.error) {
        const errUrl = safeUrl(d.url);
        box.innerHTML = `<div class="empty"><div style="font-size:16px;font-weight:700">${esc(d.title)}</div><div style="color:#fca5a5">${esc(d.error)}</div>${errUrl ? `<a class="act-btn" href="${esc(errUrl)}" target="_blank" rel="noopener noreferrer">Quelle öffnen ↗</a>` : ''}</div>`;
        return;
      }
      const baseServ = d.servings || 4;
      const factor = this._servings / baseServ;
      const saved = this._isFav(d.source, d.id);
      const stats = [`<span class="src-badge ${esc(d.source)}" style="font-size:11.5px;padding:4px 9px">${esc(d.sourceLabel)}</span>`];
      if (d.rating) stats.push(`<span class="stat-pill">⭐ ${esc(String(d.rating).replace('.', ','))}</span>`);
      if (d.totalTime) stats.push(`<span class="stat-pill">⏱ ${esc(fmtTime(d.totalTime))}</span>`);
      if (d.difficulty && DIFF_LABELS[d.difficulty]) stats.push(`<span class="stat-pill">${esc(DIFF_LABELS[d.difficulty])}</span>`);

      let ingIdx = 0;
      const ingHtml = (d.ingredientGroups || []).map((g) => `
        ${g.header ? `<div class="ing-group-h">${esc(g.header)}</div>` : ''}
        ${(g.items || []).map((it) => {
          const id = `i_${ingIdx++}`;
          const done = this._checked.has(id);
          let rawAmt = it.amount || '';
          let rawName = it.name || '';
          if (!rawAmt) {
            const fb = splitFallbackIng(rawName);
            rawAmt = fb.amount;
            rawName = fb.name;
          }
          const amt = [scaleAmount(rawAmt, factor), it.unit || ''].filter(Boolean).join(' ');
          return `<div class="ing-item ${done ? 'done' : ''}" data-ing="${id}">${amt ? `<span class="ing-amt">${esc(amt)}</span>` : ''}<span>${esc(rawName)}</span></div>`;
        }).join('')}
      `).join('');

      let stepNum = 0;
      const stepsHtml = (d.instructions || []).map((st) => {
        if (st.startsWith('## ')) return `<div class="step-h">${esc(st.slice(3))}</div>`;
        stepNum++;
        return `<div class="step"><div class="step-num">${stepNum}</div><div class="step-txt">${esc(st)}</div></div>`;
      }).join('');

      box.innerHTML = `
        <div class="hero-img-wrap">
          ${d.image ? `<img class="hero-img" src="${esc(d.image)}" alt=""/>` : ''}
          <div class="hero-scrim"><div class="d-title">${esc(d.title)}</div>${d.subtitle ? `<div class="d-sub">${esc(d.subtitle)}</div>` : ''}</div>
        </div>
        <div class="d-bar">
          ${stats.join('')}
          <div class="d-actions">
            <button type="button" class="act-btn ${saved ? 'fav-on' : ''}" data-fav="1">${saved ? '★ Gespeichert' : '☆ Merken'}</button>
            ${safeUrl(d.url) ? `<a class="act-btn" href="${esc(safeUrl(d.url))}" target="_blank" rel="noopener noreferrer">Quelle ↗</a>` : ''}
          </div>
        </div>
        <div class="d-body">
          <div>
            <div class="sec-head"><span>Zutaten</span><span class="serv-ctrl"><button type="button" class="serv-btn" data-sv="-1">−</button><strong>${this._servings}</strong> Port.<button type="button" class="serv-btn" data-sv="1">+</button></span></div>
            ${ingHtml || '<div style="color:#94a3b8;font-size:13px">Keine Zutatenliste verfügbar.</div>'}
          </div>
          <div>
            <div class="sec-head"><span>Zubereitung</span></div>
            ${stepsHtml || '<div style="color:#94a3b8;font-size:13px">Keine Anleitung verfügbar.</div>'}
          </div>
        </div>
      `;

      box.querySelector('[data-fav="1"]')?.addEventListener('click', () => this._toggleFav());
      box.querySelectorAll('[data-sv]').forEach((b) => {
        b.addEventListener('click', () => {
          this._servings = Math.max(1, Math.min(24, this._servings + Number(b.getAttribute('data-sv'))));
          this._renderDetail();
        });
      });
      box.querySelectorAll('[data-ing]').forEach((el) => {
        el.addEventListener('click', () => {
          const id = el.getAttribute('data-ing');
          if (this._checked.has(id)) this._checked.delete(id);
          else this._checked.add(id);
          el.classList.toggle('done', this._checked.has(id));
        });
      });
    }
  }

  if (!customElements.get(CARD_TAG)) customElements.define(CARD_TAG, RecipeHubCard);
  window.customCards = window.customCards || [];
  if (!window.customCards.some((c) => c.type === CARD_TAG)) {
    window.customCards.push({
      type: CARD_TAG,
      name: 'Recipe Hub Card',
      description: 'Searchable recipe hub card (TheMealDB, Mealie, Tandoor, JSON-LD URL import & favorites).',
      preview: true,
    });
  }
  console.info(`%c RECIPE-HUB-CARD %c v${VERSION} `, 'background:#f97316;color:#fff;font-weight:700;border-radius:4px 0 0 4px', 'background:#1e293b;color:#e2e8f0;font-weight:600;border-radius:0 4px 4px 0');
})();

// Shared frontend helpers for Liniabus (XSS escaping, operator registry, geometry, schedules & autocomplete)
(function (global) {
    const FALLBACK_OPERATOR = {
        id: 'other',
        name: 'Bus',
        color: '#6b7280',
        hover: '#4b5563'
    };

    const roadGeometryCache = new Map();

    function escapeHTML(str) {
        if (str === null || str === undefined) return '';
        return String(str).replace(/[&<>'"]/g, tag => ({
            '&': '&amp;',
            '<': '&lt;',
            '>': '&gt;',
            "'": '&#39;',
            '"': '&quot;'
        }[tag] || tag));
    }

    function isValidCoord(lat, lon) {
        const la = typeof lat === 'number' ? lat : Number(lat);
        const lo = typeof lon === 'number' ? lon : Number(lon);
        return Number.isFinite(la) && Number.isFinite(lo) && la >= -90 && la <= 90 && lo >= -180 && lo <= 180;
    }

    function getOperatorInfo(opId) {
        const registry = global.OPERATORS || {};
        if (opId && registry[opId]) {
            return registry[opId];
        }
        if (registry.other) {
            return registry.other;
        }
        return FALLBACK_OPERATOR;
    }

    function getOperatorColor(opId) {
        const op = getOperatorInfo(opId);
        const dark = typeof document !== 'undefined' && document.documentElement.getAttribute('data-theme') === 'dark';
        return (dark && op.dark_color) ? op.dark_color : (op.color || FALLBACK_OPERATOR.color);
    }

    function _hexToRgba(hex, alpha) {
        if (!hex || typeof hex !== 'string' || !hex.startsWith('#')) return null;
        const clean = hex.slice(1);
        const full = clean.length === 3 ? clean.split('').map(c => c + c).join('') : clean;
        if (full.length !== 6) return null;
        const r = parseInt(full.slice(0, 2), 16);
        const g = parseInt(full.slice(2, 4), 16);
        const b = parseInt(full.slice(4, 6), 16);
        if (![r, g, b].every(Number.isFinite)) return null;
        return `rgba(${r}, ${g}, ${b}, ${alpha})`;
    }

    function getOperatorBadgeStyle(opId) {
        const op = getOperatorInfo(opId);
        const dark = typeof document !== 'undefined' && document.documentElement.getAttribute('data-theme') === 'dark';
        if (dark) {
            const col = op.dark_color || op.color || FALLBACK_OPERATOR.color;
            return {
                bg: op.badge_dark_bg || _hexToRgba(col, 0.16) || 'rgba(148, 163, 184, 0.16)',
                text: op.badge_dark_text || col
            };
        }
        const col = op.color || FALLBACK_OPERATOR.color;
        return {
            bg: op.badge_bg || _hexToRgba(col, 0.12) || 'rgba(107, 114, 128, 0.12)',
            text: op.badge_text || col
        };
    }

    const pendingTrackEvents = [];
    let trackFlushTimer = null;
    let trackFlushAttempts = 0;

    function flushPendingTrackEvents() {
        if (!pendingTrackEvents.length) return;
        if (global.umami && typeof global.umami.track === 'function') {
            while (pendingTrackEvents.length) {
                const item = pendingTrackEvents.shift();
                try {
                    global.umami.track(item.name, item.data);
                } catch (_e) {}
            }
            if (trackFlushTimer) {
                clearInterval(trackFlushTimer);
                trackFlushTimer = null;
            }
            return;
        }
        trackFlushAttempts += 1;
        if (trackFlushAttempts >= 12 && trackFlushTimer) {
            clearInterval(trackFlushTimer);
            trackFlushTimer = null;
            pendingTrackEvents.length = 0;
        }
    }

    function trackEvent(eventName, eventData = {}) {
        try {
            if (!eventName || typeof eventName !== 'string') return;
            if (typeof navigator !== 'undefined' && navigator.webdriver) return;
            const clean = {};
            Object.entries(eventData || {}).forEach(([k, v]) => {
                if (v !== undefined && v !== null && v !== '') {
                    clean[k] = typeof v === 'string' ? v.slice(0, 100) : v;
                }
            });
            if (global.umami && typeof global.umami.track === 'function') {
                global.umami.track(eventName, clean);
                return;
            }
            if (pendingTrackEvents.length < 15) {
                pendingTrackEvents.push({ name: eventName, data: clean });
            }
            if (!trackFlushTimer) {
                trackFlushAttempts = 0;
                trackFlushTimer = setInterval(flushPendingTrackEvents, 300);
            }
        } catch (_e) {}
    }

    function getOperatorBookingUrl(opId, context = {}) {
        const op = getOperatorInfo(opId);
        if (!op || !op.booking_url || !op.id || op.id === 'other') return null;
        const params = new URLSearchParams();
        const lang = (global.CURRENT_LANG || 'fr').toString().trim();
        if (lang) params.set('lang', lang);
        if (context && context.from) params.set('from', String(context.from).slice(0, 80));
        if (context && context.to) params.set('to', String(context.to).slice(0, 80));
        if (context && context.ctx) params.set('ctx', String(context.ctx).slice(0, 20));
        const qs = params.toString();
        return `/go/${encodeURIComponent(op.id)}${qs ? `?${qs}` : ''}`;
    }

    function buildBookingLinkHTML(opId, label, variant = 'button', context = {}) {
        const url = getOperatorBookingUrl(opId, context);
        if (!url) return '';
        const op = getOperatorInfo(opId);
        const safeUrl = escapeHTML(url);
        const safeLabel = escapeHTML(label);
        const safeOp = escapeHTML(op && op.id ? op.id : opId);
        const safeFrom = escapeHTML((context && context.from) ? String(context.from).slice(0, 80) : '');
        const safeTo = escapeHTML((context && context.to) ? String(context.to).slice(0, 80) : '');
        const safeCtx = escapeHTML((context && context.ctx) ? String(context.ctx).slice(0, 20) : 'direct');
        const trackAttrs = `data-track-outbound="1" data-track-op="${safeOp}" data-track-from="${safeFrom}" data-track-to="${safeTo}" data-track-ctx="${safeCtx}"`;
        if (variant === 'inline') {
            return `<a class="linia-ext-price-link" href="${safeUrl}" target="_blank" rel="noopener sponsored nofollow" ${trackAttrs}><span>${safeLabel}</span><span aria-hidden="true">↗</span></a>`;
        }
        return `<a class="linia-ext-price-btn" href="${safeUrl}" target="_blank" rel="noopener sponsored nofollow" ${trackAttrs}><span class="linia-ext-price-main"><span>${safeLabel}</span></span><span class="linia-ext-price-arrow" aria-hidden="true">↗</span></a>`;
    }

    function handleOutboundLinkClick(event) {
        try {
            if (event.type === 'auxclick' && event.button !== 1) return;
            const link = event.target && event.target.closest ? event.target.closest('a[data-track-outbound="1"]') : null;
            if (!link) return;
            const op = link.getAttribute('data-track-op') || '';
            const from = link.getAttribute('data-track-from') || '';
            const to = link.getAttribute('data-track-to') || '';
            const ctx = link.getAttribute('data-track-ctx') || 'direct';
            trackEvent('outbound_click', {
                operator: op,
                from,
                to,
                route: (from && to) ? `${from} -> ${to}` : '',
                ctx,
                lang: (global.CURRENT_LANG || 'fr').toString().trim()
            });
        } catch (_e) {}
    }

    if (typeof document !== 'undefined') {
        document.addEventListener('click', handleOutboundLinkClick);
        document.addEventListener('auxclick', handleOutboundLinkClick);
    }

    function showToast(toastContainer, message, type = 'info', duration = 3500) {
        if (!toastContainer) return;
        const toast = document.createElement('div');
        toast.className = `toast toast-${type}`;
        toast.textContent = message;
        toastContainer.appendChild(toast);
        requestAnimationFrame(() => toast.classList.add('show'));
        setTimeout(() => {
            toast.classList.remove('show');
            toast.addEventListener('transitionend', () => {
                if (toast.parentNode) toast.parentNode.removeChild(toast);
            }, { once: true });
            setTimeout(() => {
                if (toast.parentNode) toast.parentNode.removeChild(toast);
            }, 500);
        }, duration);
    }

    function formatDuration(minutes) {
        if (minutes === null || minutes === undefined || !Number.isFinite(Number(minutes))) return '—';
        const total = Math.max(1, Math.round(Number(minutes)));
        const h = Math.floor(total / 60);
        const m = total % 60;
        if (h === 0) return `${m} min`;
        if (m === 0) return `${h}h`;
        return `${h}h${String(m).padStart(2, '0')}`;
    }

    function formatTimeOfDay(minutes) {
        if (minutes === null || minutes === undefined || !Number.isFinite(Number(minutes))) return '';
        const total = ((Math.round(Number(minutes)) % 1440) + 1440) % 1440;
        const h = Math.floor(total / 60);
        const m = total % 60;
        return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}`;
    }

    function formatDateShort(isoDate) {
        if (!isoDate || typeof isoDate !== 'string' || isoDate.length < 10) return '';
        const parts = isoDate.slice(0, 10).split('-').map(Number);
        if (parts.length !== 3 || parts.some(Number.isNaN)) return isoDate;
        const dt = new Date(Date.UTC(parts[0], parts[1] - 1, parts[2]));
        try {
            return new Intl.DateTimeFormat(global.CURRENT_LANG || 'fr', {
                day: 'numeric',
                month: 'short',
                timeZone: 'UTC'
            }).format(dt);
        } catch (_e) {
            return `${String(parts[2]).padStart(2, '0')}/${String(parts[1]).padStart(2, '0')}`;
        }
    }

    function formatDateNumeric(isoDate) {
        if (!isoDate || typeof isoDate !== 'string' || isoDate.length < 10) return '';
        const parts = isoDate.slice(0, 10).split('-').map(Number);
        if (parts.length !== 3 || parts.some(Number.isNaN)) return isoDate;
        const dt = new Date(Date.UTC(parts[0], parts[1] - 1, parts[2]));
        try {
            return new Intl.DateTimeFormat(global.CURRENT_LANG || 'fr', {
                day: '2-digit',
                month: '2-digit',
                year: 'numeric',
                timeZone: 'UTC'
            }).format(dt);
        } catch (_e) {
            return isoDate;
        }
    }

    function countDaysInMask(mask) {
        const m = Number.isFinite(Number(mask)) && Number(mask) > 0 ? (Number(mask) & 127) : 127;
        let count = 0;
        for (let i = 0; i < 7; i++) {
            if ((m & (1 << i)) !== 0) count++;
        }
        return count || 7;
    }

    function formatFrequencySummary(item, tFn) {
        if (!item || typeof tFn !== 'function') return '';
        const avgDaily = Number(item.avg_daily_departures);
        const perWeek = Number(item.departures_per_week);
        const daysCount = countDaysInMask(item.days_mask);

        let freqText = '';
        if (Number.isFinite(avgDaily) && avgDaily > 0 && (daysCount >= 6 || (daysCount >= 5 && avgDaily >= 1.5))) {
            const c = Math.max(1, Math.round(avgDaily));
            freqText = tFn('freq_per_day', { count: c });
        } else if (Number.isFinite(perWeek) && perWeek > 0) {
            const c = Math.max(1, Math.round(perWeek));
            freqText = tFn('freq_per_week', { count: c });
        }

        const firstStr = formatTimeOfDay(item.first_departure_min);
        const lastStr = formatTimeOfDay(item.last_departure_min);
        let timeText = '';
        if (firstStr && lastStr && firstStr !== lastStr) {
            timeText = `${firstStr} → ${lastStr}`;
        } else if (firstStr) {
            timeText = firstStr;
        }

        if (freqText && timeText) return `${freqText} · ${timeText}`;
        return freqText || timeText;
    }

    function renderOperatingDaysHTML(daysMask, tFn, scheduleItem = null) {
        const mask = Number.isFinite(Number(daysMask)) && Number(daysMask) > 0 ? (Number(daysMask) & 127) : 127;
        const labels = (tFn('weekday_short') || 'L,M,M,J,V,S,D').split(',').slice(0, 7);
        while (labels.length < 7) labels.push('·');

        let activeCount = 0;
        let chipsHtml = '';
        for (let i = 0; i < 7; i++) {
            const isActive = (mask & (1 << i)) !== 0;
            if (isActive) activeCount++;
            chipsHtml += `<span class="trip-day-chip${isActive ? ' active' : ''}" aria-hidden="true">${escapeHTML(labels[i])}</span>`;
        }

        const summary = activeCount >= 7
            ? tFn('operating_days_daily')
            : tFn('operating_days_per_week', { count: activeCount });

        const freqSummary = scheduleItem ? formatFrequencySummary(scheduleItem, tFn) : '';
        let seasonalHtml = '';
        if (scheduleItem && scheduleItem.is_seasonal && scheduleItem.valid_from && scheduleItem.valid_to) {
            const rangeText = tFn('seasonal_validity_range', {
                from: formatDateShort(scheduleItem.valid_from),
                to: formatDateShort(scheduleItem.valid_to)
            });
            seasonalHtml = `<div class="trip-days-seasonal">${escapeHTML(rangeText)}</div>`;
        }

        return `
            <div class="trip-days-block" aria-label="${escapeHTML(tFn('operating_days_label'))}: ${escapeHTML(summary)}">
                <div class="trip-days-header">
                    <span class="trip-days-label">${escapeHTML(tFn('operating_days_label'))}</span>
                    <span class="trip-days-summary">${escapeHTML(summary)}</span>
                </div>
                <div class="trip-days-grid">${chipsHtml}</div>
                ${freqSummary ? `<div class="trip-days-schedule">${escapeHTML(freqSummary)}</div>` : ''}
                ${seasonalHtml}
            </div>
        `;
    }

    function isCompleteShapeForStops(latlngs, stops) {
        if (!latlngs || latlngs.length < 2 || !stops || stops.length < 2) return false;
        const validStops = stops.filter(s => isValidCoord(s.stop_lat, s.stop_lon));
        if (validStops.length < 2) return false;
        const firstStop = validStops[0];
        const lastStop = validStops[validStops.length - 1];
        const firstPt = latlngs[0];
        const lastPt = latlngs[latlngs.length - 1];
        const dist = (pt, st) => Math.hypot(pt[0] - Number(st.stop_lat), pt[1] - Number(st.stop_lon));
        const maxGapDeg = 0.6;
        return (
            (dist(firstPt, firstStop) <= maxGapDeg && dist(lastPt, lastStop) <= maxGapDeg) ||
            (dist(lastPt, firstStop) <= maxGapDeg && dist(firstPt, lastStop) <= maxGapDeg)
        );
    }

    async function getRoadGeometry(stops, options = {}) {
        if (!stops || stops.length < 2) return null;
        const validStops = stops.filter(s => isValidCoord(s.stop_lat, s.stop_lon));
        if (validStops.length < 2) return null;

        const cacheKey = options.cacheKey || validStops.map(s => `${Number(s.stop_lon).toFixed(4)},${Number(s.stop_lat).toFixed(4)}`).join(';');
        if (roadGeometryCache.has(cacheKey)) {
            return roadGeometryCache.get(cacheKey);
        }

        const coords = validStops.map(s => `${s.stop_lon},${s.stop_lat}`).join(';');
        const url = `https://router.project-osrm.org/route/v1/driving/${coords}?geometries=geojson&overview=full`;
        try {
            const response = await fetch(url, options.signal ? { signal: options.signal } : undefined);
            if (!response.ok) return null;
            const data = await response.json();
            if (data.code === 'Ok' && data.routes && data.routes.length > 0) {
                const geom = data.routes[0].geometry;
                roadGeometryCache.set(cacheKey, geom);
                return geom;
            }
        } catch (err) {
            if (err.name !== 'AbortError') {
                console.warn('OSRM fallback error:', err);
            }
        }
        return null;
    }

    async function fetchTripLatLngs(tripData, options = {}) {
        if (!tripData) return [];
        if (tripData.shape_points && tripData.shape_points.length >= 2) {
            const candidate = tripData.shape_points
                .filter(p => isValidCoord(p[0], p[1]))
                .map(p => [p[0], p[1]]);
            if (isCompleteShapeForStops(candidate, tripData.stops)) {
                return candidate;
            }
        }
        if (tripData.stops && tripData.stops.length >= 2) {
            const geom = await getRoadGeometry(tripData.stops, options);
            if (geom && geom.coordinates) {
                return geom.coordinates.map(c => [c[1], c[0]]);
            }
            return tripData.stops
                .filter(s => isValidCoord(s.stop_lat, s.stop_lon))
                .map(s => [s.stop_lat, s.stop_lon]);
        }
        return [];
    }

    function parseGtfsTimeToMin(timeStr) {
        if (!timeStr || typeof timeStr !== 'string') return null;
        const parts = timeStr.trim().split(':');
        if (parts.length < 2) return null;
        const h = Number(parts[0]);
        const m = Number(parts[1]);
        if (!Number.isFinite(h) || !Number.isFinite(m)) return null;
        return h * 60 + m;
    }

    function formatRelativeDuration(minutes) {
        if (minutes === null || minutes === undefined || !Number.isFinite(Number(minutes))) return '';
        const total = Math.round(Number(minutes));
        if (total <= 0) return '';
        return `+${formatDuration(total)}`;
    }

    function readRecentSearches() {
        try {
            const parsed = JSON.parse(localStorage.getItem('linia_recents') || '[]');
            if (!Array.isArray(parsed)) return [];
            return parsed.filter(r => r && typeof r.id === 'string' && typeof r.name === 'string');
        } catch (_e) {
            return [];
        }
    }

    function saveRecentSearch(id, name) {
        if (!id || !name) return;
        try {
            const recents = readRecentSearches().filter(r => r.id !== String(id));
            recents.unshift({ id: String(id), name: String(name), date: Date.now() });
            if (recents.length > 5) recents.pop();
            localStorage.setItem('linia_recents', JSON.stringify(recents));
        } catch (_e) {
            // ignore storage errors
        }
    }

    function clearRecentSearches() {
        try {
            localStorage.removeItem('linia_recents');
        } catch (_e) {
            // ignore storage errors
        }
    }

    function bindStopAutocomplete(inputEl, dropdownEl, onSelect, options = {}) {
        if (!inputEl || !dropdownEl) return;
        let timer = null;
        let ctrl = null;
        let currentItems = [];
        let activeIndex = -1;
        const itemClass = options.itemClass || 'features-sug-item';
        const emptyClass = options.emptyClass || 'features-sug-empty';
        const emptyLabelFn = options.emptyLabelFn || (() => 'Aucun arrêt trouvé.');
        const emptyStateProvider = typeof options.emptyStateProvider === 'function' ? options.emptyStateProvider : null;
        const clearOnSelect = Boolean(options.clearOnSelect);
        const delayMs = options.delayMs || 220;
        const spinnerEl = options.spinnerEl || null;
        const iconEl = options.iconEl || null;

        const listboxId = dropdownEl.id || `linia-listbox-${Math.random().toString(36).slice(2, 8)}`;
        dropdownEl.id = listboxId;
        dropdownEl.setAttribute('role', 'listbox');
        inputEl.setAttribute('role', 'combobox');
        inputEl.setAttribute('aria-autocomplete', 'list');
        inputEl.setAttribute('aria-controls', listboxId);
        inputEl.setAttribute('aria-expanded', 'false');

        function setLoading(isLoading) {
            if (spinnerEl) spinnerEl.style.display = isLoading ? 'inline-block' : 'none';
            if (iconEl) iconEl.style.display = isLoading ? 'none' : '';
        }

        function closeDropdown(clearContent = false) {
            dropdownEl.classList.remove('visible');
            inputEl.setAttribute('aria-expanded', 'false');
            inputEl.removeAttribute('aria-activedescendant');
            activeIndex = -1;
            if (clearContent) {
                dropdownEl.innerHTML = '';
                currentItems = [];
            }
        }

        function highlightIndex(idx) {
            const nodes = dropdownEl.querySelectorAll(`.${itemClass}`);
            if (!nodes.length) {
                activeIndex = -1;
                inputEl.removeAttribute('aria-activedescendant');
                return;
            }
            activeIndex = ((idx % nodes.length) + nodes.length) % nodes.length;
            nodes.forEach((node, i) => {
                const isActive = i === activeIndex;
                node.classList.toggle('is-active', isActive);
                node.setAttribute('aria-selected', isActive ? 'true' : 'false');
                if (isActive) {
                    inputEl.setAttribute('aria-activedescendant', node.id);
                    node.scrollIntoView({ block: 'nearest' });
                }
            });
        }

        function selectStop(stop) {
            if (!stop) return;
            inputEl.value = clearOnSelect ? '' : stop.stop_name;
            closeDropdown(true);
            onSelect(stop);
        }

        function renderEmptyStateSuggestions() {
            if (!emptyStateProvider) return false;
            const cfg = emptyStateProvider();
            const list = cfg && Array.isArray(cfg.items) ? cfg.items : [];
            if (!list.length) {
                closeDropdown(true);
                return false;
            }
            dropdownEl.innerHTML = '';
            currentItems = list.map(it => ({
                stop_id: it.stop_id || it.id,
                stop_name: it.stop_name || it.name
            })).filter(it => it.stop_id && it.stop_name);
            activeIndex = -1;
            inputEl.removeAttribute('aria-activedescendant');
            if (!currentItems.length) {
                closeDropdown(true);
                return false;
            }

            if (cfg.label) {
                const head = document.createElement('div');
                head.className = 'suggestion-section-head';

                const lbl = document.createElement('span');
                lbl.className = 'suggestion-section-label';
                lbl.textContent = cfg.label;
                head.appendChild(lbl);

                if (cfg.isRecent && typeof cfg.onClear === 'function' && cfg.clearLabel) {
                    const clearBtn = document.createElement('button');
                    clearBtn.type = 'button';
                    clearBtn.className = 'suggestion-clear-btn';
                    clearBtn.textContent = cfg.clearLabel;
                    clearBtn.addEventListener('mousedown', (e) => {
                        e.preventDefault();
                        e.stopPropagation();
                        cfg.onClear();
                        renderEmptyStateSuggestions();
                    });
                    head.appendChild(clearBtn);
                }
                dropdownEl.appendChild(head);
            }

            const iconSvg = cfg.isRecent
                ? '<svg class="suggestion-preset-icon" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"></circle><polyline points="12 6 12 12 16 14"></polyline></svg>'
                : '<svg class="suggestion-preset-icon" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 10c0 7-9 13-9 13s-9-6-9-13a9 9 0 0 1 18 0z"></path><circle cx="12" cy="10" r="3"></circle></svg>';

            currentItems.forEach((stop, i) => {
                const item = document.createElement('div');
                item.className = `${itemClass} suggestion-item--preset`;
                item.id = `${listboxId}-opt-${i}`;
                item.setAttribute('role', 'option');
                item.setAttribute('aria-selected', 'false');
                item.innerHTML = iconSvg;
                const nameSpan = document.createElement('span');
                nameSpan.textContent = stop.stop_name;
                item.appendChild(nameSpan);
                item.addEventListener('mouseenter', () => highlightIndex(i));
                item.addEventListener('mousedown', (e) => {
                    e.preventDefault();
                    selectStop(stop);
                });
                dropdownEl.appendChild(item);
            });

            dropdownEl.classList.add('visible');
            inputEl.setAttribute('aria-expanded', 'true');
            return true;
        }

        inputEl.addEventListener('input', () => {
            const q = inputEl.value.trim();
            clearTimeout(timer);
            if (q.length < 2) {
                if (ctrl) ctrl.abort();
                setLoading(false);
                if (q.length === 0 && emptyStateProvider && document.activeElement === inputEl) {
                    renderEmptyStateSuggestions();
                } else {
                    closeDropdown(true);
                }
                return;
            }
            timer = setTimeout(async () => {
                if (ctrl) ctrl.abort();
                ctrl = new AbortController();
                setLoading(true);
                try {
                    const res = await fetch(`/api/search_stops?query=${encodeURIComponent(q)}`, { signal: ctrl.signal });
                    const data = await res.json();
                    if (!res.ok) return;
                    dropdownEl.innerHTML = '';
                    currentItems = Array.isArray(data) ? data : [];
                    activeIndex = -1;
                    inputEl.removeAttribute('aria-activedescendant');

                    if (!currentItems.length) {
                        const empty = document.createElement('div');
                        empty.className = emptyClass;
                        empty.setAttribute('role', 'status');
                        empty.textContent = emptyLabelFn();
                        dropdownEl.appendChild(empty);
                        dropdownEl.classList.add('visible');
                        inputEl.setAttribute('aria-expanded', 'true');
                        return;
                    }
                    currentItems.forEach((stop, i) => {
                        const item = document.createElement('div');
                        item.className = itemClass;
                        item.id = `${listboxId}-opt-${i}`;
                        item.setAttribute('role', 'option');
                        item.setAttribute('aria-selected', 'false');
                        item.textContent = stop.stop_name;
                        item.addEventListener('mouseenter', () => highlightIndex(i));
                        item.addEventListener('mousedown', (e) => {
                            e.preventDefault();
                            selectStop(stop);
                        });
                        dropdownEl.appendChild(item);
                    });
                    dropdownEl.classList.add('visible');
                    inputEl.setAttribute('aria-expanded', 'true');
                } catch (err) {
                    if (err.name !== 'AbortError') console.error(err);
                } finally {
                    setLoading(false);
                }
            }, delayMs);
        });

        inputEl.addEventListener('focus', () => {
            const q = inputEl.value.trim();
            if (q.length === 0 && emptyStateProvider) {
                renderEmptyStateSuggestions();
            } else if (dropdownEl.children.length > 0 && q.length >= 2) {
                dropdownEl.classList.add('visible');
                inputEl.setAttribute('aria-expanded', 'true');
            }
        });

        inputEl.addEventListener('keydown', (e) => {
            const isOpen = dropdownEl.classList.contains('visible');
            if (e.key === 'ArrowDown') {
                if (!isOpen && inputEl.value.trim().length === 0 && emptyStateProvider) {
                    renderEmptyStateSuggestions();
                } else if (!isOpen && currentItems.length > 0) {
                    dropdownEl.classList.add('visible');
                    inputEl.setAttribute('aria-expanded', 'true');
                }
                if (currentItems.length > 0) {
                    e.preventDefault();
                    highlightIndex(activeIndex < 0 ? 0 : activeIndex + 1);
                }
            } else if (e.key === 'ArrowUp') {
                if (isOpen && currentItems.length > 0) {
                    e.preventDefault();
                    highlightIndex(activeIndex <= 0 ? currentItems.length - 1 : activeIndex - 1);
                }
            } else if (e.key === 'Enter') {
                if (isOpen && currentItems.length > 0) {
                    e.preventDefault();
                    const chosen = activeIndex >= 0 ? currentItems[activeIndex] : currentItems[0];
                    selectStop(chosen);
                }
            } else if (e.key === 'Escape') {
                if (isOpen) {
                    e.preventDefault();
                    closeDropdown(false);
                }
            }
        });

        document.addEventListener('click', (e) => {
            if (!inputEl.contains(e.target) && !dropdownEl.contains(e.target)) {
                closeDropdown(false);
            }
        });
    }

    global.LiniaUtils = {
        escapeHTML,
        isValidCoord,
        getOperatorInfo,
        getOperatorColor,
        getOperatorBadgeStyle,
        getOperatorBookingUrl,
        buildBookingLinkHTML,
        trackEvent,
        showToast,
        formatDuration,
        formatTimeOfDay,
        formatDateShort,
        formatDateNumeric,
        parseGtfsTimeToMin,
        formatRelativeDuration,
        readRecentSearches,
        saveRecentSearch,
        clearRecentSearches,
        countDaysInMask,
        formatFrequencySummary,
        renderOperatingDaysHTML,
        isCompleteShapeForStops,
        getRoadGeometry,
        fetchTripLatLngs,
        bindStopAutocomplete
    };
})(window);

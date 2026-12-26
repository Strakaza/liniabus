// Contrôleur unifié de la carte Liniabus : Départs directs (Destinations + Lignes) & Point de rencontre
document.addEventListener('DOMContentLoaded', function () {
    const {
        escapeHTML,
        isValidCoord,
        getOperatorInfo,
        getOperatorColor,
        getOperatorBadgeStyle,
        buildBookingLinkHTML,
        trackEvent = () => {},
        showToast: _showToast,
        formatDuration,
        formatDateShort,
        formatDateNumeric,
        parseGtfsTimeToMin,
        formatRelativeDuration,
        readRecentSearches,
        saveRecentSearch,
        clearRecentSearches,
        formatFrequencySummary,
        renderOperatingDaysHTML,
        fetchTripLatLngs,
        bindStopAutocomplete
    } = window.LiniaUtils;

    // Palette cartographique 4 paliers (régions européennes + réseau routier de lignes directes)
    const ISO_BANDS = [
        { id: 'b3', maxMin: 180, label: '< 3h', color: '#16a34a', fill: '#22c55e', line: '#15803d', weight: 3.2, fillOpacity: 0.28 },
        { id: 'b6', maxMin: 360, label: '3–6h', color: '#0d9488', fill: '#14b8a6', line: '#0f766e', weight: 2.6, fillOpacity: 0.27 },
        { id: 'b10', maxMin: 600, label: '6–10h', color: '#2563eb', fill: '#3b82f6', line: '#1d4ed8', weight: 2.2, fillOpacity: 0.24 },
        { id: 'bmax', maxMin: Infinity, label: '> 10h', color: '#414283', fill: '#6366f1', line: '#414283', weight: 1.8, fillOpacity: 0.22 }
    ];

    const ORIGIN_COLORS = ['#1a1a1b', '#2563eb', '#0d9488', '#d97706'];
    const COLOR_CITY_A = '#414283';
    const COLOR_CITY_B = '#2563eb';
    const MAX_ORIGINS = 4;

    function isDarkTheme() {
        return document.documentElement.getAttribute('data-theme') === 'dark';
    }

    function getMapCasingColor() {
        return isDarkTheme() ? '#0e1021' : '#ffffff';
    }

    function getMarkerStrokeColor() {
        return isDarkTheme() ? '#131528' : '#ffffff';
    }

    function syncMapThemePalette() {
        const dark = isDarkTheme();
        ISO_BANDS[0].color = dark ? '#22c55e' : '#16a34a';
        ISO_BANDS[0].line = dark ? '#22c55e' : '#15803d';
        ISO_BANDS[1].color = dark ? '#2dd4bf' : '#0d9488';
        ISO_BANDS[1].line = dark ? '#14b8a6' : '#0f766e';
        ISO_BANDS[2].color = dark ? '#60a5fa' : '#2563eb';
        ISO_BANDS[2].line = dark ? '#3b82f6' : '#1d4ed8';
        ISO_BANDS[3].color = dark ? '#9aa8ff' : '#414283';
        ISO_BANDS[3].fill = dark ? '#7c84f8' : '#6366f1';
        ISO_BANDS[3].line = dark ? '#8b96ff' : '#414283';
        ORIGIN_COLORS[0] = dark ? '#eef0ff' : '#1a1a1b';
    }
    syncMapThemePalette();

    const MAJOR_LABEL_IDS = new Set([
        'CITY_paris', 'CITY_london', 'CITY_berlin', 'CITY_amsterdam', 'CITY_brussels',
        'CITY_lyon', 'CITY_marseille', 'CITY_bordeaux', 'CITY_toulouse', 'CITY_nantes',
        'CITY_strasbourg', 'CITY_lille', 'CITY_nice', 'CITY_montpellier', 'CITY_rennes',
        'CITY_zurich', 'CITY_geneva', 'CITY_basel', 'CITY_bern', 'CITY_lausanne',
        'CITY_milan', 'CITY_turin', 'CITY_rome', 'CITY_venice', 'CITY_florence', 'CITY_bologna', 'CITY_genoa',
        'CITY_munich', 'CITY_frankfurt', 'CITY_cologne', 'CITY_hamburg', 'CITY_stuttgart', 'CITY_nuremberg', 'CITY_dusseldorf',
        'CITY_barcelona', 'CITY_madrid', 'CITY_valencia', 'CITY_bilbao', 'CITY_lisbon', 'CITY_porto',
        'CITY_vienna', 'CITY_prague', 'CITY_budapest', 'CITY_warsaw', 'CITY_krakow', 'CITY_luxembourg',
        'CITY_metz', 'CITY_nancy', 'CITY_dijon', 'CITY_besancon', 'CITY_grenoble', 'CITY_annecy'
    ]);

    const feedMeta = window.FEED_META || {};
    let feedMinDate = feedMeta.min_date || '';
    let feedMaxDate = feedMeta.max_date || '';
    const isSeoPath = window.location.pathname.includes('/bus/');
    let preserveInitialSeoUrl = isSeoPath;

    // Initialisation Leaflet
    const map = L.map('map', {
        center: [48.2, 7.5],
        zoom: 5,
        zoomControl: false,
        attributionControl: true
    });
    const zoomControl = L.control.zoom({ position: window.innerWidth <= 900 ? 'topleft' : 'bottomright' }).addTo(map);
    let lastZoomPosition = window.innerWidth <= 900 ? 'topleft' : 'bottomright';
    window.addEventListener('resize', () => {
        const nextPos = window.innerWidth <= 900 ? 'topleft' : 'bottomright';
        if (nextPos !== lastZoomPosition) {
            zoomControl.setPosition(nextPos);
            lastZoomPosition = nextPos;
        }
    });

    map.createPane('regionsPane');
    map.getPane('regionsPane').style.zIndex = 330;

    map.createPane('networkPane');
    map.getPane('networkPane').style.zIndex = 420;
    map.getPane('networkPane').style.pointerEvents = 'none';

    map.createPane('pointsPane');
    map.getPane('pointsPane').style.zIndex = 460;

    map.createPane('selectedLinePane');
    map.getPane('selectedLinePane').style.zIndex = 520;

    map.createPane('calloutPane');
    map.getPane('calloutPane').style.zIndex = 620;

    L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
        maxZoom: 19,
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
    }).addTo(map);

    const networkRenderer = L.canvas({ padding: 0.5, pane: 'networkPane' });
    const pointsRenderer = L.canvas({ padding: 0.5, pane: 'pointsPane' });
    const networkLayer = L.layerGroup().addTo(map);
    const pointsLayer = L.layerGroup().addTo(map);
    const calloutsLayer = L.layerGroup().addTo(map);
    const originsLayer = L.layerGroup().addTo(map);
    const linesLayer = L.layerGroup().addTo(map);
    const previewLayer = L.layerGroup().addTo(map);

    // État applicatif unifié
    let currentMode = 'direct'; // 'direct' | 'meeting'
    let currentSubTab = 'destinations'; // 'destinations' | 'lines'
    let isoOrigins = []; // 1 à 4 villes de départ
    let isoDestinations = [];
    let isoEdges = [];
    let isoLineChanges = null;
    let isChangesExpanded = false;

    // Données du sous-onglet Lignes (chargées à la demande / mises en cache par origin_id)
    let linesCache = new Map();
    let activeLines = [];
    let activeLinesOriginId = null;

    let meetingOriginA = null;
    let meetingOriginB = null;
    let meetingData = null;

    let showRegions = true;
    let showNetwork = true;
    let regionsLayer = null;
    let regionsGeoJSONPromise = null;
    let activeRegionStats = new Map();

    // Filtres
    let maxHoursFilter = 0; // 0 = toutes
    let whenMode = 'any'; // 'any' | 'weekend' | 'date'
    let selectedDate = '';
    let selectedWeekend = '';
    let selectedWeekendReturn = '';
    let availableWeekends = Array.isArray(feedMeta.weekends) ? feedMeta.weekends : [];
    let weekendMode = false;
    let roundtripOnly = false;
    let pickerMinDate = feedMinDate;
    const globalActiveOperators = Array.isArray(window.ACTIVE_OPERATORS) ? window.ACTIVE_OPERATORS : [];
    let selectedOperators = new Set(); // vide = Tous les opérateurs ; sinon liste explicite des opérateurs retenus
    let availableOperators = [];
    let isoAvailableOperators = [];
    let isFiltersOpen = false;
    let activeSort = 'duration';
    let localFilterText = '';

    // État détail & UI
    let isDetailOpen = false;
    let currentDetailContext = null; // { type: 'direct', originId, destId } | { type: 'line', tripId } | { type: 'meeting', meetingId }
    let lastTrackedOriginsKey = '';
    let lastTrackedMeetingKey = '';
    let isPanelCollapsed = false;
    let mobileSheetSnap = 'half'; // 'collapsed' | 'half' | 'expanded'
    let markerByStopId = new Map();
    let fetchController = null;
    let lastRenderedItems = [];

    // Éléments DOM
    const unifiedPanel = document.getElementById('unifiedPanel');
    const unifiedPanelHeader = unifiedPanel ? unifiedPanel.querySelector('.unified-panel-header') : null;
    const panelSheetHandle = document.getElementById('panelSheetHandle');
    const panelCollapseBtn = document.getElementById('panelCollapseBtn');
    const detailSheetHandle = document.getElementById('detailSheetHandle');
    const detailCollapseBtn = document.getElementById('detailCollapseBtn');
    const reopenPanelBtn = document.getElementById('reopenPanelBtn');
    const reopenPanelLabel = document.getElementById('reopenPanelLabel');
    const panelShareBtn = document.getElementById('panelShareBtn');

    const modeTabs = document.getElementById('modeTabs');
    const directInputBlock = document.getElementById('directInputBlock');
    const meetingInputBlock = document.getElementById('meetingInputBlock');
    const originCityInput = document.getElementById('originCityInput');
    const originSuggestions = document.getElementById('originSuggestions');
    const addOriginBtn = document.getElementById('addOriginBtn');
    const originChipsEl = document.getElementById('originChips');
    const extraOriginWrap = document.getElementById('extraOriginWrap');
    const extraOriginInput = document.getElementById('extraOriginInput');
    const extraOriginSuggestions = document.getElementById('extraOriginSuggestions');
    const noDirectRouteBanner = document.getElementById('noDirectRouteBanner');

    const meetingCityAInput = document.getElementById('meetingCityAInput');
    const meetingSuggestionsA = document.getElementById('meetingSuggestionsA');
    const meetingCityBInput = document.getElementById('meetingCityBInput');
    const meetingSuggestionsB = document.getElementById('meetingSuggestionsB');
    const meetingDirectNote = document.getElementById('meetingDirectNote');

    const unifiedToolbar = document.getElementById('unifiedToolbar');
    const directSubTabs = document.getElementById('directSubTabs');
    const destTabCount = document.getElementById('destTabCount');
    const linesTabCount = document.getElementById('linesTabCount');

    const localFilterInput = document.getElementById('localFilterInput');
    const filtersToggleBtn = document.getElementById('filtersToggleBtn');
    const filtersActiveBadge = document.getElementById('filtersActiveBadge');
    const filtersChevron = document.getElementById('filtersChevron');
    const activeFilterChipsEl = document.getElementById('activeFilterChips');
    const filtersDrawer = document.getElementById('filtersDrawer');

    const durationFilterGroup = document.getElementById('durationFilterGroup');
    const whenFilterGroup = document.getElementById('whenFilterGroup');
    const returnFilterGroup = document.getElementById('returnFilterGroup');
    const durationPills = document.getElementById('durationPills');
    const durationSlider = document.getElementById('durationSlider');
    const durationReadout = document.getElementById('durationReadout');
    const whenAnyBtn = document.getElementById('whenAnyBtn');
    const weekendToggle = document.getElementById('weekendToggle');
    const whenDateBtn = document.getElementById('whenDateBtn');
    const weekendSelectWrap = document.getElementById('weekendSelectWrap');
    const weekendSelect = document.getElementById('weekendSelect');
    const weekendClearBtn = document.getElementById('weekendClearBtn');
    const specificDateWrap = document.getElementById('specificDateWrap');
    const dateInput = document.getElementById('dateInput');
    const dateClearBtn = document.getElementById('dateClearBtn');
    const dateValidityEl = document.getElementById('dateValidity');
    const roundtripToggle = document.getElementById('roundtripToggle');
    const roundtripDescEl = document.getElementById('roundtripDesc');
    const operatorFilterGroup = document.getElementById('operatorFilterGroup');
    const operatorFilterPills = document.getElementById('operatorFilterPills');
    const operatorReadout = document.getElementById('operatorReadout');

    const changesBarEl = document.getElementById('changesBar');
    const sortBar = document.getElementById('sortBar');
    const sortPills = document.getElementById('sortPills');
    const resultsCountEl = document.getElementById('resultsCount');
    const resultsBody = document.getElementById('resultsBody');

    const detailPanel = document.getElementById('detailPanel');
    const detailTitle = document.getElementById('detailTitle');
    const detailSubtitle = document.getElementById('detailSubtitle');
    const detailBody = document.getElementById('detailBody');
    const detailClose = document.getElementById('detailClose');
    const detailBackLabel = document.getElementById('detailBackLabel');

    const mapLegendWrap = document.getElementById('mapLegendWrap');
    const legendMobileToggle = document.getElementById('legendMobileToggle');
    const mapLegend = document.getElementById('mapLegend');
    const legendItemsEl = document.getElementById('legendItems');
    const toggleRegionsBtn = document.getElementById('toggleRegionsBtn');
    const toggleNetworkBtn = document.getElementById('toggleNetworkBtn');

    const loadingOverlay = document.getElementById('loadingOverlay');
    const loadingText = document.getElementById('loadingText');
    const toastContainer = document.getElementById('toastContainer');

    function showToast(msg, type = 'info') {
        _showToast(toastContainer, msg, type, 3200);
    }

    function showLoading(msg) {
        if (loadingText) loadingText.textContent = msg || i18n.t('loading');
        if (loadingOverlay) loadingOverlay.classList.add('visible');
    }

    function hideLoading() {
        if (loadingOverlay) loadingOverlay.classList.remove('visible');
    }

    function getBandForMinutes(minutes) {
        if (minutes === null || minutes === undefined || !Number.isFinite(minutes)) {
            return ISO_BANDS[3];
        }
        for (const band of ISO_BANDS) {
            if (minutes <= band.maxMin) return band;
        }
        return ISO_BANDS[3];
    }

    function isMobileLayout() {
        return window.innerWidth <= 900;
    }

    function getMobileNavHeight() {
        const nav = document.querySelector('.bottom-nav');
        if (!nav) return 60;
        const h = nav.getBoundingClientRect().height;
        return h > 0 ? Math.round(h) : 60;
    }

    function getMobileSheetHeightPx(snap = mobileSheetSnap) {
        if (snap === 'collapsed') return 0;
        const vh = window.innerHeight || 740;
        const navH = getMobileNavHeight();
        if (snap === 'expanded') {
            return Math.max(320, Math.round(vh - navH - 46));
        }
        const ratio = isDetailOpen ? 0.46 : 0.54;
        return Math.max(240, Math.min(Math.round(vh * ratio), vh - navH - 196));
    }

    function getMobileBottomOcclusionPx(snap = mobileSheetSnap) {
        const navH = getMobileNavHeight();
        if (snap === 'collapsed' || isPanelCollapsed) {
            return Math.round(navH + 80);
        }
        return Math.round(navH + getMobileSheetHeightPx(snap) + 12);
    }

    function getFitPadding() {
        const isDesktop = !isMobileLayout();
        if (isDesktop) {
            return {
                paddingTopLeft: [isPanelCollapsed ? 40 : 425, 56],
                paddingBottomRight: [56, 92]
            };
        }
        const vh = window.innerHeight || 740;
        const bottomOcclusion = getMobileBottomOcclusionPx(mobileSheetSnap) + 18;
        return {
            paddingTopLeft: [62, 62],
            paddingBottomRight: [24, Math.min(bottomOcclusion, Math.round(vh * 0.72))]
        };
    }

    function getPrimaryOrigin() {
        return isoOrigins.length > 0 ? isoOrigins[0] : null;
    }

    function getOriginById(stopId) {
        return isoOrigins.find(o => o.stop_id === stopId) || getPrimaryOrigin();
    }

    function copyTextToClipboard(text) {
        if (navigator.clipboard && navigator.clipboard.writeText) {
            return navigator.clipboard.writeText(text).then(() => true).catch(() => false);
        }
        try {
            const ta = document.createElement('textarea');
            ta.value = text;
            ta.style.position = 'fixed';
            ta.style.opacity = '0';
            document.body.appendChild(ta);
            ta.select();
            const ok = document.execCommand('copy');
            document.body.removeChild(ta);
            return Promise.resolve(ok);
        } catch (_err) {
            return Promise.resolve(false);
        }
    }

    // --- SYNCHRONISATION URL & PARTAGE ---

    function buildCurrentShareUrl(overrideDetail = null) {
        const mapBase = window.location.pathname.includes('/bus/')
            ? (document.querySelector('.bottom-nav-item.active')?.getAttribute('href') || '/carte')
            : window.location.pathname;
        const url = new URL(mapBase, window.location.origin);

        if (currentMode === 'meeting') {
            url.searchParams.set('mode', 'meeting');
            if (meetingOriginA) url.searchParams.set('stop_a', meetingOriginA.stop_id);
            if (meetingOriginB) url.searchParams.set('stop_b', meetingOriginB.stop_id);
            const det = overrideDetail || currentDetailContext;
            if (det && det.type === 'meeting' && det.meetingId) {
                url.searchParams.set('meeting_id', det.meetingId);
            }
        } else {
            if (isoOrigins.length > 1) {
                url.searchParams.set('stop_ids', isoOrigins.map(o => o.stop_id).join(','));
            } else if (isoOrigins.length === 1) {
                url.searchParams.set('stop_id', isoOrigins[0].stop_id);
            }
            if (currentSubTab === 'lines') {
                url.searchParams.set('tab', 'lines');
            }
            const det = overrideDetail || currentDetailContext;
            if (det && det.type === 'direct' && det.destId) {
                url.searchParams.set('dest_id', det.destId);
            } else if (det && det.type === 'line' && det.tripId) {
                url.searchParams.set('trip_id', det.tripId);
            }
        }

        if (maxHoursFilter > 0) url.searchParams.set('max_h', String(maxHoursFilter));
        if (weekendMode && selectedWeekend) url.searchParams.set('weekend', selectedWeekend);
        else if (selectedDate) url.searchParams.set('date', selectedDate);
        if (roundtripOnly && !weekendMode) url.searchParams.set('roundtrip', '1');
        if (selectedOperators.size > 0) url.searchParams.set('op', getSelectedOperatorsParam());

        return url.toString();
    }

    function syncUrlState(userTriggered = true) {
        if (preserveInitialSeoUrl && !userTriggered) return;
        if (userTriggered) preserveInitialSeoUrl = false;
        const hasState = (currentMode === 'direct' && isoOrigins.length > 0) ||
            (currentMode === 'meeting' && (meetingOriginA || meetingOriginB));
        if (!hasState && currentMode === 'direct') return;
        try {
            const target = new URL(buildCurrentShareUrl());
            window.history.replaceState(null, '', target.pathname + target.search);
        } catch (_e) {
            // ignore history errors
        }
    }

    function updateShareButtonVisibility() {
        if (!panelShareBtn) return;
        const visible = (currentMode === 'direct' && isoOrigins.length > 0) ||
            (currentMode === 'meeting' && Boolean(meetingOriginA && meetingOriginB));
        panelShareBtn.style.display = visible ? '' : 'none';
    }

    async function shareCurrentUrl(url, title) {
        if (navigator.share && isMobileLayout()) {
            try {
                await navigator.share({
                    title: title || document.title || 'Liniabus',
                    url
                });
                return;
            } catch (err) {
                if (err && err.name === 'AbortError') return;
            }
        }
        const ok = await copyTextToClipboard(url);
        if (ok) showToast(i18n.t('share_link_copied'), 'success');
    }

    if (panelShareBtn) {
        panelShareBtn.addEventListener('click', () => {
            const primary = getPrimaryOrigin();
            const shareTitle = primary ? `Liniabus — ${primary.stop_name}` : 'Liniabus';
            shareCurrentUrl(buildCurrentShareUrl(), shareTitle);
        });
    }

    // --- COLLAPSE / EXPAND PANNEAU (MOBILE 3-SNAP BOTTOM-SHEET + DESKTOP) ---

    function updateReopenButtonLabel() {
        if (!reopenPanelLabel) return;
        if (isDetailOpen && detailTitle && detailTitle.textContent.trim()) {
            reopenPanelLabel.textContent = detailTitle.textContent.trim();
            return;
        }
        const count = currentMode === 'direct' && currentSubTab === 'lines'
            ? getFilteredLines().length
            : lastRenderedItems.length;
        const hasData = (currentMode === 'direct' && isoOrigins.length > 0) ||
            (currentMode === 'meeting' && Boolean(meetingData));
        reopenPanelLabel.textContent = hasData
            ? i18n.t('show_results_count', { count })
            : i18n.t('show_panel');
    }

    let sheetCalloutTimer = null;

    function setMobileSheetSnap(snap) {
        const normalized = (snap === 'collapsed' || snap === 'expanded') ? snap : 'half';
        mobileSheetSnap = normalized;
        isPanelCollapsed = normalized === 'collapsed';
        if (unifiedPanel) {
            unifiedPanel.style.height = '';
            unifiedPanel.style.transform = '';
            unifiedPanel.classList.remove('is-dragging');
            unifiedPanel.classList.toggle('collapsed', isPanelCollapsed);
            unifiedPanel.classList.toggle('sheet-expanded', normalized === 'expanded');
            unifiedPanel.classList.toggle('sheet-half', normalized === 'half');
            unifiedPanel.classList.toggle('sheet-detail-open', isDetailOpen);
        }
        if (reopenPanelBtn) {
            reopenPanelBtn.style.display = isPanelCollapsed ? 'inline-flex' : 'none';
        }
        updateReopenButtonLabel();
        if (sheetCalloutTimer) clearTimeout(sheetCalloutTimer);
        if (isMobileLayout() && !isDetailOpen && lastRenderedItems.length) {
            sheetCalloutTimer = setTimeout(() => {
                renderCallouts(lastRenderedItems, currentMode);
            }, 260);
        }
    }

    function setPanelCollapsed(collapsed) {
        if (isMobileLayout()) {
            setMobileSheetSnap(collapsed ? 'collapsed' : 'half');
            return;
        }
        isPanelCollapsed = Boolean(collapsed);
        if (unifiedPanel) {
            unifiedPanel.classList.toggle('collapsed', isPanelCollapsed);
            unifiedPanel.classList.remove('sheet-expanded', 'sheet-half', 'is-dragging');
            unifiedPanel.style.height = '';
            unifiedPanel.style.transform = '';
        }
        if (reopenPanelBtn) {
            reopenPanelBtn.style.display = isPanelCollapsed ? 'inline-flex' : 'none';
        }
        updateReopenButtonLabel();
    }

    let suppressNextHandleClick = false;

    function attachSheetDragGesture(el, allowButtons = false) {
        if (!el || !unifiedPanel) return;
        let startY = 0;
        let startTime = 0;
        let startHeight = 0;
        let dragging = false;
        let lastDy = 0;

        el.addEventListener('touchstart', (e) => {
            if (!isMobileLayout() || !e.touches || e.touches.length !== 1) return;
            if (!allowButtons && e.target.closest('button, a, input, select, label')) return;
            startY = e.touches[0].clientY;
            startTime = Date.now();
            startHeight = unifiedPanel.getBoundingClientRect().height;
            dragging = false;
            lastDy = 0;
        }, { passive: true });

        el.addEventListener('touchmove', (e) => {
            if (!isMobileLayout() || !startTime || !e.touches || e.touches.length !== 1) return;
            const dy = e.touches[0].clientY - startY;
            lastDy = dy;
            if (!dragging) {
                if (Math.abs(dy) < 7) return;
                dragging = true;
                unifiedPanel.classList.add('is-dragging');
            }
            if (e.cancelable) e.preventDefault();
            const maxH = getMobileSheetHeightPx('expanded') + 18;
            const rawH = startHeight - dy;
            const minDragH = 140;
            if (rawH >= minDragH) {
                unifiedPanel.style.height = `${Math.min(maxH, rawH)}px`;
                unifiedPanel.style.transform = '';
            } else {
                unifiedPanel.style.height = `${minDragH}px`;
                unifiedPanel.style.transform = `translateY(${Math.round(minDragH - rawH)}px)`;
            }
        }, { passive: false });

        const finishDrag = () => {
            if (!startTime) return;
            const elapsed = Math.max(1, Date.now() - startTime);
            const wasDragging = dragging;
            const dy = lastDy;
            startTime = 0;
            dragging = false;

            if (!wasDragging) return;
            suppressNextHandleClick = true;
            setTimeout(() => { suppressNextHandleClick = false; }, 220);

            const vy = dy / elapsed; // px/ms (>0 vers le bas, <0 vers le haut)
            const halfH = getMobileSheetHeightPx('half');
            const expH = getMobileSheetHeightPx('expanded');
            const finalH = startHeight - dy;

            let targetSnap = mobileSheetSnap;
            if (vy < -0.35) {
                targetSnap = 'expanded';
            } else if (vy > 0.35) {
                targetSnap = mobileSheetSnap === 'expanded' ? 'half' : 'collapsed';
            } else if (finalH < halfH * 0.56) {
                targetSnap = 'collapsed';
            } else if (finalH > (halfH + expH) / 2) {
                targetSnap = 'expanded';
            } else {
                targetSnap = 'half';
            }
            setMobileSheetSnap(targetSnap);
        };

        el.addEventListener('touchend', finishDrag, { passive: true });
        el.addEventListener('touchcancel', finishDrag, { passive: true });
    }

    attachSheetDragGesture(panelSheetHandle, true);
    attachSheetDragGesture(unifiedPanelHeader, false);
    attachSheetDragGesture(detailSheetHandle, true);
    attachSheetDragGesture(detailPanel ? detailPanel.querySelector('.features-detail-header') : null, false);

    if (panelCollapseBtn) {
        panelCollapseBtn.addEventListener('click', () => setPanelCollapsed(true));
    }
    if (detailCollapseBtn) {
        detailCollapseBtn.addEventListener('click', () => setPanelCollapsed(true));
    }
    if (panelSheetHandle) {
        panelSheetHandle.addEventListener('click', () => {
            if (suppressNextHandleClick) return;
            if (isMobileLayout()) {
                setMobileSheetSnap(mobileSheetSnap === 'expanded' ? 'half' : 'expanded');
            } else {
                setPanelCollapsed(!isPanelCollapsed);
            }
        });
    }
    if (detailSheetHandle) {
        detailSheetHandle.addEventListener('click', () => {
            if (suppressNextHandleClick) return;
            if (isMobileLayout()) {
                setMobileSheetSnap(mobileSheetSnap === 'expanded' ? 'half' : 'expanded');
            }
        });
    }
    if (reopenPanelBtn) {
        reopenPanelBtn.addEventListener('click', () => setPanelCollapsed(false));
    }

    if (isMobileLayout() && unifiedPanel) {
        unifiedPanel.classList.add('sheet-half');
    }

    // Auto-expansion du panneau mobile au focus d'un champ de recherche pour laisser place aux suggestions & au clavier
    [originCityInput, extraOriginInput, meetingCityAInput, meetingCityBInput, localFilterInput].forEach(inp => {
        if (!inp) return;
        inp.addEventListener('focus', () => {
            if (isMobileLayout() && mobileSheetSnap !== 'expanded') {
                setMobileSheetSnap('expanded');
            }
        });
    });

    // Légende mobile repliable + fermeture au clic sur la carte
    if (legendMobileToggle && mapLegend) {
        legendMobileToggle.addEventListener('click', () => {
            const open = mapLegendWrap.classList.toggle('legend-open');
            legendMobileToggle.setAttribute('aria-expanded', String(open));
        });
    }

    map.on('click', () => {
        if (mapLegendWrap && mapLegendWrap.classList.contains('legend-open')) {
            mapLegendWrap.classList.remove('legend-open');
            if (legendMobileToggle) legendMobileToggle.setAttribute('aria-expanded', 'false');
        }
        if (isMobileLayout() && mobileSheetSnap === 'expanded') {
            setMobileSheetSnap('half');
        }
    });

    // --- TIROIR FILTRES REPLIABLE & PASTILLES ACTIVES ---

    function setFiltersOpen(open) {
        isFiltersOpen = Boolean(open);
        if (filtersDrawer) filtersDrawer.style.display = isFiltersOpen ? '' : 'none';
        if (filtersToggleBtn) {
            filtersToggleBtn.classList.toggle('active', isFiltersOpen);
            filtersToggleBtn.setAttribute('aria-expanded', String(isFiltersOpen));
        }
        if (filtersChevron) filtersChevron.textContent = isFiltersOpen ? '▴' : '▾';
        if (isFiltersOpen && isMobileLayout() && mobileSheetSnap !== 'expanded') {
            setMobileSheetSnap('expanded');
        }
    }

    if (filtersToggleBtn) {
        filtersToggleBtn.addEventListener('click', () => setFiltersOpen(!isFiltersOpen));
    }

    function getLocalTodayIso() {
        const now = new Date();
        const y = now.getFullYear();
        const m = String(now.getMonth() + 1).padStart(2, '0');
        const d = String(now.getDate()).padStart(2, '0');
        return `${y}-${m}-${d}`;
    }

    function formatWeekendDayLabel(isoDate) {
        if (!isoDate || isoDate.length < 10) return isoDate || '';
        const parts = isoDate.slice(0, 10).split('-').map(Number);
        if (parts.length !== 3 || parts.some(Number.isNaN)) return isoDate;
        const dt = new Date(Date.UTC(parts[0], parts[1] - 1, parts[2]));
        try {
            const txt = new Intl.DateTimeFormat(window.CURRENT_LANG || 'fr', {
                weekday: 'short',
                day: 'numeric',
                month: 'short',
                timeZone: 'UTC'
            }).format(dt);
            return txt.charAt(0).toUpperCase() + txt.slice(1);
        } catch (_e) {
            return formatDateShort(isoDate);
        }
    }

    function formatMonthGroupLabel(isoDate) {
        if (!isoDate || isoDate.length < 7) return '';
        const parts = isoDate.slice(0, 10).split('-').map(Number);
        const dt = new Date(Date.UTC(parts[0], parts[1] - 1, 1));
        try {
            const txt = new Intl.DateTimeFormat(window.CURRENT_LANG || 'fr', {
                month: 'long',
                year: 'numeric',
                timeZone: 'UTC'
            }).format(dt);
            return txt.charAt(0).toUpperCase() + txt.slice(1);
        } catch (_e) {
            return isoDate.slice(0, 7);
        }
    }

    function populateWeekendSelect() {
        if (!weekendSelect) return;
        const prev = selectedWeekend || weekendSelect.value || '';
        weekendSelect.innerHTML = '';

        const placeholder = document.createElement('option');
        placeholder.value = '';
        placeholder.textContent = i18n.t('filter_weekend_placeholder');
        weekendSelect.appendChild(placeholder);

        const groups = new Map();
        availableWeekends.forEach(wk => {
            if (!wk || !wk.depart || !wk.return) return;
            const ym = wk.depart.slice(0, 7);
            if (!groups.has(ym)) groups.set(ym, []);
            groups.get(ym).push(wk);
        });

        groups.forEach((items) => {
            const og = document.createElement('optgroup');
            og.label = formatMonthGroupLabel(items[0].depart);
            items.forEach(wk => {
                const opt = document.createElement('option');
                opt.value = wk.depart;
                opt.textContent = `${formatWeekendDayLabel(wk.depart)} → ${formatWeekendDayLabel(wk.return)}`;
                og.appendChild(opt);
            });
            weekendSelect.appendChild(og);
        });

        weekendSelect.value = availableWeekends.some(w => w.depart === prev) ? prev : '';
    }

    function syncDateBoundsUI(minD, maxD) {
        if (minD) feedMinDate = minD;
        if (maxD) feedMaxDate = maxD;
        const todayIso = getLocalTodayIso();
        pickerMinDate = feedMinDate;
        if (feedMinDate && feedMaxDate && todayIso > feedMinDate) {
            pickerMinDate = todayIso <= feedMaxDate ? todayIso : feedMaxDate;
        }
        if (dateInput) {
            if (pickerMinDate) dateInput.min = pickerMinDate;
            if (feedMaxDate) dateInput.max = feedMaxDate;
        }
        if (dateValidityEl && feedMaxDate) {
            dateValidityEl.textContent = i18n.t('features_valid_until', { date: formatDateNumeric(feedMaxDate) });
        }
        if (weekendToggle) {
            const hasWeekend = availableWeekends.length > 0;
            weekendToggle.disabled = !hasWeekend;
        }
        populateWeekendSelect();
    }

    function isOperatorExcludedInCurrentMode(opId) {
        if (!opId || currentMode !== 'meeting') return false;
        return Boolean(getOperatorInfo(opId).exclude_from_meeting_point);
    }

    function getSelectedOperatorsParam() {
        const ordered = availableOperators.filter(op => selectedOperators.has(op) && !isOperatorExcludedInCurrentMode(op));
        selectedOperators.forEach(op => {
            if (!ordered.includes(op) && !isOperatorExcludedInCurrentMode(op)) ordered.push(op);
        });
        return ordered.join(',');
    }

    function buildFilterQueryParams() {
        const qs = new URLSearchParams();
        if (weekendMode && selectedWeekend) {
            qs.set('weekend', selectedWeekend);
        } else if (selectedDate) {
            qs.set('date', selectedDate);
        }
        if (roundtripOnly && !weekendMode) {
            qs.set('roundtrip', '1');
        }
        if (selectedOperators.size > 0) {
            const opParam = getSelectedOperatorsParam();
            if (opParam) qs.set('operators', opParam);
        }
        return qs;
    }

    function renderOperatorBadgesHTML(opIds) {
        if (!Array.isArray(opIds) || !opIds.length || availableOperators.length < 2) return '';
        return opIds.map(opId => {
            const info = getOperatorInfo(opId);
            const st = getOperatorBadgeStyle(opId);
            return `<span class="op-badge" style="background:${escapeHTML(st.bg)};color:${escapeHTML(st.text)};">${escapeHTML(info.name)}</span>`;
        }).join('');
    }

    function getCurrentOriginOperatorsSet() {
        if (currentMode === 'direct' && isoOrigins.length > 0) {
            if (currentSubTab === 'lines') {
                const s = new Set();
                activeLines.forEach(r => { if (r.operator) s.add(r.operator); });
                return s;
            }
            if (isoAvailableOperators.length > 0) {
                return new Set(isoAvailableOperators);
            }
            const s = new Set();
            isoDestinations.forEach(d => (d.operators || []).forEach(op => s.add(op)));
            return s;
        }
        if (currentMode === 'meeting' && meetingData) {
            if (Array.isArray(meetingData.available_operators)) {
                return new Set(meetingData.available_operators);
            }
            const s = new Set();
            (meetingData.meetings || []).forEach(m => {
                (m.operators_a || []).forEach(op => s.add(op));
                (m.operators_b || []).forEach(op => s.add(op));
            });
            return s;
        }
        return null;
    }

    function renderOperatorFilterPills() {
        if (!operatorFilterGroup || !operatorFilterPills) return;
        const opsOrdered = [];
        const addOp = (op) => {
            if (op && !isOperatorExcludedInCurrentMode(op) && !opsOrdered.includes(op)) opsOrdered.push(op);
        };
        globalActiveOperators.forEach(addOp);
        isoAvailableOperators.forEach(addOp);
        activeLines.forEach(r => { if (r.operator) addOp(r.operator); });
        if (meetingData && Array.isArray(meetingData.available_operators)) {
            meetingData.available_operators.forEach(addOp);
        }
        availableOperators = opsOrdered;

        if (availableOperators.length < 2) {
            selectedOperators.clear();
            operatorFilterGroup.style.display = 'none';
            operatorFilterPills.innerHTML = '';
            return;
        }

        // Retire tout opérateur inconnu de la sélection et normalise si tous sont cochés
        Array.from(selectedOperators).forEach(opId => {
            if (!availableOperators.includes(opId)) selectedOperators.delete(opId);
        });
        if (selectedOperators.size >= availableOperators.length) {
            selectedOperators.clear();
        }

        const isAllSelected = selectedOperators.size === 0;
        if (operatorReadout) {
            operatorReadout.textContent = isAllSelected
                ? i18n.t('filter_all_operators')
                : availableOperators
                    .filter(id => selectedOperators.has(id))
                    .map(id => getOperatorInfo(id).name)
                    .join(', ');
        }
        const currentOriginOps = getCurrentOriginOperatorsSet();

        const checkSvg = '<svg class="op-checkbox-icon" viewBox="0 0 12 12" fill="none" aria-hidden="true"><path d="M2.5 6.2L4.9 8.6L9.5 3.6" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/></svg>';

        const items = [
            `
            <label class="op-checkbox-pill ${isAllSelected ? 'is-checked' : ''}">
                <input type="checkbox" class="op-checkbox-input" data-op="all" ${isAllSelected ? 'checked' : ''} />
                <span class="op-checkbox-box" aria-hidden="true">${checkSvg}</span>
                <span>${escapeHTML(i18n.t('filter_all_operators'))}</span>
            </label>
            `
        ];
        availableOperators.forEach(opId => {
            const info = getOperatorInfo(opId);
            const isChecked = isAllSelected || selectedOperators.has(opId);
            const isUnavailable = currentOriginOps !== null && !currentOriginOps.has(opId);
            items.push(`
                <label class="op-checkbox-pill ${isChecked ? 'is-checked' : ''}${isUnavailable ? ' is-unavailable' : ''}">
                    <input type="checkbox" class="op-checkbox-input" data-op="${escapeHTML(opId)}" ${isChecked ? 'checked' : ''} />
                    <span class="op-checkbox-box" aria-hidden="true">${checkSvg}</span>
                    <span>${escapeHTML(info.name)}</span>
                </label>
            `);
        });
        operatorFilterPills.innerHTML = items.join('');
        operatorFilterGroup.style.display = '';

        operatorFilterPills.querySelectorAll('.op-checkbox-input').forEach(input => {
            input.addEventListener('change', () => {
                const opVal = input.dataset.op;
                if (opVal === 'all') {
                    if (selectedOperators.size === 0) {
                        input.checked = true;
                        return;
                    }
                    selectedOperators.clear();
                } else if (selectedOperators.size === 0) {
                    // Passage depuis "Tous" : décocher un opérateur conserve uniquement tous les autres
                    if (!input.checked) {
                        availableOperators.forEach(id => {
                            if (id !== opVal) selectedOperators.add(id);
                        });
                    }
                } else if (input.checked) {
                    selectedOperators.add(opVal);
                    if (availableOperators.every(id => selectedOperators.has(id))) {
                        selectedOperators.clear();
                    }
                } else {
                    selectedOperators.delete(opVal);
                    // Évite un état vide (0 opérateur coché) en revenant à "Tous"
                    if (selectedOperators.size === 0) {
                        selectedOperators.clear();
                    }
                }
                renderOperatorFilterPills();
                renderActiveFilterChips();
                const hasLoadedData = (currentMode === 'direct' && isoOrigins.length > 0) ||
                    (currentMode === 'meeting' && meetingOriginA && meetingOriginB);
                if (hasLoadedData) {
                    triggerServerRefetch();
                }
            });
        });
    }

    function renderActiveFilterChips() {
        const chips = [];
        const isLinesTab = currentMode === 'direct' && currentSubTab === 'lines';

        if (!isLinesTab && maxHoursFilter > 0) {
            chips.push({ key: 'max_h', label: `< ${maxHoursFilter}h` });
        }
        if (!isLinesTab && weekendMode && selectedWeekend) {
            const wkLabel = selectedWeekendReturn
                ? `${i18n.t('filter_when_weekend')} · ${formatDateShort(selectedWeekend)} → ${formatDateShort(selectedWeekendReturn)}`
                : `${i18n.t('filter_when_weekend')} · ${formatDateShort(selectedWeekend)}`;
            chips.push({ key: 'weekend', label: wkLabel });
        } else if (!isLinesTab && selectedDate) {
            chips.push({ key: 'date', label: formatDateShort(selectedDate) });
        }
        if (!isLinesTab && roundtripOnly && !weekendMode) {
            chips.push({ key: 'roundtrip', label: i18n.t('filter_return_title') });
        }
        if (selectedOperators.size > 0) {
            availableOperators.forEach(opId => {
                if (selectedOperators.has(opId)) {
                    chips.push({ key: 'op', opId, label: getOperatorInfo(opId).name });
                }
            });
        }

        if (filtersActiveBadge) {
            filtersActiveBadge.textContent = String(chips.length);
            filtersActiveBadge.style.display = chips.length > 0 ? 'inline-flex' : 'none';
        }

        if (!activeFilterChipsEl) return;
        if (!chips.length) {
            activeFilterChipsEl.innerHTML = '';
            activeFilterChipsEl.style.display = 'none';
            return;
        }

        activeFilterChipsEl.innerHTML = chips.map(ch => `
            <button type="button" class="active-filter-chip" data-clear-filter="${ch.key}"${ch.opId ? ` data-clear-op="${escapeHTML(ch.opId)}"` : ''}>
                <span>${escapeHTML(ch.label)}</span>
                <span aria-hidden="true">×</span>
            </button>
        `).join('');
        activeFilterChipsEl.style.display = 'flex';

        activeFilterChipsEl.querySelectorAll('[data-clear-filter]').forEach(btn => {
            btn.addEventListener('click', () => {
                const k = btn.dataset.clearFilter;
                if (k === 'max_h') {
                    setDurationFilter(0);
                } else if (k === 'weekend') {
                    whenMode = 'any';
                    selectedWeekend = '';
                    selectedWeekendReturn = '';
                    weekendMode = false;
                    syncFilterControlsUI();
                    triggerServerRefetch();
                } else if (k === 'date') {
                    whenMode = 'any';
                    selectedDate = '';
                    syncFilterControlsUI();
                    triggerServerRefetch();
                } else if (k === 'roundtrip') {
                    roundtripOnly = false;
                    syncFilterControlsUI();
                    triggerServerRefetch();
                } else if (k === 'op') {
                    const opId = btn.dataset.clearOp;
                    if (opId) selectedOperators.delete(opId);
                    else selectedOperators.clear();
                    renderOperatorFilterPills();
                    renderActiveFilterChips();
                    triggerServerRefetch();
                }
            });
        });
    }

    function syncFilterControlsUI(activeFilters = null) {
        if (activeFilters && activeFilters.weekend && activeFilters.weekend_depart) {
            selectedWeekend = activeFilters.weekend_depart;
            selectedWeekendReturn = activeFilters.weekend_return || selectedWeekendReturn;
        }
        weekendMode = whenMode === 'weekend' && Boolean(selectedWeekend);

        if (whenAnyBtn) {
            const isAny = whenMode === 'any';
            whenAnyBtn.classList.toggle('active', isAny);
            whenAnyBtn.setAttribute('aria-pressed', String(isAny));
        }
        if (weekendToggle) {
            const isWkTab = whenMode === 'weekend';
            weekendToggle.classList.toggle('active', isWkTab);
            weekendToggle.setAttribute('aria-pressed', String(isWkTab));
        }
        if (whenDateBtn) {
            const isDate = whenMode === 'date';
            whenDateBtn.classList.toggle('active', isDate);
            whenDateBtn.setAttribute('aria-pressed', String(isDate));
        }

        if (weekendSelectWrap) {
            weekendSelectWrap.style.display = whenMode === 'weekend' ? '' : 'none';
        }
        if (weekendSelect) {
            weekendSelect.value = whenMode === 'weekend' ? selectedWeekend : '';
        }
        if (weekendClearBtn) {
            weekendClearBtn.style.display = whenMode === 'weekend' && selectedWeekend ? '' : 'none';
        }
        if (specificDateWrap) {
            specificDateWrap.style.display = whenMode === 'date' ? '' : 'none';
        }
        if (dateValidityEl) {
            dateValidityEl.style.display = (whenMode === 'date' || whenMode === 'weekend') && feedMaxDate ? '' : 'none';
        }
        if (dateInput) dateInput.value = whenMode === 'date' ? selectedDate : '';
        if (dateClearBtn) dateClearBtn.style.display = whenMode === 'date' && selectedDate ? '' : 'none';

        if (roundtripToggle) {
            const rtOn = roundtripOnly || weekendMode;
            roundtripToggle.classList.toggle('active', rtOn);
            roundtripToggle.classList.toggle('is-included', weekendMode);
            roundtripToggle.disabled = weekendMode;
            roundtripToggle.setAttribute('aria-checked', String(rtOn));
        }
        if (roundtripDescEl) {
            roundtripDescEl.textContent = weekendMode
                ? i18n.t('filter_return_included_weekend')
                : i18n.t('filter_return_desc');
        }
        const isLinesTab = currentMode === 'direct' && currentSubTab === 'lines';
        if (durationFilterGroup) durationFilterGroup.style.display = isLinesTab ? 'none' : '';
        if (whenFilterGroup) whenFilterGroup.style.display = isLinesTab ? 'none' : '';
        if (returnFilterGroup) returnFilterGroup.style.display = isLinesTab ? 'none' : '';
        if (operatorFilterGroup) operatorFilterGroup.classList.toggle('features-filter-divider', !isLinesTab);
        if (filtersToggleBtn) {
            const showFilterToggle = !isLinesTab || availableOperators.length >= 2;
            filtersToggleBtn.style.display = showFilterToggle ? '' : 'none';
            if (!showFilterToggle && isFiltersOpen) setFiltersOpen(false);
        }
        renderActiveFilterChips();
    }

    // --- MULTI-VILLES DE DÉPART ---

    function renderOriginChips() {
        const showAddBtn = isoOrigins.length >= 1 && isoOrigins.length < MAX_ORIGINS;
        if (addOriginBtn) addOriginBtn.style.display = showAddBtn ? '' : 'none';

        if (isoOrigins.length < 2) {
            if (originChipsEl) {
                originChipsEl.innerHTML = '';
                originChipsEl.style.display = 'none';
            }
            if (isoOrigins.length === 1 && originCityInput) {
                originCityInput.value = isoOrigins[0].stop_name;
            }
            return;
        }

        if (originCityInput) originCityInput.value = isoOrigins[0].stop_name;
        if (originChipsEl) {
            originChipsEl.innerHTML = isoOrigins.map((o, idx) => {
                const col = idx === 0 && isDarkTheme() ? '#5b5eb8' : ORIGIN_COLORS[idx % ORIGIN_COLORS.length];
                return `
                    <span class="features-origin-chip">
                        <span class="features-origin-chip-num" style="background:${col};">${idx + 1}</span>
                        <span>${escapeHTML(o.stop_name)}</span>
                        <button type="button" class="features-origin-chip-rm" data-remove-origin="${escapeHTML(o.stop_id)}" aria-label="${escapeHTML(i18n.t('btn_close'))}">×</button>
                    </span>
                `;
            }).join('');
            originChipsEl.style.display = 'flex';
            originChipsEl.querySelectorAll('[data-remove-origin]').forEach(btn => {
                btn.addEventListener('click', () => {
                    const rmId = btn.dataset.removeOrigin;
                    const remaining = isoOrigins.filter(o => o.stop_id !== rmId);
                    if (remaining.length > 0) {
                        loadDirectForOrigins(remaining.map(o => o.stop_id), { userTriggered: true });
                    }
                });
            });
        }
    }

    if (addOriginBtn) {
        addOriginBtn.addEventListener('click', () => {
            if (!extraOriginWrap) return;
            const visible = extraOriginWrap.style.display !== 'none';
            extraOriginWrap.style.display = visible ? 'none' : '';
            if (!visible && extraOriginInput) {
                extraOriginInput.value = '';
                extraOriginInput.focus();
            }
        });
    }

    // --- RÉGIONS EUROPÉENNES NUTS-2 ---

    function getRegionStyle(feature) {
        const rid = feature && feature.properties ? feature.properties.id : null;
        const stat = rid ? activeRegionStats.get(rid) : null;
        if (!stat) {
            return {
                fillColor: 'transparent',
                fillOpacity: 0,
                color: '#94a3b8',
                weight: 0.45,
                opacity: 0.2,
                className: 'features-region-inactive'
            };
        }
        const band = getBandForMinutes(stat.minTime);
        return {
            fillColor: band.fill,
            fillOpacity: band.fillOpacity,
            color: band.line,
            weight: 0.95,
            opacity: 0.48,
            className: 'features-region-active'
        };
    }

    function syncRegionsLayer() {
        if (!regionsLayer) return;
        if (!isDetailOpen && showRegions && activeRegionStats.size > 0) {
            if (!map.hasLayer(regionsLayer)) regionsLayer.addTo(map);
            regionsLayer.setStyle(getRegionStyle);
            regionsLayer.eachLayer(layer => {
                const rid = layer.feature && layer.feature.properties ? layer.feature.properties.id : null;
                const isActive = Boolean(rid && activeRegionStats.has(rid));
                const el = layer.getElement && layer.getElement();
                if (el) {
                    el.classList.toggle('features-region-active', isActive);
                    el.classList.toggle('features-region-inactive', !isActive);
                }
            });
        } else if (map.hasLayer(regionsLayer)) {
            map.removeLayer(regionsLayer);
        }
    }

    function bindRegionFeature(feature, layer) {
        const props = feature.properties || {};
        const rid = props.id;
        const regionName = props.n || rid || '';

        layer.on('mouseover', (e) => {
            const stat = activeRegionStats.get(rid);
            if (!stat) return;
            const band = getBandForMinutes(stat.minTime);
            layer.setStyle({
                weight: 2,
                opacity: 0.88,
                fillOpacity: Math.min(0.45, band.fillOpacity + 0.14)
            });
            if (layer.bringToFront) layer.bringToFront();

            let tipHtml = `<strong>${escapeHTML(regionName)}</strong>`;
            if (stat.bestItem) {
                const extra = stat.count > 1 ? `, +${stat.count - 1}` : '';
                tipHtml += ` · ${escapeHTML(formatDuration(stat.minTime))} (${escapeHTML(stat.bestItem.stop_name)}${extra})`;
            } else if (stat.originName || getPrimaryOrigin()) {
                tipHtml += ` · ${escapeHTML(stat.originName || getPrimaryOrigin().stop_name)}`;
            }
            layer.bindTooltip(tipHtml, { sticky: true, direction: 'top', offset: [0, -8] }).openTooltip(e.latlng);
        });

        layer.on('mouseout', () => {
            if (regionsLayer) regionsLayer.resetStyle(layer);
            layer.closeTooltip();
            layer.unbindTooltip();
        });

        layer.on('click', () => {
            const stat = activeRegionStats.get(rid);
            if (!stat || !stat.bestItem) return;
            if (currentMode === 'direct') openDirectDetail(stat.bestItem);
            else openMeetingDetail(stat.bestItem);
        });
    }

    function ensureRegionsLoaded() {
        if (regionsGeoJSONPromise) return regionsGeoJSONPromise;
        regionsGeoJSONPromise = fetch('/static/europe_regions.geojson?v=2')
            .then(res => (res.ok ? res.json() : null))
            .then(gj => {
                if (!gj || !gj.features) return null;
                regionsLayer = L.geoJSON(gj, {
                    pane: 'regionsPane',
                    style: getRegionStyle,
                    onEachFeature: bindRegionFeature
                });
                syncRegionsLayer();
                return regionsLayer;
            })
            .catch(err => {
                console.warn('Impossible de charger les régions NUTS-2 :', err);
                return null;
            });
        return regionsGeoJSONPromise;
    }

    // --- COUCHE RÉSEAU ---

    function decodePolyline(encoded, prec = 10000) {
        const pts = [];
        let index = 0;
        let lat = 0;
        let lon = 0;
        const len = encoded.length;
        while (index < len) {
            let b;
            let shift = 0;
            let result = 0;
            do {
                b = encoded.charCodeAt(index++) - 63;
                result |= (b & 0x1f) << shift;
                shift += 5;
            } while (b >= 0x20 && index < len);
            lat += (result & 1) ? ~(result >> 1) : (result >> 1);

            shift = 0;
            result = 0;
            do {
                b = encoded.charCodeAt(index++) - 63;
                result |= (b & 0x1f) << shift;
                shift += 5;
            } while (b >= 0x20 && index < len);
            lon += (result & 1) ? ~(result >> 1) : (result >> 1);

            pts.push([lat / prec, lon / prec]);
        }
        return pts;
    }

    function parseNetworkEdges(rawEdges) {
        if (!Array.isArray(rawEdges) || !rawEdges.length) return [];
        const out = new Array(rawEdges.length);
        for (let i = 0; i < rawEdges.length; i++) {
            const e = rawEdges[i];
            let pts = null;
            if (typeof e[5] === 'string' && e[5].length > 0) {
                const decoded = decodePolyline(e[5], 10000);
                if (decoded.length >= 2) pts = decoded;
            }
            if (!pts) {
                pts = [[e[0], e[1]], [e[2], e[3]]];
            }
            out[i] = { dur: e[4], pts };
        }
        return out;
    }

    function renderNetworkLayer(filteredItems) {
        networkLayer.clearLayers();
        if (!showNetwork) return;

        if (currentMode === 'direct') {
            if (!isoEdges.length) return;
            const maxMin = maxHoursFilter > 0 ? maxHoursFilter * 60 : Infinity;
            const isDimmed = Boolean(localFilterText);
            const buckets = { bmax: [], b10: [], b6: [], b3: [] };

            for (let i = 0; i < isoEdges.length; i++) {
                const e = isoEdges[i];
                const timeMin = e.dur;
                if (maxMin < Infinity && (timeMin === null || timeMin > maxMin)) continue;
                const band = getBandForMinutes(timeMin);
                buckets[band.id].push(e.pts);
            }

            const orderedBands = [ISO_BANDS[3], ISO_BANDS[2], ISO_BANDS[1], ISO_BANDS[0]];
            const dark = isDarkTheme();
            const casingOpacity = isDimmed ? 0.2 : (dark ? 0.85 : 0.78);
            const coreOpacity = isDimmed ? 0.25 : 0.92;

            orderedBands.forEach(band => {
                const segs = buckets[band.id];
                if (!segs.length) return;
                L.polyline(segs, {
                    renderer: networkRenderer,
                    pane: 'networkPane',
                    color: getMapCasingColor(),
                    weight: band.weight + 2.0,
                    opacity: casingOpacity,
                    smoothFactor: 0.75,
                    lineCap: 'round',
                    lineJoin: 'round',
                    interactive: false
                }).addTo(networkLayer);
            });

            orderedBands.forEach(band => {
                const segs = buckets[band.id];
                if (!segs.length) return;
                L.polyline(segs, {
                    renderer: networkRenderer,
                    pane: 'networkPane',
                    color: band.line,
                    weight: band.weight,
                    opacity: coreOpacity,
                    smoothFactor: 0.75,
                    lineCap: 'round',
                    lineJoin: 'round',
                    interactive: false
                }).addTo(networkLayer);
            });
        } else if (meetingData && filteredItems && filteredItems.length) {
            const edgesA = parseNetworkEdges(meetingData.edges_a || []);
            const edgesB = parseNetworkEdges(meetingData.edges_b || []);
            const segsA = edgesA.map(e => e.pts);
            const segsB = edgesB.map(e => e.pts);
            const casing = getMapCasingColor();
            const isDimmed = Boolean(localFilterText);
            const casingOpacity = isDimmed ? 0.2 : 0.72;
            const coreOpacity = isDimmed ? 0.25 : 0.85;
            if (segsA.length) {
                L.polyline(segsA, {
                    renderer: networkRenderer,
                    pane: 'networkPane',
                    color: casing,
                    weight: 4.0,
                    opacity: casingOpacity,
                    smoothFactor: 0.75,
                    lineCap: 'round',
                    lineJoin: 'round',
                    interactive: false
                }).addTo(networkLayer);
            }
            if (segsB.length) {
                L.polyline(segsB, {
                    renderer: networkRenderer,
                    pane: 'networkPane',
                    color: casing,
                    weight: 4.0,
                    opacity: casingOpacity,
                    smoothFactor: 0.75,
                    lineCap: 'round',
                    lineJoin: 'round',
                    interactive: false
                }).addTo(networkLayer);
            }
            if (segsA.length) {
                L.polyline(segsA, {
                    renderer: networkRenderer,
                    pane: 'networkPane',
                    color: COLOR_CITY_A,
                    weight: 2.1,
                    opacity: coreOpacity,
                    smoothFactor: 0.75,
                    lineCap: 'round',
                    lineJoin: 'round',
                    interactive: false
                }).addTo(networkLayer);
            }
            if (segsB.length) {
                L.polyline(segsB, {
                    renderer: networkRenderer,
                    pane: 'networkPane',
                    color: COLOR_CITY_B,
                    weight: 2.1,
                    opacity: coreOpacity,
                    smoothFactor: 0.75,
                    lineCap: 'round',
                    lineJoin: 'round',
                    interactive: false
                }).addTo(networkLayer);
            }
        }
    }

    if (toggleRegionsBtn) {
        toggleRegionsBtn.addEventListener('click', () => {
            showRegions = !showRegions;
            toggleRegionsBtn.classList.toggle('active', showRegions);
            toggleRegionsBtn.setAttribute('aria-pressed', String(showRegions));
            syncRegionsLayer();
        });
    }

    if (toggleNetworkBtn) {
        toggleNetworkBtn.addEventListener('click', () => {
            showNetwork = !showNetwork;
            toggleNetworkBtn.classList.toggle('active', showNetwork);
            toggleNetworkBtn.setAttribute('aria-pressed', String(showNetwork));
            renderNetworkLayer(lastRenderedItems);
        });
    }

    // --- ÉTIQUETTES NON SUPERPOSÉES ---

    function renderCallouts(items, mode) {
        calloutsLayer.clearLayers();
        if (!items || !items.length || isDetailOpen) return;

        const mapSize = map.getSize();
        const isDesktop = !isMobileLayout();
        const leftBound = isDesktop && !isPanelCollapsed ? 415 : 10;
        const rightBound = mapSize.x - 16;
        const topBound = isDesktop ? 16 : 62;
        let bottomBound;
        if (isDesktop) {
            bottomBound = mapSize.y - 76;
        } else if (isPanelCollapsed) {
            bottomBound = mapSize.y - getMobileNavHeight() - 86;
        } else {
            const panelTop = unifiedPanel ? unifiedPanel.getBoundingClientRect().top : Math.round(mapSize.y * 0.46);
            bottomBound = Math.max(topBound + 48, Math.round(panelTop) - 10);
        }

        const occupied = [];
        if (!isDesktop) {
            // Réserver les contrôles haut-gauche (zoom) et haut-droite (Légende)
            occupied.push({ x1: 0, y1: 0, x2: 64, y2: 108 });
            occupied.push({ x1: mapSize.x - 148, y1: 0, x2: mapSize.x, y2: 64 });
        }
        const reserveOrigin = (origin) => {
            if (!origin || !isValidCoord(origin.stop_lat, origin.stop_lon)) return;
            const p = map.latLngToContainerPoint([origin.stop_lat, origin.stop_lon]);
            occupied.push({ x1: p.x - 45, y1: p.y - 36, x2: p.x + 45, y2: p.y + 22 });
        };

        if (mode === 'direct') {
            isoOrigins.forEach(reserveOrigin);
        } else if (meetingData) {
            reserveOrigin(meetingData.origin_a);
            reserveOrigin(meetingData.origin_b);
        }

        const prioritized = [...items].sort((a, b) => {
            const majorA = MAJOR_LABEL_IDS.has(a.stop_id) ? 0 : 1;
            const majorB = MAJOR_LABEL_IDS.has(b.stop_id) ? 0 : 1;
            if (majorA !== majorB) return majorA - majorB;
            const durA = mode === 'meeting' ? (a.max_duration ?? 9999) : (a.duration_min ?? 9999);
            const durB = mode === 'meeting' ? (b.max_duration ?? 9999) : (b.duration_min ?? 9999);
            return durA - durB;
        });

        const maxLabels = isDesktop ? 14 : 6;
        let placed = 0;

        for (const item of prioritized) {
            if (placed >= maxLabels) break;
            if (!isValidCoord(item.stop_lat, item.stop_lon)) continue;
            const p = map.latLngToContainerPoint([item.stop_lat, item.stop_lon]);
            if (p.x < leftBound + 45 || p.x > rightBound - 45 || p.y < topBound + 34 || p.y > bottomBound - 12) {
                continue;
            }

            const estWidth = Math.max(76, Math.min(138, item.stop_name.length * 7.2 + 26));
            const estHeight = mode === 'meeting' ? 44 : 40;
            const box = {
                x1: p.x - estWidth / 2 - 6,
                y1: p.y - estHeight - 10,
                x2: p.x + estWidth / 2 + 6,
                y2: p.y + 4
            };

            const collides = occupied.some(o => !(box.x2 < o.x1 || box.x1 > o.x2 || box.y2 < o.y1 || box.y1 > o.y2));
            if (collides) continue;

            occupied.push(box);
            placed++;

            const el = document.createElement('div');
            el.className = 'features-callout';
            if (mode === 'direct') {
                const band = getBandForMinutes(item.duration_min);
                el.innerHTML = `<span class="features-callout-city">${escapeHTML(item.stop_name)}</span><span class="features-callout-time" style="color:${band.color};">${escapeHTML(formatDuration(item.duration_min))}</span>`;
            } else {
                el.innerHTML = `<span class="features-callout-city">${escapeHTML(item.stop_name)}</span><span class="features-callout-time">A ${escapeHTML(formatDuration(item.duration_a))} · B ${escapeHTML(formatDuration(item.duration_b))}</span>`;
            }

            const icon = L.divIcon({
                html: el,
                className: 'features-callout-wrapper',
                iconSize: [0, 0],
                iconAnchor: [0, 0]
            });

            const m = L.marker([item.stop_lat, item.stop_lon], {
                icon,
                pane: 'calloutPane',
                interactive: true
            });
            m.on('click', () => {
                if (mode === 'direct') openDirectDetail(item);
                else openMeetingDetail(item);
            });
            m.addTo(calloutsLayer);
        }
    }

    map.on('moveend zoomend', () => {
        if (lastRenderedItems.length && !isDetailOpen) {
            renderCallouts(lastRenderedItems, currentMode);
        }
    });

    // --- ÉVÉNEMENTS DE FILTRES ---

    function triggerServerRefetch() {
        syncUrlState(true);
        if (currentMode === 'direct' && isoOrigins.length > 0) {
            loadDirectForOrigins(isoOrigins.map(o => o.stop_id), { shouldFit: false, userTriggered: true });
        } else if (currentMode === 'meeting' && meetingOriginA && meetingOriginB) {
            loadMeetingPoint({ shouldFit: false, userTriggered: true });
        }
    }

    if (whenAnyBtn) {
        whenAnyBtn.addEventListener('click', () => {
            const neededRefetch = weekendMode || Boolean(selectedDate);
            whenMode = 'any';
            selectedWeekend = '';
            selectedWeekendReturn = '';
            weekendMode = false;
            selectedDate = '';
            syncFilterControlsUI();
            if (neededRefetch) triggerServerRefetch();
        });
    }

    if (weekendToggle) {
        weekendToggle.addEventListener('click', () => {
            if (weekendToggle.disabled) return;
            const neededRefetch = Boolean(selectedDate);
            whenMode = 'weekend';
            selectedDate = '';
            syncFilterControlsUI();
            if (weekendSelect) weekendSelect.focus();
            if (neededRefetch) triggerServerRefetch();
        });
    }

    if (weekendSelect) {
        weekendSelect.addEventListener('change', () => {
            const val = (weekendSelect.value || '').trim();
            const match = availableWeekends.find(w => w.depart === val);
            selectedWeekend = match ? match.depart : '';
            selectedWeekendReturn = match ? match.return : '';
            whenMode = 'weekend';
            selectedDate = '';
            syncFilterControlsUI();
            triggerServerRefetch();
        });
    }

    if (weekendClearBtn) {
        weekendClearBtn.addEventListener('click', () => {
            whenMode = 'any';
            selectedWeekend = '';
            selectedWeekendReturn = '';
            weekendMode = false;
            syncFilterControlsUI();
            triggerServerRefetch();
        });
    }

    if (whenDateBtn) {
        whenDateBtn.addEventListener('click', () => {
            const neededRefetch = weekendMode;
            whenMode = 'date';
            selectedWeekend = '';
            selectedWeekendReturn = '';
            weekendMode = false;
            syncFilterControlsUI();
            if (dateInput) dateInput.focus();
            if (neededRefetch) triggerServerRefetch();
        });
    }

    if (dateInput) {
        dateInput.addEventListener('change', () => {
            const val = (dateInput.value || '').trim();
            const minBound = pickerMinDate || feedMinDate;
            if (val && minBound && val < minBound) {
                dateInput.value = minBound;
                selectedDate = minBound;
                showToast(i18n.t('features_date_out_of_range', { min: formatDateNumeric(minBound), max: formatDateNumeric(feedMaxDate) }), 'warning');
            } else if (val && feedMaxDate && val > feedMaxDate) {
                dateInput.value = feedMaxDate;
                selectedDate = feedMaxDate;
                showToast(i18n.t('features_date_out_of_range', { min: formatDateNumeric(minBound), max: formatDateNumeric(feedMaxDate) }), 'warning');
            } else {
                selectedDate = val;
            }
            whenMode = 'date';
            weekendMode = false;
            syncFilterControlsUI();
            triggerServerRefetch();
        });
    }

    if (dateClearBtn) {
        dateClearBtn.addEventListener('click', () => {
            whenMode = 'any';
            weekendMode = false;
            selectedDate = '';
            syncFilterControlsUI();
            triggerServerRefetch();
        });
    }

    if (roundtripToggle) {
        roundtripToggle.addEventListener('click', () => {
            if (weekendMode || roundtripToggle.disabled) return;
            roundtripOnly = !roundtripOnly;
            syncFilterControlsUI();
            triggerServerRefetch();
        });
    }

    function setDurationFilter(hours, triggerSync = true) {
        maxHoursFilter = hours;
        if (durationSlider) durationSlider.value = hours === 0 ? '24' : String(Math.min(24, hours));
        if (durationReadout) {
            durationReadout.textContent = hours === 0
                ? i18n.t('features_duration_all')
                : i18n.t('features_duration_up_to', { hours });
        }
        if (durationPills) {
            durationPills.querySelectorAll('.features-pill').forEach(p => {
                p.classList.toggle('active', Number(p.dataset.maxHours) === hours);
            });
        }
        renderActiveFilterChips();
        if (triggerSync) {
            refreshView(false);
            syncUrlState(true);
        }
    }

    if (durationPills) {
        durationPills.querySelectorAll('.features-pill').forEach(pill => {
            pill.addEventListener('click', () => setDurationFilter(Number(pill.dataset.maxHours)));
        });
    }

    if (durationSlider) {
        durationSlider.addEventListener('input', () => {
            const val = Number(durationSlider.value);
            setDurationFilter(val >= 24 ? 0 : val);
        });
    }

    if (localFilterInput) {
        localFilterInput.addEventListener('input', (e) => {
            localFilterText = e.target.value.toLowerCase().trim();
            refreshView(false);
        });
    }

    function renderSortPills() {
        const isLines = currentMode === 'direct' && currentSubTab === 'lines';
        if (sortBar) sortBar.style.display = isLines ? 'none' : '';
        if (isLines) return;

        const options = currentMode === 'direct'
            ? [
                { id: 'duration', label: i18n.t('features_sort_duration') },
                { id: 'frequency', label: i18n.t('features_sort_frequency') },
                { id: 'distance', label: i18n.t('features_sort_distance') },
                { id: 'alpha', label: i18n.t('features_sort_alpha') }
            ]
            : [
                { id: 'max', label: i18n.t('features_sort_max') },
                { id: 'total', label: i18n.t('features_sort_total') },
                { id: 'balance', label: i18n.t('features_sort_balance') },
                { id: 'alpha', label: i18n.t('features_sort_alpha') }
            ];

        if (!options.some(o => o.id === activeSort)) {
            activeSort = options[0].id;
        }

        sortPills.innerHTML = options.map(opt =>
            `<button type="button" class="features-sort-btn ${activeSort === opt.id ? 'active' : ''}" data-sort="${opt.id}">${escapeHTML(opt.label)}</button>`
        ).join('');

        sortPills.querySelectorAll('.features-sort-btn').forEach(btn => {
            btn.addEventListener('click', () => {
                activeSort = btn.dataset.sort;
                renderSortPills();
                refreshView(false);
            });
        });
    }

    // --- SOUS-ONGLETS DESTINATIONS / LIGNES ---

    async function ensureLinesLoadedForPrimary() {
        const primary = getPrimaryOrigin();
        if (!primary) return [];
        if (activeLinesOriginId === primary.stop_id && linesCache.has(primary.stop_id)) {
            activeLines = linesCache.get(primary.stop_id);
            if (linesTabCount) linesTabCount.textContent = String(activeLines.length);
            return activeLines;
        }
        try {
            const res = await fetch(`/api/stop_info/${encodeURIComponent(primary.stop_id)}`);
            const data = await res.json();
            if (res.ok && Array.isArray(data.routes)) {
                linesCache.set(primary.stop_id, data.routes);
                activeLines = data.routes;
                activeLinesOriginId = primary.stop_id;
                if (linesTabCount) linesTabCount.textContent = String(activeLines.length);
                return activeLines;
            }
        } catch (err) {
            console.warn('Error loading lines:', err);
        }
        activeLines = [];
        if (linesTabCount) linesTabCount.textContent = '0';
        return [];
    }

    function switchSubTab(subtab, userTriggered = true) {
        if (currentMode !== 'direct') return;
        currentSubTab = subtab === 'lines' ? 'lines' : 'destinations';

        if (directSubTabs) {
            directSubTabs.querySelectorAll('.unified-subtab-btn').forEach(btn => {
                const isAct = btn.dataset.subtab === currentSubTab;
                btn.classList.toggle('active', isAct);
                btn.setAttribute('aria-selected', String(isAct));
            });
        }

        localFilterText = '';
        if (localFilterInput) {
            localFilterInput.value = '';
            localFilterInput.placeholder = currentSubTab === 'lines'
                ? i18n.t('filter_lines')
                : i18n.t('filter_cities');
        }

        renderOperatorFilterPills();
        syncFilterControlsUI();
        renderSortPills();

        if (currentSubTab === 'lines') {
            ensureLinesLoadedForPrimary().then(() => {
                renderOperatorFilterPills();
                syncFilterControlsUI();
                refreshView(false);
                if (userTriggered) syncUrlState(true);
            });
        } else {
            refreshView(false);
            if (userTriggered) syncUrlState(true);
        }
    }

    if (directSubTabs) {
        directSubTabs.querySelectorAll('.unified-subtab-btn').forEach(btn => {
            btn.addEventListener('click', () => switchSubTab(btn.dataset.subtab, true));
        });
    }

    // --- CHANGEMENT DE MODE (DÉPARTS DIRECTS / POINT DE RENCONTRE) ---

    function switchMode(mode, userTriggered = true) {
        if (currentMode === mode) return;
        currentMode = mode === 'meeting' ? 'meeting' : 'direct';

        modeTabs.querySelectorAll('.unified-mode-btn').forEach(btn => {
            const isAct = btn.dataset.mode === currentMode;
            btn.classList.toggle('active', isAct);
            btn.setAttribute('aria-selected', String(isAct));
        });

        directInputBlock.style.display = currentMode === 'direct' ? '' : 'none';
        meetingInputBlock.style.display = currentMode === 'meeting' ? '' : 'none';
        if (directSubTabs) directSubTabs.style.display = currentMode === 'direct' ? '' : 'none';
        if (changesBarEl) changesBarEl.style.display = 'none';
        if (noDirectRouteBanner) noDirectRouteBanner.style.display = 'none';

        localFilterText = '';
        if (localFilterInput) {
            localFilterInput.value = '';
            localFilterInput.placeholder = (currentMode === 'direct' && currentSubTab === 'lines')
                ? i18n.t('filter_lines')
                : i18n.t('filter_cities');
        }
        activeSort = currentMode === 'meeting' ? 'max' : 'duration';
        closeDetailPanel(false);
        clearMapAll();
        renderSortPills();
        updateShareButtonVisibility();

        if (currentMode === 'direct') {
            if (isoOrigins.length > 0) {
                unifiedToolbar.style.display = '';
                renderOriginChips();
                renderOperatorFilterPills();
                syncFilterControlsUI();
                renderChangesBar();
                refreshView(true);
            } else {
                unifiedToolbar.style.display = 'none';
                if (mapLegendWrap) mapLegendWrap.style.display = 'none';
                resultsBody.innerHTML = `<div class="panel-empty-state"><p>${escapeHTML(i18n.t('features_empty_isochrone'))}</p></div>`;
            }
        } else {
            if (meetingData) {
                unifiedToolbar.style.display = '';
                renderOperatorFilterPills();
                syncFilterControlsUI();
                refreshView(true);
            } else {
                renderOperatorFilterPills();
                syncFilterControlsUI();
                unifiedToolbar.style.display = 'none';
                if (mapLegendWrap) mapLegendWrap.style.display = 'none';
                resultsBody.innerHTML = `<div class="panel-empty-state"><p>${escapeHTML(i18n.t('features_empty_meeting'))}</p></div>`;
            }
        }
        if (userTriggered) syncUrlState(true);
    }

    modeTabs.querySelectorAll('.unified-mode-btn').forEach(btn => {
        btn.addEventListener('click', () => switchMode(btn.dataset.mode, true));
    });

    // --- AUTOCOMPLÉTION CLAVIER FACTORISÉE ---

    const acOpts = {
        emptyLabelFn: () => i18n.t('no_stop_found'),
        emptyStateProvider: () => {
            const recents = readRecentSearches();
            if (!recents.length) return null;
            return {
                label: i18n.t('recent_searches'),
                items: recents.slice(0, 5),
                isRecent: true,
                clearLabel: i18n.t('clear_recents'),
                onClear: () => clearRecentSearches()
            };
        }
    };

    bindStopAutocomplete(originCityInput, originSuggestions, (stop) => {
        if (extraOriginWrap) extraOriginWrap.style.display = 'none';
        if (noDirectRouteBanner) noDirectRouteBanner.style.display = 'none';
        if (isMobileLayout()) {
            originCityInput.blur();
            setMobileSheetSnap('half');
        }
        saveRecentSearch(stop.stop_id, stop.stop_name);
        loadDirectForOrigins([stop.stop_id], { userTriggered: true });
    }, acOpts);

    bindStopAutocomplete(extraOriginInput, extraOriginSuggestions, (stop) => {
        if (isoOrigins.some(o => o.stop_id === stop.stop_id)) {
            return;
        }
        if (isoOrigins.length >= MAX_ORIGINS) return;
        if (extraOriginWrap) extraOriginWrap.style.display = 'none';
        if (isMobileLayout()) {
            extraOriginInput.blur();
            setMobileSheetSnap('half');
        }
        loadDirectForOrigins([...isoOrigins.map(o => o.stop_id), stop.stop_id], { userTriggered: true });
    }, { ...acOpts, clearOnSelect: true });

    bindStopAutocomplete(meetingCityAInput, meetingSuggestionsA, (stop) => {
        meetingOriginA = stop;
        saveRecentSearch(stop.stop_id, stop.stop_name);
        if (meetingOriginA && meetingOriginB) {
            if (isMobileLayout()) {
                meetingCityAInput.blur();
                setMobileSheetSnap('half');
            }
            loadMeetingPoint({ userTriggered: true });
        }
    }, acOpts);

    bindStopAutocomplete(meetingCityBInput, meetingSuggestionsB, (stop) => {
        meetingOriginB = stop;
        saveRecentSearch(stop.stop_id, stop.stop_name);
        if (meetingOriginA && meetingOriginB) {
            if (isMobileLayout()) {
                meetingCityBInput.blur();
                setMobileSheetSnap('half');
            }
            loadMeetingPoint({ userTriggered: true });
        }
    }, acOpts);

    // --- NOUVELLES & SAISONNIÈRES ---

    function renderChangesBar() {
        if (!changesBarEl || currentMode !== 'direct') return;
        const ch = isoLineChanges;
        const newList = (ch && Array.isArray(ch.new)) ? ch.new : [];
        const seasList = (ch && Array.isArray(ch.seasonal)) ? ch.seasonal : [];
        const remList = (ch && Array.isArray(ch.removed)) ? ch.removed : [];
        const total = newList.length + seasList.length + remList.length;

        if (total === 0) {
            changesBarEl.innerHTML = '';
            changesBarEl.style.display = 'none';
            return;
        }

        const destById = new Map(isoDestinations.map(d => [d.stop_id, d]));
        let listHtml = '';
        if (isChangesExpanded) {
            const renderGroup = (arr, cls, label, clickable) => arr.slice(0, 18).map(item => {
                const range = (item.valid_from && item.valid_to)
                    ? `${formatDateShort(item.valid_from)} → ${formatDateShort(item.valid_to)}`
                    : '';
                const hasDest = clickable && destById.has(item.dest_stop_id);
                const opTag = (availableOperators.length >= 2 && item.operator)
                    ? renderOperatorBadgesHTML([item.operator])
                    : '';
                return `
                    <li class="linia-change-item ${hasDest ? 'clickable' : ''}" data-change-dest="${escapeHTML(item.dest_stop_id)}" data-change-op="${escapeHTML(item.operator || '')}">
                        <span class="linia-change-badge ${cls}">${escapeHTML(label)}</span>
                        ${opTag}
                        <span class="linia-change-dest">${escapeHTML(item.dest_name)}</span>
                        ${range ? `<span class="linia-change-dates">${escapeHTML(range)}</span>` : ''}
                    </li>
                `;
            }).join('');

            listHtml = `<ul class="linia-changes-list">
                ${renderGroup(newList, 'is-new', i18n.t('change_badge_new'), true)}
                ${renderGroup(seasList, 'is-seasonal', i18n.t('change_badge_seasonal'), true)}
                ${renderGroup(remList, 'is-removed', i18n.t('change_badge_removed'), false)}
            </ul>`;
        }

        changesBarEl.innerHTML = `
            <button type="button" class="linia-changes-toggle" id="changesToggleBtn" aria-expanded="${isChangesExpanded}">
                <span>${escapeHTML(i18n.t('line_changes_title', { count: total }))}</span>
                <span class="linia-changes-chevron" aria-hidden="true">${isChangesExpanded ? '▴' : '▾'}</span>
            </button>
            ${listHtml}
        `;
        changesBarEl.style.display = '';

        const btn = document.getElementById('changesToggleBtn');
        if (btn) {
            btn.addEventListener('click', () => {
                isChangesExpanded = !isChangesExpanded;
                renderChangesBar();
            });
        }
        changesBarEl.querySelectorAll('.linia-change-item.clickable').forEach(li => {
            li.addEventListener('click', () => {
                const dest = destById.get(li.dataset.changeDest);
                if (dest) openDirectDetail(dest, { activeOperator: li.dataset.changeOp || null });
            });
        });
    }

    // --- CHARGEMENT DES DONNÉES ---

    async function loadDirectForOrigins(stopIds, options = {}) {
        const { shouldFit = true, userTriggered = false, trackSearch = false, searchSource = 'search', autoOpenDestId = null, autoOpenTripId = null, notFoundRouteNames = null } = options;
        const cleanIds = stopIds.filter(Boolean).slice(0, MAX_ORIGINS);
        if (!cleanIds.length) return;
        if (fetchController) fetchController.abort();
        fetchController = new AbortController();
        showLoading(i18n.t('loading'));
        closeDetailPanel(false);
        linesLayer.clearLayers();
        previewLayer.clearLayers();

        try {
            const qs = buildFilterQueryParams();
            qs.set('stop_ids', cleanIds.join(','));
            const isoUrl = `/api/features/isochrone?${qs.toString()}`;
            const changesQs = new URLSearchParams({ stop_ids: cleanIds.join(',') });
            if (selectedOperators.size > 0) changesQs.set('operators', getSelectedOperatorsParam());
            const changesUrl = `/api/line_changes?${changesQs.toString()}`;
            const stopInfoUrl = `/api/stop_info/${encodeURIComponent(cleanIds[0])}`;

            const [isoRes, chRes, linesRes] = await Promise.all([
                fetch(isoUrl, { signal: fetchController.signal }),
                fetch(changesUrl, { signal: fetchController.signal }).catch(() => null),
                fetch(stopInfoUrl, { signal: fetchController.signal }).catch(() => null)
            ]);
            const data = await isoRes.json();
            if (!isoRes.ok) {
                showToast(data.error || i18n.t('stop_not_found'), 'error');
                return;
            }
            const chData = chRes && chRes.ok ? await chRes.json().catch(() => null) : null;
            const linesData = linesRes && linesRes.ok ? await linesRes.json().catch(() => null) : null;

            const serverAvailOps = Array.isArray(data.available_operators) ? data.available_operators : [];
            isoOrigins = Array.isArray(data.origins) && data.origins.length ? data.origins : (data.origin ? [data.origin] : []);
            isoAvailableOperators = serverAvailOps;
            isoDestinations = data.destinations || [];
            isoEdges = parseNetworkEdges(data.edges || []);
            isoLineChanges = chData;
            isChangesExpanded = false;

            if (linesData && Array.isArray(linesData.routes) && isoOrigins[0]) {
                linesCache.set(isoOrigins[0].stop_id, linesData.routes);
                activeLines = linesData.routes;
                activeLinesOriginId = isoOrigins[0].stop_id;
            } else {
                activeLines = [];
                activeLinesOriginId = null;
            }

            if (destTabCount) destTabCount.textContent = String(isoDestinations.length);
            if (linesTabCount) linesTabCount.textContent = String(getFilteredLines().length);

            // Multi-origines : l'onglet Lignes correspond à la ville principale uniquement ; on le masque si >= 2 origines
            if (directSubTabs) {
                if (isoOrigins.length > 1) {
                    directSubTabs.style.display = 'none';
                    if (currentSubTab === 'lines') currentSubTab = 'destinations';
                } else {
                    directSubTabs.style.display = '';
                }
            }

            syncDateBoundsUI(data.feed_min_date, data.feed_max_date);
            renderOriginChips();
            renderOperatorFilterPills();
            syncFilterControlsUI(data.active_filters);
            ensureRegionsLoaded();

            unifiedToolbar.style.display = '';
            renderSortPills();
            renderChangesBar();
            updateShareButtonVisibility();
            refreshView(shouldFit);

            if (userTriggered) syncUrlState(true);

            // Analytics RGPD (Umami) : suit uniquement les recherches actives (carte ou accueil), pas les chargements passifs SEO déjà comptés en page vue
            const originsKey = isoOrigins.map(o => o.stop_id).join(',');
            if ((userTriggered || trackSearch) && originsKey && originsKey !== lastTrackedOriginsKey && isoOrigins[0]) {
                lastTrackedOriginsKey = originsKey;
                trackEvent('city_search', {
                    city: isoOrigins[0].stop_name,
                    stop_id: isoOrigins[0].stop_id,
                    origins_count: isoOrigins.length,
                    destinations_count: isoDestinations.length,
                    lang: window.CURRENT_LANG || 'fr',
                    source: trackSearch ? searchSource : 'search'
                });
            }

            // Ouverture automatique demandée (page SEO /bus/A-vers-B ou URL partagée)
            if (autoOpenDestId) {
                const matchDest = isoDestinations.find(d => d.stop_id === autoOpenDestId);
                if (matchDest) {
                    if (noDirectRouteBanner) noDirectRouteBanner.style.display = 'none';
                    await openDirectDetail(matchDest, { userTriggered: false });
                } else if (notFoundRouteNames && noDirectRouteBanner) {
                    noDirectRouteBanner.textContent = i18n.t('no_direct_route_between', {
                        cityA: notFoundRouteNames.cityA,
                        cityB: notFoundRouteNames.cityB
                    });
                    noDirectRouteBanner.style.display = '';
                }
            } else if (autoOpenTripId) {
                const matchLine = activeLines.find(r => r.trip_id === autoOpenTripId);
                if (matchLine) {
                    await openLineDetail(matchLine, { userTriggered: false });
                }
            }
        } catch (err) {
            if (err.name !== 'AbortError') showToast(i18n.t('err_connection'), 'error');
        } finally {
            hideLoading();
        }
    }

    async function loadMeetingPoint(options = {}) {
        const { shouldFit = true, userTriggered = false, autoOpenMeetingId = null } = options;
        if (!meetingOriginA || !meetingOriginB) return;
        if (meetingOriginA.stop_id === meetingOriginB.stop_id) {
            showToast(i18n.t('features_no_meeting'), 'warning');
            return;
        }
        if (fetchController) fetchController.abort();
        fetchController = new AbortController();
        showLoading(i18n.t('loading'));
        closeDetailPanel(false);
        linesLayer.clearLayers();
        previewLayer.clearLayers();

        try {
            const qs = buildFilterQueryParams();
            qs.set('stop_a', meetingOriginA.stop_id);
            qs.set('stop_b', meetingOriginB.stop_id);
            const res = await fetch(`/api/features/meeting_point?${qs.toString()}`, { signal: fetchController.signal });
            const data = await res.json();
            if (!res.ok) {
                showToast(data.error || i18n.t('stop_not_found'), 'error');
                return;
            }
            meetingData = data;
            meetingOriginA = data.origin_a;
            meetingOriginB = data.origin_b;
            meetingCityAInput.value = data.origin_a.stop_name;
            meetingCityBInput.value = data.origin_b.stop_name;

            syncDateBoundsUI(data.feed_min_date, data.feed_max_date);
            ensureRegionsLoaded();

            if (data.direct_ab && meetingDirectNote) {
                const noteTxt = i18n.t('features_direct_ab_note', {
                    cityA: data.origin_a.stop_name,
                    cityB: data.origin_b.stop_name,
                    duration: formatDuration(data.direct_ab.duration_min)
                });
                meetingDirectNote.innerHTML = `<span>${escapeHTML(noteTxt)}</span><span class="direct-note-cta">${escapeHTML(i18n.t('view_direct_link'))} →</span>`;
                meetingDirectNote.style.display = 'flex';
            } else if (meetingDirectNote) {
                meetingDirectNote.style.display = 'none';
            }

            unifiedToolbar.style.display = '';
            renderOperatorFilterPills();
            syncFilterControlsUI();
            renderSortPills();
            updateShareButtonVisibility();
            refreshView(shouldFit);

            if (userTriggered) syncUrlState(true);

            const meetingKey = `${data.origin_a.stop_id}|${data.origin_b.stop_id}`;
            if (userTriggered && meetingKey !== lastTrackedMeetingKey) {
                lastTrackedMeetingKey = meetingKey;
                trackEvent('meeting_search', {
                    city_a: data.origin_a.stop_name,
                    city_b: data.origin_b.stop_name,
                    results_count: Array.isArray(data.meetings) ? data.meetings.length : 0,
                    lang: window.CURRENT_LANG || 'fr'
                });
            }

            if (autoOpenMeetingId && Array.isArray(data.meetings)) {
                const found = data.meetings.find(m => m.stop_id === autoOpenMeetingId);
                if (found) await openMeetingDetail(found, { userTriggered: false });
            }
        } catch (err) {
            if (err.name !== 'AbortError') showToast(i18n.t('err_connection'), 'error');
        } finally {
            hideLoading();
        }
    }

    // Clic sur le bandeau "A et B sont aussi reliées directement" → ouvre la fiche directe A → B
    if (meetingDirectNote) {
        meetingDirectNote.addEventListener('click', () => {
            if (!meetingData || !meetingData.direct_ab) return;
            const originAId = meetingData.origin_a.stop_id;
            const destBId = meetingData.origin_b.stop_id;
            switchMode('direct', false);
            currentSubTab = 'destinations';
            loadDirectForOrigins([originAId], { userTriggered: true, autoOpenDestId: destBId });
        });
    }

    // --- FILTRAGE, TRI & RENDU CARTE + LISTE ---

    function clearMapAll() {
        activeRegionStats.clear();
        syncRegionsLayer();
        networkLayer.clearLayers();
        pointsLayer.clearLayers();
        calloutsLayer.clearLayers();
        originsLayer.clearLayers();
        linesLayer.clearLayers();
        previewLayer.clearLayers();
        markerByStopId.clear();
        lastRenderedItems = [];
    }

    function getFilteredDirectDestinations() {
        const maxMin = maxHoursFilter > 0 ? maxHoursFilter * 60 : Infinity;
        const list = isoDestinations.filter(d => {
            if (maxMin < Infinity && (d.duration_min === null || d.duration_min > maxMin)) return false;
            if (selectedOperators.size > 0 && !(d.operators || []).some(op => selectedOperators.has(op))) return false;
            if (localFilterText && !(d.stop_name || '').toLowerCase().includes(localFilterText)) return false;
            return true;
        });

        list.sort((a, b) => {
            if (activeSort === 'frequency') {
                return (b.departures_per_week ?? 0) - (a.departures_per_week ?? 0) || (a.duration_min ?? 999999) - (b.duration_min ?? 999999);
            }
            if (activeSort === 'distance') {
                return (a.distance_km ?? 999999) - (b.distance_km ?? 999999) || a.stop_name.localeCompare(b.stop_name);
            }
            if (activeSort === 'alpha') {
                return a.stop_name.localeCompare(b.stop_name);
            }
            return (a.duration_min ?? 999999) - (b.duration_min ?? 999999) || a.stop_name.localeCompare(b.stop_name);
        });
        return list;
    }

    function getFilteredLines() {
        return activeLines.filter(r => {
            if (selectedOperators.size > 0 && !selectedOperators.has(r.operator)) return false;
            if (localFilterText) {
                const inName = (r.display_name || '').toLowerCase().includes(localFilterText);
                const inOrigin = (r.origin || '').toLowerCase().includes(localFilterText);
                const inTerminus = (r.terminus || '').toLowerCase().includes(localFilterText);
                const stopsPool = (r.all_stops && r.all_stops.length) ? r.all_stops : (r.downstream_stops || []);
                const inStops = stopsPool.some(s => s.toLowerCase().includes(localFilterText));
                if (!inName && !inOrigin && !inTerminus && !inStops) return false;
            }
            return true;
        });
    }

    function getFilteredMeetings() {
        if (!meetingData || !meetingData.meetings) return [];
        const maxMin = maxHoursFilter > 0 ? maxHoursFilter * 60 : Infinity;
        const list = meetingData.meetings.filter(m => {
            if (maxMin < Infinity && (m.max_duration === null || m.max_duration > maxMin)) return false;
            if (selectedOperators.size > 0) {
                const hasA = (m.operators_a || []).some(op => selectedOperators.has(op));
                const hasB = (m.operators_b || []).some(op => selectedOperators.has(op));
                if (!hasA || !hasB) return false;
            }
            if (localFilterText && !(m.stop_name || '').toLowerCase().includes(localFilterText)) return false;
            return true;
        });

        list.sort((a, b) => {
            if (activeSort === 'total') {
                return (a.total_duration ?? 999999) - (b.total_duration ?? 999999) || a.stop_name.localeCompare(b.stop_name);
            }
            if (activeSort === 'balance') {
                return (a.balance_diff ?? 999999) - (b.balance_diff ?? 999999) || (a.max_duration ?? 999999) - (b.max_duration ?? 999999);
            }
            if (activeSort === 'alpha') {
                return a.stop_name.localeCompare(b.stop_name);
            }
            return (a.max_duration ?? 999999) - (b.max_duration ?? 999999) || (a.total_duration ?? 999999) - (b.total_duration ?? 999999);
        });
        return list;
    }

    function updateLegend(items, durationGetter) {
        const counts = { b3: 0, b6: 0, b10: 0, bmax: 0 };
        items.forEach(item => {
            const b = getBandForMinutes(durationGetter(item));
            counts[b.id] += 1;
        });

        legendItemsEl.innerHTML = ISO_BANDS.map(band => `
            <span class="features-legend-item">
                <span class="features-legend-swatch" style="background:${band.color};"></span>
                <span>${escapeHTML(band.label)}</span>
                <span class="features-legend-count">(${counts[band.id]})</span>
            </span>
        `).join('');
        if (mapLegendWrap) {
            mapLegendWrap.style.display = (!isDetailOpen && items.length > 0) ? 'flex' : 'none';
        }
    }

    function addOriginMarker(origin, label, color, showNamePill = false) {
        if (!origin || !isValidCoord(origin.stop_lat, origin.stop_lon)) return;
        const wrap = document.createElement('div');
        wrap.className = 'features-origin-wrap';
        if (showNamePill) {
            const lbl = document.createElement('span');
            lbl.className = 'features-origin-name';
            lbl.textContent = origin.stop_name;
            wrap.appendChild(lbl);
        }
        const pin = document.createElement('div');
        pin.className = 'features-origin-pin';
        pin.style.borderColor = color;
        pin.textContent = label || '';
        if (label) {
            pin.style.background = color;
            pin.style.color = '#ffffff';
        }
        wrap.appendChild(pin);

        const icon = L.divIcon({
            html: wrap,
            className: 'features-origin-icon-wrapper',
            iconSize: [0, 0],
            iconAnchor: [0, 0]
        });
        L.marker([origin.stop_lat, origin.stop_lon], { icon, zIndexOffset: 1000 })
            .addTo(originsLayer);
    }

    function drawPreviewSegment(fromList, toStop, color) {
        previewLayer.clearLayers();
        if (!toStop || !isValidCoord(toStop.stop_lat, toStop.stop_lon)) return;
        const accent = (fromList && fromList[0] && fromList[0].color) || color || '#414283';
        L.circleMarker([toStop.stop_lat, toStop.stop_lon], {
            pane: 'selectedLinePane',
            radius: 13,
            color: accent,
            weight: 2.5,
            opacity: 0.85,
            fillColor: accent,
            fillOpacity: 0.16,
            interactive: false
        }).addTo(previewLayer);
        L.circleMarker([toStop.stop_lat, toStop.stop_lon], {
            pane: 'selectedLinePane',
            radius: 6.5,
            color: getMapCasingColor(),
            weight: 2.5,
            fillColor: accent,
            fillOpacity: 1,
            interactive: false
        }).addTo(previewLayer);
    }

    function refreshView(shouldFit = false) {
        networkLayer.clearLayers();
        pointsLayer.clearLayers();
        calloutsLayer.clearLayers();
        originsLayer.clearLayers();
        previewLayer.clearLayers();
        markerByStopId.clear();
        activeRegionStats.clear();

        if (currentMode === 'direct') {
            if (!isoOrigins.length) return;
            const filteredDests = getFilteredDirectDestinations();
            lastRenderedItems = filteredDests;
            if (destTabCount) destTabCount.textContent = String(filteredDests.length);
            resultsCountEl.textContent = i18n.t('features_dest_count', { count: filteredDests.length });
            updateLegend(filteredDests, d => d.duration_min);

            if (!localFilterText && (selectedOperators.size === 0 || filteredDests.length > 0)) {
                const activeOriginIds = new Set(
                    filteredDests.map(d => d.best_origin_id).filter(Boolean)
                );
                isoOrigins.forEach(orig => {
                    if (!orig.region_id) return;
                    if (selectedOperators.size === 0 || isoOrigins.length === 1 || activeOriginIds.has(orig.stop_id)) {
                        activeRegionStats.set(orig.region_id, {
                            minTime: 0,
                            bestItem: null,
                            count: 0,
                            originName: orig.stop_name
                        });
                    }
                });
            }
            filteredDests.forEach(d => {
                if (!d.region_id || d.duration_min === null) return;
                const prev = activeRegionStats.get(d.region_id);
                if (!prev) {
                    activeRegionStats.set(d.region_id, { minTime: d.duration_min, bestItem: d, count: 1 });
                } else {
                    prev.count += 1;
                    if (prev.bestItem === null || d.duration_min < prev.bestItem.duration_min) {
                        prev.bestItem = d;
                    }
                    if (d.duration_min < prev.minTime) {
                        prev.minTime = d.duration_min;
                    }
                }
            });
            syncRegionsLayer();
            renderNetworkLayer(filteredDests);

            isoOrigins.forEach((orig, idx) => {
                const col = ORIGIN_COLORS[idx % ORIGIN_COLORS.length];
                const lbl = isoOrigins.length > 1 ? String(idx + 1) : '';
                addOriginMarker(orig, lbl, col, true);
            });

            const bounds = L.latLngBounds();
            isoOrigins.forEach(orig => {
                if (isValidCoord(orig.stop_lat, orig.stop_lon)) bounds.extend([orig.stop_lat, orig.stop_lon]);
            });

            filteredDests.forEach(dest => {
                if (!isValidCoord(dest.stop_lat, dest.stop_lon)) return;
                const band = getBandForMinutes(dest.duration_min);
                const srcOrigin = getOriginById(dest.best_origin_id);
                const marker = L.circleMarker([dest.stop_lat, dest.stop_lon], {
                    renderer: pointsRenderer,
                    pane: 'pointsPane',
                    radius: 4.5,
                    fillColor: band.color,
                    color: getMarkerStrokeColor(),
                    weight: 1.6,
                    opacity: 0.98,
                    fillOpacity: 0.95
                });
                const freqTip = formatFrequencySummary(dest, i18n.t);
                const tip = `${escapeHTML(dest.stop_name)} · ${escapeHTML(formatDuration(dest.duration_min))}${freqTip ? ` · ${escapeHTML(freqTip)}` : ''}`;
                marker.bindTooltip(tip, { direction: 'top', offset: [0, -5] });
                marker.on('mouseover', () => {
                    marker.setStyle({ radius: 7.5, weight: 2.2 });
                    if (srcOrigin) drawPreviewSegment([{ ...srcOrigin, color: band.line }], dest, band.line);
                    L.DomUtil.addClass(map.getContainer(), 'pointer-cursor');
                });
                marker.on('mouseout', () => {
                    marker.setStyle({ radius: 4.5, weight: 1.6 });
                    previewLayer.clearLayers();
                    L.DomUtil.removeClass(map.getContainer(), 'pointer-cursor');
                });
                marker.on('click', () => openDirectDetail(dest));
                marker.addTo(pointsLayer);
                markerByStopId.set(dest.stop_id, marker);
                bounds.extend([dest.stop_lat, dest.stop_lon]);
            });

            if (linesTabCount) linesTabCount.textContent = String(getFilteredLines().length);
            if (currentSubTab === 'lines') {
                renderLinesList(getFilteredLines());
            } else {
                renderDestinationsList(filteredDests);
            }

            if (shouldFit && bounds.isValid()) {
                const pad = getFitPadding();
                map.fitBounds(bounds, {
                    paddingTopLeft: pad.paddingTopLeft,
                    paddingBottomRight: pad.paddingBottomRight,
                    maxZoom: 8,
                    animate: true,
                    duration: 0.8
                });
            } else {
                renderCallouts(filteredDests, 'direct');
            }
        } else {
            if (!meetingData) return;
            const filtered = getFilteredMeetings();
            lastRenderedItems = filtered;
            resultsCountEl.textContent = i18n.t('features_dest_count', { count: filtered.length });
            updateLegend(filtered, m => m.max_duration);

            filtered.forEach(m => {
                if (!m.region_id || m.max_duration === null) return;
                const prev = activeRegionStats.get(m.region_id);
                if (!prev) {
                    activeRegionStats.set(m.region_id, { minTime: m.max_duration, bestItem: m, count: 1 });
                } else {
                    prev.count += 1;
                    if (m.max_duration < prev.minTime) {
                        prev.minTime = m.max_duration;
                        prev.bestItem = m;
                    }
                }
            });
            syncRegionsLayer();
            renderNetworkLayer(filtered);

            addOriginMarker(meetingData.origin_a, 'A', COLOR_CITY_A, true);
            addOriginMarker(meetingData.origin_b, 'B', COLOR_CITY_B, true);

            const bounds = L.latLngBounds();
            [meetingData.origin_a, meetingData.origin_b].forEach(o => {
                if (isValidCoord(o.stop_lat, o.stop_lon)) bounds.extend([o.stop_lat, o.stop_lon]);
            });

            filtered.forEach(m => {
                if (!isValidCoord(m.stop_lat, m.stop_lon)) return;
                const band = getBandForMinutes(m.max_duration);
                const marker = L.circleMarker([m.stop_lat, m.stop_lon], {
                    renderer: pointsRenderer,
                    pane: 'pointsPane',
                    radius: 5.5,
                    fillColor: band.color,
                    color: getMarkerStrokeColor(),
                    weight: 1.8,
                    opacity: 0.98,
                    fillOpacity: 0.95
                });
                const tip = `${escapeHTML(m.stop_name)} · A: ${escapeHTML(formatDuration(m.duration_a))} · B: ${escapeHTML(formatDuration(m.duration_b))}`;
                marker.bindTooltip(tip, { direction: 'top', offset: [0, -5] });
                marker.on('mouseover', () => {
                    marker.setStyle({ radius: 8.5, weight: 2.2 });
                    drawPreviewSegment([
                        { ...meetingData.origin_a, color: COLOR_CITY_A },
                        { ...meetingData.origin_b, color: COLOR_CITY_B }
                    ], m, band.line);
                    L.DomUtil.addClass(map.getContainer(), 'pointer-cursor');
                });
                marker.on('mouseout', () => {
                    marker.setStyle({ radius: 5.5, weight: 1.8 });
                    previewLayer.clearLayers();
                    L.DomUtil.removeClass(map.getContainer(), 'pointer-cursor');
                });
                marker.on('click', () => openMeetingDetail(m));
                marker.addTo(pointsLayer);
                markerByStopId.set(m.stop_id, marker);
                bounds.extend([m.stop_lat, m.stop_lon]);
            });

            renderMeetingList(filtered);

            if (shouldFit && bounds.isValid()) {
                const pad = getFitPadding();
                map.fitBounds(bounds, {
                    paddingTopLeft: pad.paddingTopLeft,
                    paddingBottomRight: pad.paddingBottomRight,
                    maxZoom: 8,
                    animate: true,
                    duration: 0.8
                });
            } else {
                renderCallouts(filtered, 'meeting');
            }
        }
        updateReopenButtonLabel();
    }

    // --- RENDU DES LISTES (DESTINATIONS / LIGNES / POINT DE RENCONTRE) ---

    function renderDestinationsList(items) {
        if (!items.length) {
            resultsBody.innerHTML = `<div class="panel-empty-state"><p>${escapeHTML(i18n.t('no_search_result'))}</p></div>`;
            return;
        }

        const isMultiOrigin = isoOrigins.length > 1;
        let html = '<ul class="features-list">';
        items.forEach(dest => {
            const band = getBandForMinutes(dest.duration_min);
            const distTxt = dest.distance_km ? `${dest.distance_km} km` : '';
            const freqTxt = formatFrequencySummary(dest, i18n.t);
            const originTag = isMultiOrigin && dest.best_origin_name
                ? `<span class="features-row-origin">${escapeHTML(i18n.t('features_from_city', { city: dest.best_origin_name }))}</span>`
                : '';
            const seasonalTag = dest.is_seasonal && dest.valid_from && dest.valid_to
                ? `<span class="linia-change-badge is-seasonal">${escapeHTML(formatDateShort(dest.valid_from))}–${escapeHTML(formatDateShort(dest.valid_to))}</span>`
                : '';
            const opBadges = renderOperatorBadgesHTML(dest.operators);

            html += `
                <li class="features-row" data-stop-id="${escapeHTML(dest.stop_id)}">
                    <div class="features-row-top">
                        <span class="features-row-main">
                            <span class="features-row-name">${escapeHTML(dest.stop_name)}</span>
                        </span>
                        <span class="features-row-dur" style="color:${band.color};">${escapeHTML(formatDuration(dest.duration_min))}</span>
                    </div>
                    ${freqTxt ? `<div class="features-row-schedule">${escapeHTML(freqTxt)}</div>` : ''}
                    ${(opBadges || originTag || seasonalTag || distTxt) ? `<div class="features-row-meta"><span class="features-row-tags">${opBadges}${originTag}${seasonalTag}</span>${distTxt ? `<span class="features-row-dist">${escapeHTML(distTxt)}</span>` : ''}</div>` : ''}
                </li>
            `;
        });
        html += '</ul>';
        resultsBody.innerHTML = html;

        const byId = new Map(items.map(d => [d.stop_id, d]));
        resultsBody.querySelectorAll('.features-row').forEach(row => {
            const dest = byId.get(row.dataset.stopId);
            if (!dest) return;
            const band = getBandForMinutes(dest.duration_min);
            const srcOrigin = getOriginById(dest.best_origin_id);

            row.addEventListener('mouseenter', () => {
                const mk = markerByStopId.get(dest.stop_id);
                if (mk) {
                    mk.setStyle({ radius: 8, weight: 2 });
                    mk.openTooltip();
                }
                if (srcOrigin) drawPreviewSegment([{ ...srcOrigin, color: band.color }], dest, band.color);
            });
            row.addEventListener('mouseleave', () => {
                const mk = markerByStopId.get(dest.stop_id);
                if (mk) {
                    mk.setStyle({ radius: 4.5, weight: 1.6 });
                    mk.closeTooltip();
                }
                previewLayer.clearLayers();
            });
            row.addEventListener('click', () => openDirectDetail(dest));
        });
    }

    function renderLinesList(lines) {
        if (!lines.length) {
            resultsBody.innerHTML = `<div class="panel-empty-state"><p>${escapeHTML(i18n.t(activeLines.length ? 'no_search_result' : 'no_line'))}</p></div>`;
            return;
        }

        const primary = getPrimaryOrigin();
        const originLabel = primary ? primary.stop_name : '';

        let html = '<ul class="features-list">';
        lines.forEach(line => {
            const freqTxt = formatFrequencySummary(line, i18n.t);
            const allStops = Array.isArray(line.all_stops) && line.all_stops.length >= 2 ? line.all_stops : null;
            const lineOrigin = line.origin || (allStops ? allStops[0] : originLabel);
            const lineTerminus = line.terminus || (allStops ? allStops[allStops.length - 1] : '') || line.display_name || i18n.t('unnamed_line');
            const titleTxt = lineOrigin && lineTerminus && lineTerminus !== lineOrigin
                ? `${lineOrigin} → ${lineTerminus}`
                : (line.display_name || i18n.t('unnamed_line'));
            const intermediates = allStops
                ? allStops.slice(1, -1)
                : (line.downstream_stops || []).slice(0, -1);
            let viaTxt = '';
            if (intermediates.length > 0) {
                const preview = intermediates.slice(0, 4).join(', ');
                viaTxt = intermediates.length > 4 ? `via ${preview}…` : `via ${preview}`;
            }
            const totalStops = line.stops_count || (allStops ? allStops.length : (line.downstream_count || 1));
            const stopsLabel = i18n.t('stops_count', { count: totalStops });
            const lineOpBadge = line.operator ? renderOperatorBadgesHTML([line.operator]) : '';

            html += `
                <li class="features-row line-row" data-trip-id="${escapeHTML(line.trip_id)}">
                    <div class="features-row-top">
                        <span class="features-row-main">
                            <span class="features-row-name">${escapeHTML(titleTxt)}</span>
                        </span>
                        <span class="line-row-stops">${escapeHTML(stopsLabel)}</span>
                    </div>
                    ${freqTxt ? `<div class="features-row-schedule">${escapeHTML(freqTxt)}</div>` : ''}
                    ${viaTxt ? `<div class="line-row-via">${escapeHTML(viaTxt)}</div>` : ''}
                    ${lineOpBadge ? `<div class="line-row-meta">${lineOpBadge}</div>` : ''}
                </li>
            `;
        });
        html += '</ul>';
        resultsBody.innerHTML = html;

        const byTrip = new Map(lines.map(r => [r.trip_id, r]));
        resultsBody.querySelectorAll('.line-row').forEach(row => {
            const line = byTrip.get(row.dataset.tripId);
            if (!line) return;
            row.addEventListener('click', () => openLineDetail(line));
        });
    }

    function renderMeetingList(items) {
        if (!items.length) {
            resultsBody.innerHTML = `<div class="panel-empty-state"><p>${escapeHTML(i18n.t('features_no_meeting'))}</p></div>`;
            return;
        }

        let html = '<ul class="features-list">';
        items.forEach(m => {
            const band = getBandForMinutes(m.max_duration);
            html += `
                <li class="features-row" data-stop-id="${escapeHTML(m.stop_id)}" title="${escapeHTML(i18n.t('features_view_both_lines'))}">
                    <div class="features-row-top">
                        <span class="features-row-main">
                            <span class="features-row-name">${escapeHTML(m.stop_name)}</span>
                        </span>
                        <span class="features-row-dur" style="color:${band.color};">${escapeHTML(formatDuration(m.max_duration))}</span>
                    </div>
                    <div class="features-meeting-times">
                        <span><strong style="color:${COLOR_CITY_A};">A</strong> ${escapeHTML(formatDuration(m.duration_a))}</span>
                        <span><strong style="color:${COLOR_CITY_B};">B</strong> ${escapeHTML(formatDuration(m.duration_b))}</span>
                    </div>
                </li>
            `;
        });
        html += '</ul>';
        resultsBody.innerHTML = html;

        const byId = new Map(items.map(m => [m.stop_id, m]));
        resultsBody.querySelectorAll('.features-row').forEach(row => {
            const m = byId.get(row.dataset.stopId);
            if (!m) return;
            const band = getBandForMinutes(m.max_duration);

            row.addEventListener('mouseenter', () => {
                const mk = markerByStopId.get(m.stop_id);
                if (mk) {
                    mk.setStyle({ radius: 8.5, weight: 2.2 });
                    mk.openTooltip();
                }
                drawPreviewSegment([
                    { ...meetingData.origin_a, color: COLOR_CITY_A },
                    { ...meetingData.origin_b, color: COLOR_CITY_B }
                ], m, band.color);
            });
            row.addEventListener('mouseleave', () => {
                const mk = markerByStopId.get(m.stop_id);
                if (mk) {
                    mk.setStyle({ radius: 5.5, weight: 1.8 });
                    mk.closeTooltip();
                }
                previewLayer.clearLayers();
            });
            row.addEventListener('click', () => openMeetingDetail(m));
        });
    }

    // --- PANNEAU DÉTAIL (TIMELINE AMÉLIORÉE + JOURS L-D + PARTAGE) ---

    function setDetailIsolation(isolated) {
        if (isolated) {
            calloutsLayer.clearLayers();
            previewLayer.clearLayers();
            if (map.hasLayer(networkLayer)) map.removeLayer(networkLayer);
            if (map.hasLayer(pointsLayer)) map.removeLayer(pointsLayer);
            if (regionsLayer && map.hasLayer(regionsLayer)) map.removeLayer(regionsLayer);
            if (mapLegendWrap) mapLegendWrap.style.display = 'none';
        } else {
            if (!map.hasLayer(networkLayer)) networkLayer.addTo(map);
            if (!map.hasLayer(pointsLayer)) pointsLayer.addTo(map);
            syncRegionsLayer();
            if (mapLegendWrap && lastRenderedItems.length > 0) {
                mapLegendWrap.style.display = 'flex';
            }
        }
    }

    function openDetailPanel() {
        isDetailOpen = true;
        setDetailIsolation(true);
        if (isMobileLayout()) {
            setMobileSheetSnap('half');
        } else {
            setPanelCollapsed(false);
        }
        detailPanel.classList.add('visible');
        if (detailBody) detailBody.scrollTop = 0;
        updateReopenButtonLabel();
    }

    function closeDetailPanel(shouldSyncUrl = true) {
        isDetailOpen = false;
        currentDetailContext = null;
        detailPanel.classList.remove('visible');
        if (unifiedPanel) unifiedPanel.classList.remove('sheet-detail-open');
        linesLayer.clearLayers();
        setDetailIsolation(false);
        updateReopenButtonLabel();
        if (lastRenderedItems.length) {
            renderCallouts(lastRenderedItems, currentMode);
        }
        if (shouldSyncUrl) syncUrlState(true);
    }

    detailClose.addEventListener('click', () => closeDetailPanel(true));

    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && isDetailOpen) {
            closeDetailPanel(true);
        }
    });

    function buildTimelineHTML(stops, originId, destId, opts = {}) {
        if (!Array.isArray(stops) || !stops.length) {
            return `<p class="panel-empty-state">${escapeHTML(i18n.t('no_stop_available'))}</p>`;
        }

        const fullLine = Boolean(opts.fullLine);
        const highlightStopId = opts.highlightStopId || null;
        let originIdx = fullLine ? 0 : stops.findIndex(s => s.stop_id === originId);
        if (originIdx < 0) originIdx = 0;
        let destIdx = fullLine
            ? stops.length - 1
            : (destId ? stops.findIndex((s, i) => i > originIdx && s.stop_id === destId) : -1);

        const originDepMin = parseGtfsTimeToMin(stops[originIdx].departure_time || stops[originIdx].arrival_time);
        const upstreamStops = fullLine ? [] : stops.slice(0, originIdx);
        const downstreamStops = fullLine ? stops : stops.slice(originIdx);

        const renderStopItem = (s, absIdx, isUpstream) => {
            const isOrigin = absIdx === originIdx;
            const isDest = destIdx >= 0 && absIdx === destIdx;
            const isHighlightedCity = fullLine && highlightStopId && s.stop_id === highlightStopId && !isOrigin && !isDest;
            const isInSegment = destIdx >= 0 && absIdx >= originIdx && absIdx <= destIdx;

            let relTxt = '';
            if (!isUpstream && !isOrigin && originDepMin !== null) {
                const arrMin = parseGtfsTimeToMin(s.arrival_time || s.departure_time);
                if (arrMin !== null && arrMin > originDepMin) {
                    relTxt = formatRelativeDuration(arrMin - originDepMin);
                }
            }

            const classes = ['timeline-stop-item'];
            if (isOrigin || isHighlightedCity) classes.push('is-origin');
            else if (isDest) classes.push('is-dest');
            else if (isInSegment) classes.push('is-segment');
            else if (isUpstream) classes.push('is-upstream');

            const tipTitle = i18n.t('view_departures_from', { city: s.stop_name });
            return `
                <li class="${classes.join(' ')}" data-nav-stop-id="${escapeHTML(s.stop_id)}" data-nav-stop-name="${escapeHTML(s.stop_name)}" title="${escapeHTML(tipTitle)}">
                    <span class="timeline-stop-dot" aria-hidden="true"></span>
                    <span class="timeline-stop-name">${escapeHTML(s.stop_name)}</span>
                    ${relTxt ? `<span class="timeline-stop-offset">${escapeHTML(relTxt)}</span>` : ''}
                    <span class="timeline-stop-arrow" aria-hidden="true">→</span>
                </li>
            `;
        };

        let upstreamBlock = '';
        if (upstreamStops.length > 0) {
            const originName = stops[originIdx].stop_name || '';
            const label = i18n.t('stops_before_origin', { count: upstreamStops.length, city: originName });
            upstreamBlock = `
                <div class="timeline-upstream-wrap">
                    <button type="button" class="timeline-upstream-toggle" id="timelineUpstreamToggle" aria-expanded="false">
                        <span>${escapeHTML(label)}</span>
                        <span class="timeline-upstream-chevron" aria-hidden="true">▾</span>
                    </button>
                    <ul class="timeline-stops-list timeline-upstream-list" id="timelineUpstreamList" style="display:none;">
                        ${upstreamStops.map((s, i) => renderStopItem(s, i, true)).join('')}
                    </ul>
                </div>
            `;
        }

        return `
            ${upstreamBlock}
            <ul class="timeline-stops-list">
                ${downstreamStops.map((s, i) => renderStopItem(s, originIdx + i, false)).join('')}
            </ul>
        `;
    }

    function wireTimelineInteractions(container) {
        const upToggle = container.querySelector('#timelineUpstreamToggle');
        const upList = container.querySelector('#timelineUpstreamList');
        if (upToggle && upList) {
            upToggle.addEventListener('click', () => {
                const open = upList.style.display === 'none';
                upList.style.display = open ? '' : 'none';
                upToggle.setAttribute('aria-expanded', String(open));
                const chev = upToggle.querySelector('.timeline-upstream-chevron');
                if (chev) chev.textContent = open ? '▴' : '▾';
            });
        }
        container.querySelectorAll('[data-nav-stop-id]').forEach(li => {
            li.addEventListener('click', () => {
                const sid = li.dataset.navStopId;
                const sname = li.dataset.navStopName;
                if (!sid) return;
                saveRecentSearch(sid, sname);
                switchMode('direct', false);
                currentSubTab = 'destinations';
                loadDirectForOrigins([sid], { userTriggered: true });
            });
        });
    }

    async function drawTripOnMap(trip, accentColor, originId, destId) {
        linesLayer.clearLayers();
        const latlngs = await fetchTripLatLngs(trip);
        const bounds = L.latLngBounds();

        if (latlngs.length > 0) {
            L.polyline(latlngs, {
                pane: 'selectedLinePane',
                color: getMapCasingColor(),
                weight: 8.5,
                opacity: 0.92,
                lineJoin: 'round',
                lineCap: 'round',
                interactive: false
            }).addTo(linesLayer);
            L.polyline(latlngs, {
                pane: 'selectedLinePane',
                color: accentColor,
                weight: 5,
                opacity: 0.96,
                lineJoin: 'round',
                lineCap: 'round'
            }).addTo(linesLayer);
            latlngs.forEach(ll => bounds.extend(ll));
        }

        (trip.stops || []).forEach(s => {
            if (!isValidCoord(s.stop_lat, s.stop_lon)) return;
            const isEndpoint = s.stop_id === originId || s.stop_id === destId;
            L.circleMarker([s.stop_lat, s.stop_lon], {
                pane: 'selectedLinePane',
                radius: isEndpoint ? 7 : 4.5,
                fillColor: isEndpoint ? accentColor : getMarkerStrokeColor(),
                color: isEndpoint ? getMarkerStrokeColor() : accentColor,
                weight: isEndpoint ? 3 : 2.2,
                fillOpacity: 1
            }).bindTooltip(escapeHTML(s.stop_name), { direction: 'top' }).addTo(linesLayer);
            bounds.extend([s.stop_lat, s.stop_lon]);
        });

        return bounds;
    }

    function buildHubTransferNoticeHTML(opInfo) {
        if (!opInfo || !opInfo.hub_transfer_note) return '';
        return `<div class="features-hub-notice" role="note">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"></circle><line x1="12" y1="16" x2="12" y2="12"></line><line x1="12" y1="8" x2="12.01" y2="8"></line></svg>
            <span>${escapeHTML(i18n.t('hub_transfer_notice'))}</span>
        </div>`;
    }

    async function openDirectDetail(dest, options = {}) {
        const { userTriggered = true, activeOperator = null } = options;
        if (!dest) return;
        const byOp = (dest.by_operator && typeof dest.by_operator === 'object') ? dest.by_operator : null;
        const rawOpKeys = byOp ? Object.keys(byOp) : [];
        const opKeys = selectedOperators.size > 0
            ? rawOpKeys.filter(k => selectedOperators.has(k))
            : rawOpKeys;
        let chosenOp = null;
        if (activeOperator && byOp && byOp[activeOperator] && (selectedOperators.size === 0 || selectedOperators.has(activeOperator))) {
            chosenOp = activeOperator;
        } else if (opKeys.length > 0) {
            chosenOp = opKeys.find(k => byOp[k] && byOp[k].sample_trip_id === dest.sample_trip_id) || opKeys[0];
        }
        const activeData = (chosenOp && byOp && byOp[chosenOp]) ? byOp[chosenOp] : dest;
        const tripIdToLoad = activeData.sample_trip_id || dest.sample_trip_id;
        if (!tripIdToLoad) return;
        const srcOrigin = getOriginById(activeData.best_origin_id || dest.best_origin_id);
        if (!srcOrigin) return;

        showLoading(i18n.t('loading'));
        linesLayer.clearLayers();
        previewLayer.clearLayers();

        try {
            const res = await fetch(`/api/trip_details/${encodeURIComponent(tripIdToLoad)}`);
            const trip = await res.json();
            if (!res.ok) {
                showToast(i18n.t('err_load_trip'), 'error');
                return;
            }

            const dispDur = activeData.duration_min ?? dest.duration_min;
            const dispDist = activeData.distance_km ?? dest.distance_km;
            const accentColor = getBandForMinutes(dispDur).line;
            const op = getOperatorInfo(trip.operator);
            const bounds = await drawTripOnMap(trip, accentColor, srcOrigin.stop_id, dest.stop_id);

            currentDetailContext = { type: 'direct', originId: srcOrigin.stop_id, destId: dest.stop_id };

            if (detailBackLabel) {
                detailBackLabel.textContent = isoOrigins.length > 1
                    ? isoOrigins.map(o => o.stop_name).join(' · ')
                    : (srcOrigin.stop_name || i18n.t('btn_back'));
            }
            detailTitle.textContent = `${srcOrigin.stop_name} → ${dest.stop_name}`;
            detailSubtitle.textContent = `${op.name} · ${formatDuration(dispDur)}${dispDist ? ` · ${dispDist} km` : ''}`;

            const scheduleSource = {
                avg_daily_departures: activeData.avg_daily_departures ?? trip.avg_daily_departures,
                departures_per_week: activeData.departures_per_week ?? trip.departures_per_week,
                first_departure_min: activeData.first_departure_min ?? trip.first_departure_min,
                last_departure_min: activeData.last_departure_min ?? trip.last_departure_min,
                days_mask: activeData.days_mask ?? trip.days_mask,
                is_seasonal: activeData.is_seasonal ?? trip.is_seasonal,
                valid_from: activeData.valid_from ?? trip.valid_from,
                valid_to: activeData.valid_to ?? trip.valid_to
            };
            const opSwitcherHtml = opKeys.length >= 2
                ? `<div class="detail-op-switcher" role="tablist">${opKeys.map(opId => {
                    const info = getOperatorInfo(opId);
                    const st = getOperatorBadgeStyle(opId);
                    const durVal = byOp[opId] ? byOp[opId].duration_min : null;
                    const isAct = opId === chosenOp;
                    const tintStyle = isAct ? '' : ` style="background:${escapeHTML(st.bg)};color:${escapeHTML(st.text)};border-color:transparent;"`;
                    return `<button type="button" class="detail-op-btn ${isAct ? 'active' : ''}" data-detail-op="${escapeHTML(opId)}" role="tab" aria-selected="${isAct}"${tintStyle}><span>${escapeHTML(info.name)}</span>${durVal !== null && durVal !== undefined ? `<span class="detail-op-btn-dur">${escapeHTML(formatDuration(durVal))}</span>` : ''}</button>`;
                }).join('')}</div>`
                : '';
            const daysHtml = renderOperatingDaysHTML(scheduleSource.days_mask, i18n.t, scheduleSource);
            const bookingHtml = buildBookingLinkHTML(
                trip.operator,
                i18n.t('view_on_operator', { operator: op.name }),
                'button',
                { from: srcOrigin.stop_name, to: dest.stop_name, ctx: 'direct' }
            );
            if (userTriggered) {
                trackEvent('route_detail_view', {
                    from: srcOrigin.stop_name,
                    to: dest.stop_name,
                    operator: trip.operator || 'other',
                    ctx: 'direct',
                    lang: window.CURRENT_LANG || 'fr'
                });
            }
            const roundtripBadge = (activeData.has_return ?? dest.has_return)
                ? `<div class="features-detail-meta-row"><span class="features-meta-pill">${escapeHTML(i18n.t('features_roundtrip_btn'))}</span></div>`
                : '';
            const hubNoticeHtml = buildHubTransferNoticeHTML(op);

            detailBody.innerHTML = `
                ${opSwitcherHtml}
                ${daysHtml}
                ${roundtripBadge}
                ${hubNoticeHtml}
                ${bookingHtml ? `<div class="features-detail-booking">${bookingHtml}</div>` : ''}
                <div class="features-detail-actions">
                    <button type="button" class="features-mini-btn features-mini-btn--primary" id="detailDepartBtn">${escapeHTML(i18n.t('depart_from_dest', { city: dest.stop_name }))}</button>
                    <button type="button" class="features-mini-btn" id="detailShareTripBtn">${escapeHTML(i18n.t('share_trip'))}</button>
                </div>
                <div class="features-detail-block">
                    <span class="features-detail-kicker">${escapeHTML(trip.display_name || '')}</span>
                    ${buildTimelineHTML(trip.stops || [], srcOrigin.stop_id, dest.stop_id)}
                </div>
            `;

            detailBody.querySelectorAll('[data-detail-op]').forEach(btn => {
                btn.addEventListener('click', () => {
                    const targetOp = btn.dataset.detailOp;
                    if (targetOp && targetOp !== chosenOp) {
                        openDirectDetail(dest, { userTriggered: false, activeOperator: targetOp });
                    }
                });
            });

            const depBtn = document.getElementById('detailDepartBtn');
            if (depBtn) {
                depBtn.addEventListener('click', () => {
                    saveRecentSearch(dest.stop_id, dest.stop_name);
                    loadDirectForOrigins([dest.stop_id], { userTriggered: true });
                });
            }
            const shareTripBtn = document.getElementById('detailShareTripBtn');
            if (shareTripBtn) {
                shareTripBtn.addEventListener('click', () => {
                    shareCurrentUrl(
                        buildCurrentShareUrl(currentDetailContext),
                        `Liniabus — ${srcOrigin.stop_name} → ${dest.stop_name}`
                    );
                });
            }
            wireTimelineInteractions(detailBody);

            openDetailPanel();
            if (userTriggered) syncUrlState(true);

            if (bounds.isValid()) {
                const pad = getFitPadding();
                map.fitBounds(bounds, {
                    paddingTopLeft: pad.paddingTopLeft,
                    paddingBottomRight: pad.paddingBottomRight,
                    animate: true,
                    duration: 0.8
                });
            }
        } catch (err) {
            console.error(err);
            showToast(i18n.t('err_load_trip'), 'error');
        } finally {
            hideLoading();
        }
    }

    async function openLineDetail(line, options = {}) {
        const { userTriggered = true } = options;
        const primary = getPrimaryOrigin();
        if (!line || !line.trip_id || !primary) return;

        showLoading(i18n.t('loading'));
        linesLayer.clearLayers();
        previewLayer.clearLayers();

        try {
            const res = await fetch(`/api/trip_details/${encodeURIComponent(line.trip_id)}`);
            const trip = await res.json();
            if (!res.ok) {
                showToast(i18n.t('err_load_trip'), 'error');
                return;
            }

            const op = getOperatorInfo(trip.operator);
            const stops = trip.stops || [];
            const firstStop = stops.length ? stops[0] : null;
            const lastStop = stops.length ? stops[stops.length - 1] : null;
            const bounds = await drawTripOnMap(
                trip,
                getOperatorColor(trip.operator),
                firstStop ? firstStop.stop_id : primary.stop_id,
                lastStop ? lastStop.stop_id : null
            );

            currentDetailContext = { type: 'line', tripId: line.trip_id };

            if (detailBackLabel) detailBackLabel.textContent = primary.stop_name || i18n.t('btn_back');
            const firstName = line.origin || (firstStop ? firstStop.stop_name : primary.stop_name);
            const terminusName = line.terminus || (lastStop ? lastStop.stop_name : '');
            detailTitle.textContent = firstName && terminusName && terminusName !== firstName
                ? `${firstName} → ${terminusName}`
                : (trip.display_name || line.display_name || i18n.t('unnamed_line'));
            detailSubtitle.textContent = i18n.t('trip_proposed_by', { operatorName: op.name });

            const daysHtml = renderOperatingDaysHTML(trip.days_mask, i18n.t, trip);
            const bookingHtml = buildBookingLinkHTML(
                trip.operator,
                i18n.t('view_on_operator', { operator: op.name }),
                'button',
                { from: primary.stop_name, to: terminusName, ctx: 'line' }
            );
            if (userTriggered) {
                trackEvent('route_detail_view', {
                    from: primary.stop_name,
                    to: terminusName,
                    operator: trip.operator || 'other',
                    ctx: 'line',
                    lang: window.CURRENT_LANG || 'fr'
                });
            }

            const hubNoticeHtml = buildHubTransferNoticeHTML(op);

            detailBody.innerHTML = `
                ${daysHtml}
                ${hubNoticeHtml}
                ${bookingHtml ? `<div class="features-detail-booking">${bookingHtml}</div>` : ''}
                <div class="features-detail-actions">
                    ${lastStop && lastStop.stop_id !== primary.stop_id ? `<button type="button" class="features-mini-btn features-mini-btn--primary" id="detailDepartTerminusBtn">${escapeHTML(i18n.t('depart_from_dest', { city: lastStop.stop_name }))}</button>` : ''}
                    <button type="button" class="features-mini-btn" id="detailShareLineBtn">${escapeHTML(i18n.t('share_trip'))}</button>
                </div>
                <div class="features-detail-block">
                    <span class="features-detail-kicker">${escapeHTML(i18n.t('stops_count', { count: stops.length }))}</span>
                    ${buildTimelineHTML(stops, firstStop ? firstStop.stop_id : primary.stop_id, lastStop ? lastStop.stop_id : null, { fullLine: true, highlightStopId: primary.stop_id })}
                </div>
            `;

            const depTermBtn = document.getElementById('detailDepartTerminusBtn');
            if (depTermBtn && lastStop) {
                depTermBtn.addEventListener('click', () => {
                    saveRecentSearch(lastStop.stop_id, lastStop.stop_name);
                    currentSubTab = 'destinations';
                    loadDirectForOrigins([lastStop.stop_id], { userTriggered: true });
                });
            }
            const shareLineBtn = document.getElementById('detailShareLineBtn');
            if (shareLineBtn) {
                shareLineBtn.addEventListener('click', () => {
                    shareCurrentUrl(
                        buildCurrentShareUrl(currentDetailContext),
                        `Liniabus — ${detailTitle.textContent}`
                    );
                });
            }
            wireTimelineInteractions(detailBody);

            openDetailPanel();
            if (userTriggered) syncUrlState(true);

            if (bounds.isValid()) {
                const pad = getFitPadding();
                map.fitBounds(bounds, {
                    paddingTopLeft: pad.paddingTopLeft,
                    paddingBottomRight: pad.paddingBottomRight,
                    animate: true,
                    duration: 0.8
                });
            }
        } catch (err) {
            console.error(err);
            showToast(i18n.t('err_load_trip'), 'error');
        } finally {
            hideLoading();
        }
    }

    async function openMeetingDetail(m, options = {}) {
        const { userTriggered = true } = options;
        showLoading(i18n.t('loading'));
        linesLayer.clearLayers();
        previewLayer.clearLayers();

        try {
            const [resA, resB] = await Promise.all([
                m.sample_trip_a ? fetch(`/api/trip_details/${encodeURIComponent(m.sample_trip_a)}`) : Promise.resolve(null),
                m.sample_trip_b ? fetch(`/api/trip_details/${encodeURIComponent(m.sample_trip_b)}`) : Promise.resolve(null)
            ]);
            const tripA = resA && resA.ok ? await resA.json() : null;
            const tripB = resB && resB.ok ? await resB.json() : null;

            const [llA, llB] = await Promise.all([
                tripA ? fetchTripLatLngs(tripA) : Promise.resolve([]),
                tripB ? fetchTripLatLngs(tripB) : Promise.resolve([])
            ]);

            const bounds = L.latLngBounds();
            if (llA.length > 0) {
                L.polyline(llA, { pane: 'selectedLinePane', color: getMapCasingColor(), weight: 8.5, opacity: 0.9, lineJoin: 'round', interactive: false }).addTo(linesLayer);
                L.polyline(llA, { pane: 'selectedLinePane', color: COLOR_CITY_A, weight: 5, opacity: 0.94, lineJoin: 'round' }).addTo(linesLayer);
                llA.forEach(ll => bounds.extend(ll));
            }
            if (llB.length > 0) {
                L.polyline(llB, { pane: 'selectedLinePane', color: getMapCasingColor(), weight: 8.5, opacity: 0.9, lineJoin: 'round', interactive: false }).addTo(linesLayer);
                L.polyline(llB, { pane: 'selectedLinePane', color: COLOR_CITY_B, weight: 5, opacity: 0.94, lineJoin: 'round' }).addTo(linesLayer);
                llB.forEach(ll => bounds.extend(ll));
            }
            if (isValidCoord(m.stop_lat, m.stop_lon)) {
                L.circleMarker([m.stop_lat, m.stop_lon], {
                    pane: 'selectedLinePane',
                    radius: 9,
                    fillColor: getMarkerStrokeColor(),
                    color: '#16a34a',
                    weight: 3.5,
                    fillOpacity: 1
                }).bindTooltip(escapeHTML(m.stop_name), { direction: 'top' }).addTo(linesLayer);
                bounds.extend([m.stop_lat, m.stop_lon]);
            }

            currentDetailContext = { type: 'meeting', meetingId: m.stop_id };

            if (detailBackLabel) {
                detailBackLabel.textContent = meetingData
                    ? `${meetingData.origin_a.stop_name} & ${meetingData.origin_b.stop_name}`
                    : i18n.t('btn_back');
            }
            detailTitle.textContent = m.stop_name;
            detailSubtitle.textContent = `${meetingData.origin_a.stop_name} & ${meetingData.origin_b.stop_name}`;

            const opAId = (tripA && tripA.operator) || (m.operators_a && m.operators_a[0]) || 'other';
            const opBId = (tripB && tripB.operator) || (m.operators_b && m.operators_b[0]) || 'other';
            const opA = getOperatorInfo(opAId);
            const opB = getOperatorInfo(opBId);
            const bookingAHtml = buildBookingLinkHTML(
                opAId,
                i18n.t('view_on_operator', { operator: opA.name }),
                'inline',
                { from: meetingData.origin_a.stop_name, to: m.stop_name, ctx: 'meeting' }
            );
            const bookingBHtml = buildBookingLinkHTML(
                opBId,
                i18n.t('view_on_operator', { operator: opB.name }),
                'inline',
                { from: meetingData.origin_b.stop_name, to: m.stop_name, ctx: 'meeting' }
            );
            if (userTriggered) {
                trackEvent('route_detail_view', {
                    from_a: meetingData.origin_a.stop_name,
                    from_b: meetingData.origin_b.stop_name,
                    to: m.stop_name,
                    ctx: 'meeting',
                    lang: window.CURRENT_LANG || 'fr'
                });
            }

            const freqA = formatFrequencySummary({
                avg_daily_departures: m.avg_daily_a,
                departures_per_week: m.per_week_a,
                first_departure_min: m.first_dep_a,
                last_departure_min: m.last_dep_a,
                days_mask: m.days_mask_a
            }, i18n.t);
            const freqB = formatFrequencySummary({
                avg_daily_departures: m.avg_daily_b,
                departures_per_week: m.per_week_b,
                first_departure_min: m.first_dep_b,
                last_departure_min: m.last_dep_b,
                days_mask: m.days_mask_b
            }, i18n.t);

            // Jours de circulation communs (exploite common_days_mask déjà fourni par l'API)
            const commonDaysBlock = m.common_days_mask !== undefined && m.common_days_mask !== null && Number(m.common_days_mask) > 0
                ? renderOperatingDaysHTML(m.common_days_mask, (k, p) => k === 'operating_days_label' ? i18n.t('common_operating_days') : i18n.t(k, p))
                : '';

            const meetingHubNoticeHtml = buildHubTransferNoticeHTML(opA.hub_transfer_note ? opA : (opB.hub_transfer_note ? opB : null));

            detailBody.innerHTML = `
                ${commonDaysBlock}
                ${meetingHubNoticeHtml}
                <div class="features-detail-leg">
                    <div class="features-detail-leg-head">
                        <span class="features-field-badge features-field-badge--a">A</span>
                        <strong>${escapeHTML(meetingData.origin_a.stop_name)} → ${escapeHTML(m.stop_name)}</strong>
                        <span class="features-detail-leg-dur">${escapeHTML(formatDuration(m.duration_a))}</span>
                    </div>
                    <div class="features-detail-leg-meta">${tripA ? escapeHTML(tripA.display_name || '') : ''}</div>
                    ${freqA ? `<div class="features-detail-leg-sched">${escapeHTML(freqA)}</div>` : ''}
                    ${bookingAHtml ? `<div class="features-detail-leg-foot">${bookingAHtml}</div>` : ''}
                </div>
                <div class="features-detail-leg">
                    <div class="features-detail-leg-head">
                        <span class="features-field-badge features-field-badge--b">B</span>
                        <strong>${escapeHTML(meetingData.origin_b.stop_name)} → ${escapeHTML(m.stop_name)}</strong>
                        <span class="features-detail-leg-dur">${escapeHTML(formatDuration(m.duration_b))}</span>
                    </div>
                    <div class="features-detail-leg-meta">${tripB ? escapeHTML(tripB.display_name || '') : ''}</div>
                    ${freqB ? `<div class="features-detail-leg-sched">${escapeHTML(freqB)}</div>` : ''}
                    ${bookingBHtml ? `<div class="features-detail-leg-foot">${bookingBHtml}</div>` : ''}
                </div>
                <div class="features-detail-actions">
                    <button type="button" class="features-mini-btn features-mini-btn--primary" id="meetingDepartDestBtn">${escapeHTML(i18n.t('depart_from_dest', { city: m.stop_name }))}</button>
                    <button type="button" class="features-mini-btn" id="meetingShareDetailBtn">${escapeHTML(i18n.t('share_trip'))}</button>
                </div>
            `;

            const depDestBtn = document.getElementById('meetingDepartDestBtn');
            if (depDestBtn) {
                depDestBtn.addEventListener('click', () => {
                    saveRecentSearch(m.stop_id, m.stop_name);
                    switchMode('direct', false);
                    currentSubTab = 'destinations';
                    loadDirectForOrigins([m.stop_id], { userTriggered: true });
                });
            }
            const shareDetBtn = document.getElementById('meetingShareDetailBtn');
            if (shareDetBtn) {
                shareDetBtn.addEventListener('click', () => {
                    shareCurrentUrl(
                        buildCurrentShareUrl(currentDetailContext),
                        `Liniabus — ${m.stop_name}`
                    );
                });
            }

            openDetailPanel();
            if (userTriggered) syncUrlState(true);

            if (bounds.isValid()) {
                const pad = getFitPadding();
                map.fitBounds(bounds, {
                    paddingTopLeft: pad.paddingTopLeft,
                    paddingBottomRight: pad.paddingBottomRight,
                    animate: true,
                    duration: 0.8
                });
            }
        } catch (err) {
            console.error(err);
            showToast(i18n.t('err_load_trip'), 'error');
        } finally {
            hideLoading();
        }
    }

    document.addEventListener('linia-theme-changed', () => {
        syncMapThemePalette();
        renderOriginChips();
        renderOperatorFilterPills();
        renderChangesBar();
        if ((currentMode === 'direct' && isoOrigins.length > 0) || (currentMode === 'meeting' && meetingData)) {
            refreshView(false);
        }
    });

    // --- DÉMARRAGE & RÉHYDRATATION D'URL / PAGES SEO ---

    syncDateBoundsUI(feedMinDate, feedMaxDate);
    renderSortPills();
    ensureRegionsLoaded();

    const params = new URLSearchParams(window.location.search);
    const qMode = params.get('mode');
    const qStop = params.get('stop_id');
    const qStopIds = params.get('stop_ids');
    const qDest = params.get('dest_id');
    const qTrip = params.get('trip_id');
    const qTab = params.get('tab');
    const qA = params.get('stop_a');
    const qB = params.get('stop_b');
    const qMeetingId = params.get('meeting_id');
    const qRoute = params.get('route');
    const qSearch = params.get('q');
    const qMaxH = Number(params.get('max_h') || 0);
    const qOp = params.get('operators') || params.get('op');

    if (Number.isFinite(qMaxH) && qMaxH > 0 && qMaxH < 24) {
        setDurationFilter(qMaxH, false);
    }
    if (qOp && qOp !== 'all') {
        const reg = window.OPERATORS || {};
        qOp.split(',').forEach(part => {
            const id = part.trim().toLowerCase();
            if (id && id !== 'all' && (reg[id] || id === 'other')) {
                selectedOperators.add(id);
            }
        });
    }
    renderOperatorFilterPills();
    const qWeekend = (params.get('weekend') || '').trim();
    if (qWeekend === '1' && availableWeekends.length > 0) {
        whenMode = 'weekend';
        selectedWeekend = availableWeekends[0].depart;
        selectedWeekendReturn = availableWeekends[0].return;
        weekendMode = true;
    } else if (qWeekend) {
        const matchedWk = availableWeekends.find(w => w.depart === qWeekend);
        if (matchedWk) {
            whenMode = 'weekend';
            selectedWeekend = matchedWk.depart;
            selectedWeekendReturn = matchedWk.return;
            weekendMode = true;
        }
    } else if (params.get('date')) {
        const d = params.get('date');
        if ((!feedMinDate || d >= feedMinDate) && (!feedMaxDate || d <= feedMaxDate)) {
            whenMode = 'date';
            selectedDate = d;
        }
    }
    if (params.get('roundtrip') === '1') {
        roundtripOnly = true;
    }
    syncFilterControlsUI();

    if (window.PRELOADED_START_ID && window.PRELOADED_END_ID) {
        loadDirectForOrigins([window.PRELOADED_START_ID], {
            shouldFit: true,
            userTriggered: false,
            autoOpenDestId: window.PRELOADED_END_ID,
            notFoundRouteNames: {
                cityA: window.CITY_A_NAME || '',
                cityB: window.CITY_B_NAME || ''
            }
        });
    } else if (window.PRELOADED_STOP_ID) {
        if (window.PRELOADED_STOP_NAME && originCityInput) {
            originCityInput.value = window.PRELOADED_STOP_NAME;
        }
        loadDirectForOrigins([window.PRELOADED_STOP_ID], { shouldFit: true, userTriggered: false });
    } else if (qA && qB) {
        switchMode('meeting', false);
        meetingOriginA = { stop_id: qA, stop_name: params.get('name_a') || qA };
        meetingOriginB = { stop_id: qB, stop_name: params.get('name_b') || qB };
        loadMeetingPoint({ shouldFit: true, userTriggered: false, autoOpenMeetingId: qMeetingId || null });
    } else if (qMode === 'meeting') {
        switchMode('meeting', false);
    } else if (qStopIds) {
        const ids = qStopIds.split(',').map(s => s.trim()).filter(Boolean).slice(0, MAX_ORIGINS);
        if (ids.length) {
            loadDirectForOrigins(ids, { shouldFit: true, userTriggered: false, autoOpenDestId: qDest || null });
        }
    } else if (qStop) {
        if (qTab === 'lines') {
            currentSubTab = 'lines';
            if (directSubTabs) {
                directSubTabs.querySelectorAll('.unified-subtab-btn').forEach(btn => {
                    const isAct = btn.dataset.subtab === 'lines';
                    btn.classList.toggle('active', isAct);
                    btn.setAttribute('aria-selected', String(isAct));
                });
            }
        }
        let fromLanding = false;
        try {
            if (sessionStorage.getItem('linia_search_source') === 'home') {
                fromLanding = true;
                sessionStorage.removeItem('linia_search_source');
            }
        } catch (_e) {}
        loadDirectForOrigins([qStop], {
            shouldFit: true,
            userTriggered: false,
            trackSearch: fromLanding,
            searchSource: 'home',
            autoOpenDestId: qDest || null,
            autoOpenTripId: qTrip || null
        });
    } else if (qRoute) {
        // Rétrocompatibilité si quelqu'un suit un ancien lien 301 contenant ?route=...
        const firstId = qRoute.split(',').map(s => s.trim()).filter(Boolean)[0];
        if (firstId) loadDirectForOrigins([firstId], { shouldFit: true, userTriggered: false });
    } else if (qSearch && qSearch.trim().length >= 2) {
        originCityInput.value = qSearch.trim();
        fetch(`/api/search_stops?query=${encodeURIComponent(qSearch.trim())}`)
            .then(r => (r.ok ? r.json() : []))
            .then(list => {
                if (Array.isArray(list) && list.length > 0) {
                    loadDirectForOrigins([list[0].stop_id], { shouldFit: true, userTriggered: true });
                }
            })
            .catch(() => {});
    }
});

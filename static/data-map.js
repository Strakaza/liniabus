(function () {
    'use strict';

    var container = document.getElementById('dataOverviewMap');
    if (!container || typeof L === 'undefined') return;

    var mapBaseUrl = container.getAttribute('data-map-url') || '/carte';
    var regionsBadgeEl = document.getElementById('dataMapRegionsCount');
    var loadingEl = document.getElementById('dataMapLoading');
    var toggleRegionsBtn = document.getElementById('dataMapToggleRegions');
    var toggleLinesBtn = document.getElementById('dataMapToggleLines');
    var resetBtn = document.getElementById('dataMapResetBtn');
    var opButtons = Array.prototype.slice.call(document.querySelectorAll('[data-map-op]'));

    var t = function (key, fallback) {
        if (window.TRANSLATIONS && window.TRANSLATIONS[key]) return window.TRANSLATIONS[key];
        return fallback || key;
    };

    var isDarkTheme = function () {
        return document.documentElement.getAttribute('data-theme') === 'dark';
    };

    var DEFAULT_CENTER = [48.6, 12.5];
    var DEFAULT_ZOOM = window.innerWidth < 768 ? 3 : 4;

    var map = L.map('dataOverviewMap', {
        center: DEFAULT_CENTER,
        zoom: DEFAULT_ZOOM,
        minZoom: 3,
        maxZoom: 10,
        zoomControl: true,
        scrollWheelZoom: false,
        preferCanvas: true,
        worldCopyJump: false
    });

    // Active le zoom molette uniquement quand l'utilisateur clique dans la carte (évite de piéger le scroll page)
    map.on('click', function () {
        if (!map.scrollWheelZoom.enabled()) map.scrollWheelZoom.enable();
    });
    container.addEventListener('mouseleave', function () {
        if (map.scrollWheelZoom.enabled()) map.scrollWheelZoom.disable();
    });

    L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
        maxZoom: 18,
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap</a>'
    }).addTo(map);

    map.createPane('dataRegionsPane');
    map.getPane('dataRegionsPane').style.zIndex = '350';
    map.createPane('dataLinesPane');
    map.getPane('dataLinesPane').style.zIndex = '420';
    map.createPane('dataHubsPane');
    map.getPane('dataHubsPane').style.zIndex = '460';

    var regionsCanvas = L.canvas({ pane: 'dataRegionsPane', padding: 0.4 });
    var linesCanvas = L.canvas({ pane: 'dataLinesPane', padding: 0.5 });
    var hubsCanvas = L.canvas({ pane: 'dataHubsPane', padding: 0.5 });

    var state = {
        showRegions: true,
        showLines: true,
        selectedOp: 'all',
        geojson: null,
        overview: null,
        decodedEdges: [],
        opBitMap: {},
        regionsLayer: null,
        linesGroup: L.layerGroup().addTo(map),
        hubsGroup: L.layerGroup().addTo(map),
        totalRegionsInGeojson: 361
    };

    function decodePolyline(encoded, prec) {
        var factor = prec || 10000;
        var index = 0, len = encoded.length, lat = 0, lng = 0, coords = [];
        while (index < len) {
            var b, shift = 0, result = 0;
            do {
                b = encoded.charCodeAt(index++) - 63;
                result |= (b & 0x1f) << shift;
                shift += 5;
            } while (b >= 0x20);
            lat += (result & 1) ? ~(result >> 1) : (result >> 1);

            shift = 0; result = 0;
            do {
                b = encoded.charCodeAt(index++) - 63;
                result |= (b & 0x1f) << shift;
                shift += 5;
            } while (b >= 0x20);
            lng += (result & 1) ? ~(result >> 1) : (result >> 1);
            coords.push([lat / factor, lng / factor]);
        }
        return coords;
    }

    function getActiveLineColor() {
        var dark = isDarkTheme();
        if (state.selectedOp === 'all') {
            return dark ? '#9b95f5' : '#414283';
        }
        var cfg = (window.OPERATORS || {})[state.selectedOp];
        if (!cfg) return dark ? '#9b95f5' : '#414283';
        return (dark && cfg.dark_color) ? cfg.dark_color : (cfg.color || '#414283');
    }

    function getRegionStyle(feature) {
        var rid = feature && feature.properties ? feature.properties.id : null;
        var dark = isDarkTheme();
        var regInfo = (state.overview && state.overview.regions && rid) ? state.overview.regions[rid] : null;
        var count = 0;
        if (regInfo) {
            if (state.selectedOp === 'all') {
                count = regInfo.c || 0;
            } else {
                count = (regInfo.o && regInfo.o[state.selectedOp]) ? regInfo.o[state.selectedOp] : 0;
            }
        }
        if (count > 0) {
            var baseColor = getActiveLineColor();
            var fillOp = count >= 15 ? 0.34 : (count >= 6 ? 0.25 : (count >= 2 ? 0.18 : 0.12));
            if (dark) fillOp = Math.min(0.42, fillOp + 0.06);
            return {
                color: baseColor,
                weight: 0.7,
                opacity: dark ? 0.45 : 0.35,
                fillColor: baseColor,
                fillOpacity: fillOp
            };
        }
        return {
            color: dark ? '#343a66' : '#cbd5e1',
            weight: 0.45,
            opacity: dark ? 0.28 : 0.35,
            fillColor: dark ? '#181c34' : '#94a3b8',
            fillOpacity: dark ? 0.06 : 0.04
        };
    }

    function updateRegionsBadge() {
        if (!regionsBadgeEl || !state.overview) return;
        var served = 0;
        var regs = state.overview.regions || {};
        Object.keys(regs).forEach(function (rid) {
            var info = regs[rid];
            if (state.selectedOp === 'all') {
                if (info.c > 0) served++;
            } else if (info.o && info.o[state.selectedOp] > 0) {
                served++;
            }
        });
        regionsBadgeEl.textContent = served + ' / ' + state.totalRegionsInGeojson + ' ' + t('data_map_regions_unit', 'régions');
    }

    function renderRegions() {
        if (!state.geojson) return;
        if (state.regionsLayer) {
            map.removeLayer(state.regionsLayer);
            state.regionsLayer = null;
        }
        updateRegionsBadge();
        if (!state.showRegions) return;

        state.regionsLayer = L.geoJSON(state.geojson, {
            pane: 'dataRegionsPane',
            renderer: regionsCanvas,
            style: getRegionStyle,
            onEachFeature: function (feature, layer) {
                var props = feature.properties || {};
                var rid = props.id || '';
                var rname = props.name || props.NAME_LATN || props.NUTS_NAME || rid;
                layer.on('mouseover', function () {
                    var regInfo = (state.overview && state.overview.regions) ? state.overview.regions[rid] : null;
                    var count = 0;
                    if (regInfo) {
                        count = state.selectedOp === 'all' ? (regInfo.c || 0) : ((regInfo.o && regInfo.o[state.selectedOp]) || 0);
                    }
                    var label = count > 0
                        ? '<strong>' + rname + '</strong> · ' + count + ' ' + (count > 1 ? t('data_map_cities_plural', 'villes') : t('data_map_city_singular', 'ville'))
                        : '<strong>' + rname + '</strong> · ' + t('data_map_not_served', 'non desservie');
                    layer.bindTooltip(label, { sticky: true, direction: 'top', className: 'data-map-tooltip' }).openTooltip();
                });
            }
        }).addTo(map);
    }

    function renderLinesAndHubs(shouldFitBounds) {
        state.linesGroup.clearLayers();
        state.hubsGroup.clearLayers();
        if (!state.overview) return;

        var opBit = state.selectedOp === 'all' ? 0 : (state.opBitMap[state.selectedOp] || 0);
        var color = getActiveLineColor();
        var dark = isDarkTheme();
        var bounds = [];

        if (state.showLines) {
            var isSingleOp = state.selectedOp !== 'all';
            var weight = isSingleOp ? 2.1 : 1.3;
            var opacity = isSingleOp ? (dark ? 0.85 : 0.78) : (dark ? 0.56 : 0.48);

            for (var i = 0; i < state.decodedEdges.length; i++) {
                var item = state.decodedEdges[i];
                var mask = item.m;
                if (isSingleOp && (mask & opBit) === 0) continue;
                L.polyline(item.pts, {
                    pane: 'dataLinesPane',
                    renderer: linesCanvas,
                    color: color,
                    weight: weight,
                    opacity: opacity,
                    interactive: false
                }).addTo(state.linesGroup);
                if (shouldFitBounds && isSingleOp && item.pts.length) {
                    bounds.push(item.pts[0], item.pts[item.pts.length - 1]);
                }
            }
        }

        var hubs = state.overview.hubs || [];
        var strokeCol = dark ? '#131528' : '#ffffff';
        for (var j = 0; j < hubs.length; j++) {
            var h = hubs[j];
            if (state.selectedOp !== 'all' && (h[5] & opBit) === 0) continue;
            (function (hub) {
                var m = L.circleMarker([hub[0], hub[1]], {
                    pane: 'dataHubsPane',
                    renderer: hubsCanvas,
                    radius: 4.5,
                    color: strokeCol,
                    weight: 1.6,
                    fillColor: color,
                    fillOpacity: 0.95
                });
                m.bindTooltip('<strong>' + hub[2] + '</strong> · ' + hub[4] + ' ' + t('data_unit_destinations', 'destinations'), {
                    direction: 'top',
                    offset: [0, -6],
                    className: 'data-map-tooltip'
                });
                m.on('click', function () {
                    window.location.href = mapBaseUrl + '?stop_id=' + encodeURIComponent(hub[3]);
                });
                m.addTo(state.hubsGroup);
            })(h);
        }

        if (shouldFitBounds) {
            if (state.selectedOp === 'all') {
                map.flyTo(DEFAULT_CENTER, DEFAULT_ZOOM, { duration: 0.55 });
            } else if (bounds.length >= 2) {
                map.flyToBounds(L.latLngBounds(bounds), { padding: [26, 26], maxZoom: 7, duration: 0.55 });
            }
        }
    }

    function renderAll(shouldFitBounds) {
        renderRegions();
        renderLinesAndHubs(shouldFitBounds);
    }

    // Contrôles de calques
    if (toggleRegionsBtn) {
        toggleRegionsBtn.addEventListener('click', function () {
            state.showRegions = !state.showRegions;
            toggleRegionsBtn.classList.toggle('active', state.showRegions);
            toggleRegionsBtn.setAttribute('aria-pressed', state.showRegions ? 'true' : 'false');
            renderRegions();
        });
    }
    if (toggleLinesBtn) {
        toggleLinesBtn.addEventListener('click', function () {
            state.showLines = !state.showLines;
            toggleLinesBtn.classList.toggle('active', state.showLines);
            toggleLinesBtn.setAttribute('aria-pressed', state.showLines ? 'true' : 'false');
            renderLinesAndHubs(false);
        });
    }
    if (resetBtn) {
        resetBtn.addEventListener('click', function () {
            state.selectedOp = 'all';
            opButtons.forEach(function (b) {
                var isAll = b.getAttribute('data-map-op') === 'all';
                b.classList.toggle('active', isAll);
                b.setAttribute('aria-pressed', isAll ? 'true' : 'false');
            });
            renderAll(true);
        });
    }

    opButtons.forEach(function (btn) {
        btn.addEventListener('click', function () {
            var op = btn.getAttribute('data-map-op') || 'all';
            if (op === state.selectedOp) return;
            state.selectedOp = op;
            opButtons.forEach(function (b) {
                var act = b === btn;
                b.classList.toggle('active', act);
                b.setAttribute('aria-pressed', act ? 'true' : 'false');
            });
            renderAll(true);
        });
    });

    // Réaction au changement de thème jour/nuit
    if (typeof MutationObserver !== 'undefined') {
        var obs = new MutationObserver(function () {
            if (state.overview) renderAll(false);
        });
        obs.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
    }

    // Chargement asynchrone GeoJSON + tronçons réseau
    Promise.all([
        fetch('/static/europe_regions.geojson').then(function (r) { return r.json(); }),
        fetch('/api/network_overview_map').then(function (r) { return r.json(); })
    ]).then(function (results) {
        state.geojson = results[0];
        state.overview = results[1];
        if (state.geojson && Array.isArray(state.geojson.features)) {
            state.totalRegionsInGeojson = state.geojson.features.length;
        }
        var ops = state.overview.operators || [];
        ops.forEach(function (opId, idx) {
            state.opBitMap[opId] = 1 << idx;
        });
        var rawEdges = state.overview.edges || [];
        state.decodedEdges = new Array(rawEdges.length);
        for (var i = 0; i < rawEdges.length; i++) {
            state.decodedEdges[i] = {
                pts: decodePolyline(rawEdges[i][0], 10000),
                m: rawEdges[i][1]
            };
        }
        if (loadingEl) loadingEl.classList.add('data-hidden');
        renderAll(false);
    }).catch(function (err) {
        console.error('Data overview map load error:', err);
        if (loadingEl) loadingEl.textContent = t('data_map_load_error', 'Impossible de charger la carte.');
    });
})();

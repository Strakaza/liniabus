const DEFAULT_SUPPORTED_LANGS = [
    'fr', 'en', 'de', 'es', 'it', 'pt', 'nl', 'sq', 'ca', 'hr', 'bg', 'da', 'et', 'fi',
    'el', 'hu', 'hi', 'lv', 'lt', 'lb', 'mk', 'ro', 'pl', 'cs', 'sk', 'sl', 'sv',
    'tr', 'uk', 'ru', 'be'
];

const LANG_NATIVE_NAMES = {
    fr: 'Français',
    en: 'English',
    de: 'Deutsch',
    es: 'Español',
    it: 'Italiano',
    pt: 'Português',
    nl: 'Nederlands',
    sq: 'Shqip',
    ca: 'Català',
    hr: 'Hrvatski',
    bg: 'Български',
    da: 'Dansk',
    et: 'Eesti',
    fi: 'Suomi',
    el: 'Ελληνικά',
    hu: 'Magyar',
    hi: 'हिन्दी',
    lv: 'Latviešu',
    lt: 'Lietuvių',
    lb: 'Lëtzebuergesch',
    mk: 'Македонски',
    ro: 'Română',
    pl: 'Polski',
    cs: 'Čeština',
    sk: 'Slovenčina',
    sl: 'Slovenščina',
    sv: 'Svenska',
    tr: 'Türkçe',
    uk: 'Українська',
    ru: 'Русский',
    be: 'Беларуская'
};

const i18n = {
    currentLang: 'fr',
    _closeTimer: null,

    get SUPPORTED_LANGS() {
        return Array.isArray(window.SUPPORTED_LANGS) && window.SUPPORTED_LANGS.length > 0
            ? window.SUPPORTED_LANGS
            : DEFAULT_SUPPORTED_LANGS;
    },

    _detectInitialLang() {
        const supported = this.SUPPORTED_LANGS;
        if (window.CURRENT_LANG && supported.includes(window.CURRENT_LANG)) {
            return window.CURRENT_LANG;
        }
        try {
            const segments = (window.location.pathname || '/').split('/').filter(Boolean);
            const candidate = segments.length > 0 ? segments[0].toLowerCase() : null;
            if (candidate && supported.includes(candidate)) {
                return candidate;
            }
        } catch (e) {
            console.warn('i18n: unable to infer lang from URL', e);
        }
        try {
            const stored = localStorage.getItem('linia_lang');
            if (stored && supported.includes(stored)) return stored;
        } catch (e) {
            // ignore storage errors
        }
        return 'fr';
    },

    t(key, params = {}) {
        const dict = window.TRANSLATIONS || {};
        let text = dict[key];

        if (params.count !== undefined && typeof params.count === 'number') {
            try {
                const pluralRules = new Intl.PluralRules(this.currentLang);
                const rule = pluralRules.select(params.count);
                const pluralKey = `${key}_${rule}`;
                if (dict[pluralKey]) {
                    text = dict[pluralKey];
                } else if (rule !== 'other' && dict[`${key}_other`]) {
                    text = dict[`${key}_other`];
                }
            } catch (e) {
                const fallbackKey = params.count === 1 ? `${key}_one` : `${key}_other`;
                if (dict[fallbackKey]) text = dict[fallbackKey];
            }
        }

        if (text === undefined || text === null) {
            text = dict[key] !== undefined ? dict[key] : key;
        }

        let result = String(text);
        Object.keys(params).forEach(p => {
            result = result.split(`{${p}}`).join(String(params[p]));
        });
        return result;
    },

    setLang(lang) {
        const supported = this.SUPPORTED_LANGS;
        if (!supported.includes(lang)) {
            console.error('Liniabus i18n: Unknown language', lang);
            lang = 'fr';
        }

        try {
            localStorage.setItem('linia_lang', lang);
        } catch (e) {
            // ignore storage errors
        }
        // Cookie lu par app.py sur "/" afin de respecter le choix explicite (notamment retour au FR)
        document.cookie = `linia_lang=${encodeURIComponent(lang)}; path=/; max-age=31536000; SameSite=Lax`;

        // Priorité aux balises <link rel="alternate" hreflang="..."> déjà calculées par Flask SSR
        // (évite les 404 de type /carte -> /en/carte au lieu de /en/map)
        const altLink = document.querySelector(`link[rel="alternate"][hreflang="${CSS.escape(lang)}"]`);
        if (altLink && altLink.getAttribute('href')) {
            try {
                const targetUrl = new URL(altLink.getAttribute('href'), window.location.origin);
                const targetPath = targetUrl.pathname + window.location.search;
                const currentFull = window.location.pathname + window.location.search;
                if (targetPath !== currentFull) {
                    window.location.href = targetPath;
                    return;
                }
            } catch (e) {
                console.warn('i18n: invalid hreflang URL', e);
            }
        }

        // Repli (ex. page 404 sans hreflang) : accueil dans la langue choisie
        const fallbackPath = lang === 'fr' ? '/' : `/${lang}/`;
        if (fallbackPath !== window.location.pathname) {
            window.location.href = fallbackPath;
        } else {
            this.currentLang = lang;
            this.translatePage();
            document.dispatchEvent(new CustomEvent('linia-lang-changed', { detail: lang }));
        }
    },

    translatePage() {
        document.querySelectorAll('[data-i18n]').forEach(el => {
            const key = el.getAttribute('data-i18n');
            el.textContent = this.t(key);
        });
        document.querySelectorAll('[data-i18n-placeholder]').forEach(el => {
            const key = el.getAttribute('data-i18n-placeholder');
            el.placeholder = this.t(key);
        });
        document.querySelectorAll('[data-i18n-title]').forEach(el => {
            const key = el.getAttribute('data-i18n-title');
            el.title = this.t(key);
        });
        document.documentElement.lang = this.currentLang;
    },

    init() {
        this.currentLang = this._detectInitialLang();
        try {
            localStorage.setItem('linia_lang', this.currentLang);
        } catch (e) {
            // ignore
        }
        this.addSwitcher();
        this.translatePage();
    },

    addSwitcher() {
        document.addEventListener('click', (e) => {
            const btn = e.target.closest('.lang-switcher-btn');
            if (btn) {
                e.preventDefault();
                e.stopPropagation();
                this.toggleMenu();
                return;
            }
            if (!e.target.closest('.lang-menu')) {
                this.closeMenu();
            }
        }, true);

        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape') {
                this.closeMenu();
            }
        });
    },

    toggleMenu() {
        if (this._closeTimer) {
            clearTimeout(this._closeTimer);
            this._closeTimer = null;
        }
        const existingMenu = document.getElementById('langMenu');
        if (existingMenu && existingMenu.classList.contains('show')) {
            this.closeMenu();
            return;
        }
        if (existingMenu) existingMenu.remove();
        const existingOverlay = document.getElementById('langOverlay');
        if (existingOverlay) existingOverlay.remove();

        const overlay = document.createElement('div');
        overlay.id = 'langOverlay';
        overlay.className = 'lang-modal-overlay';
        overlay.addEventListener('click', () => this.closeMenu());
        document.body.appendChild(overlay);

        const menu = document.createElement('div');
        menu.id = 'langMenu';
        menu.className = 'lang-menu lang-modal';
        menu.setAttribute('role', 'dialog');
        menu.setAttribute('aria-modal', 'true');
        menu.setAttribute('aria-label', this.t('change_lang'));

        const header = document.createElement('div');
        header.className = 'lang-modal-header';

        const title = document.createElement('span');
        title.className = 'lang-modal-title';
        title.textContent = this.t('change_lang');

        const closeBtn = document.createElement('button');
        closeBtn.type = 'button';
        closeBtn.className = 'lang-modal-close';
        closeBtn.setAttribute('aria-label', this.t('btn_close'));
        closeBtn.textContent = '×';
        closeBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            this.closeMenu();
        });

        header.appendChild(title);
        header.appendChild(closeBtn);
        menu.appendChild(header);

        const grid = document.createElement('div');
        grid.className = 'lang-modal-grid';

        this.SUPPORTED_LANGS.forEach(lang => {
            const option = document.createElement('button');
            option.type = 'button';
            option.className = `lang-option ${lang === this.currentLang ? 'active' : ''}`;
            option.setAttribute('lang', lang);

            const nameSpan = document.createElement('span');
            nameSpan.className = 'lang-option-name';
            nameSpan.textContent = LANG_NATIVE_NAMES[lang] || lang.toUpperCase();

            const codeSpan = document.createElement('span');
            codeSpan.className = 'lang-option-code';
            codeSpan.textContent = lang.toUpperCase();

            option.appendChild(nameSpan);
            option.appendChild(codeSpan);
            option.addEventListener('click', (e) => {
                e.stopPropagation();
                this.setLang(lang);
                this.closeMenu();
            });
            grid.appendChild(option);
        });

        menu.appendChild(grid);
        document.body.appendChild(menu);
        requestAnimationFrame(() => {
            overlay.classList.add('show');
            menu.classList.add('show');
        });
    },

    closeMenu() {
        const menu = document.getElementById('langMenu');
        const overlay = document.getElementById('langOverlay');
        if (!menu && !overlay) return;
        if (menu) menu.classList.remove('show');
        if (overlay) overlay.classList.remove('show');
        if (this._closeTimer) clearTimeout(this._closeTimer);
        this._closeTimer = setTimeout(() => {
            const m = document.getElementById('langMenu');
            const o = document.getElementById('langOverlay');
            if (m && !m.classList.contains('show')) m.remove();
            if (o && !o.classList.contains('show')) o.remove();
            this._closeTimer = null;
        }, 300);
    }
};

const LiniaTheme = {
    STORAGE_KEY: 'linia_theme',

    getTheme() {
        return document.documentElement.getAttribute('data-theme') === 'dark' ? 'dark' : 'light';
    },

    _syncMetaAndButtons(theme) {
        const isDark = theme === 'dark';
        const meta = document.querySelector('meta[name="theme-color"]');
        if (meta) {
            meta.setAttribute('content', isDark ? '#131528' : '#414283');
        }
        const label = isDark ? i18n.t('theme_light') : i18n.t('theme_dark');
        document.querySelectorAll('.theme-toggle-btn').forEach(btn => {
            btn.setAttribute('aria-pressed', String(isDark));
            btn.setAttribute('aria-label', label);
            btn.setAttribute('title', label);
        });
    },

    setTheme(theme, persist = true) {
        const next = theme === 'dark' ? 'dark' : 'light';
        if (next === 'dark') {
            document.documentElement.setAttribute('data-theme', 'dark');
        } else {
            document.documentElement.removeAttribute('data-theme');
        }
        if (persist) {
            try {
                localStorage.setItem(this.STORAGE_KEY, next);
            } catch (e) {
                // ignore storage errors
            }
        }
        this._syncMetaAndButtons(next);
        document.dispatchEvent(new CustomEvent('linia-theme-changed', { detail: { theme: next } }));
    },

    toggle() {
        this.setTheme(this.getTheme() === 'dark' ? 'light' : 'dark', true);
    },

    init() {
        let initial = this.getTheme();
        try {
            const saved = localStorage.getItem(this.STORAGE_KEY);
            if (saved === 'dark' || saved === 'light') {
                initial = saved;
            }
        } catch (e) {
            // ignore
        }
        this.setTheme(initial, false);

        document.addEventListener('click', (e) => {
            const btn = e.target.closest('.theme-toggle-btn');
            if (!btn) return;
            e.preventDefault();
            this.toggle();
        });

        document.addEventListener('linia-lang-changed', () => {
            this._syncMetaAndButtons(this.getTheme());
        });

        if (window.matchMedia) {
            const mq = window.matchMedia('(prefers-color-scheme: dark)');
            const onMediaChange = (ev) => {
                try {
                    const saved = localStorage.getItem(this.STORAGE_KEY);
                    if (saved === 'dark' || saved === 'light') return;
                } catch (e) {
                    // ignore
                }
                this.setTheme(ev.matches ? 'dark' : 'light', false);
            };
            if (typeof mq.addEventListener === 'function') {
                mq.addEventListener('change', onMediaChange);
            }
        }
    }
};

window.LiniaTheme = LiniaTheme;

document.addEventListener('DOMContentLoaded', () => {
    i18n.init();
    LiniaTheme.init();
});

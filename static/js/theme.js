(function () {
    'use strict';

    var STORAGE_KEY = 'aitdetmapros-theme';
    var ANIMATION_MS = 1050;
    var root = document.documentElement;
    var reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    var themeChangingTimer = null;
    var toggleAnimationTimer = null;

    function getSavedTheme() {
        try {
            var saved = localStorage.getItem(STORAGE_KEY);
            return saved === 'light' || saved === 'dark' ? saved : 'dark';
        } catch (error) {
            return 'dark';
        }
    }

    function applyTheme(theme, announce) {
        root.setAttribute('data-theme', theme);
        root.style.colorScheme = theme;
        document.querySelectorAll('meta[name="theme-color"]').forEach(function (meta) {
            meta.setAttribute('content', theme === 'dark' ? '#08080B' : '#FFF5EB');
        });
        root.classList.add('theme-changing');
        if (themeChangingTimer !== null) {
            window.clearTimeout(themeChangingTimer);
        }
        themeChangingTimer = window.setTimeout(function () {
            root.classList.remove('theme-changing');
            themeChangingTimer = null;
        }, 760);

        var toggle = document.querySelector('.aitdetmapros-theme-toggle');
        if (toggle) {
            toggle.setAttribute('data-current-theme', theme);
            toggle.setAttribute('aria-pressed', String(theme === 'dark'));
            toggle.setAttribute(
                'aria-label',
                theme === 'dark'
                    ? 'Switch to light mode'
                    : 'Switch to dark mode'
            );
        }
        if (announce) {
            document.dispatchEvent(new CustomEvent('aitdetmapros:themechanged', {
                detail: { theme: theme }
            }));
        }
    }

    function saveTheme(theme) {
        try {
            localStorage.setItem(STORAGE_KEY, theme);
        } catch (error) {
            // Theme still applies for this page when storage is unavailable.
        }
    }

    function buildToggle() {
        if (document.querySelector('.aitdetmapros-theme-toggle')) return;

        var button = document.createElement('button');
        button.type = 'button';
        button.className = 'aitdetmapros-theme-toggle theme-toggle';
        button.setAttribute('aria-pressed', 'false');
        button.innerHTML =
            '<span class="theme-toggle-track" aria-hidden="true">' +
                '<span class="theme-celestial">' +
                    '<span class="theme-sun"></span>' +
                    '<span class="theme-moon"></span>' +
                    '<span class="theme-eclipse"></span>' +
                    '<span class="theme-star theme-star-one"></span>' +
                    '<span class="theme-star theme-star-two"></span>' +
                    '<span class="theme-star theme-star-three"></span>' +
                '</span>' +
            '</span>';
        button.addEventListener('click', function () {
            var current = root.getAttribute('data-theme') === 'light' ? 'light' : 'dark';
            var next = current === 'dark' ? 'light' : 'dark';
            var directionClass = next === 'light' ? 'is-returning' : 'is-eclipsing';

            if (reducedMotion) {
                applyTheme(next, true);
                saveTheme(next);
                button.classList.remove('is-eclipsing', 'is-returning');
                return;
            }

            // Restart the icon animation on every click without delaying the theme change.
            button.classList.remove('is-eclipsing', 'is-returning');
            void button.offsetWidth;
            button.classList.add('is-eclipsing', directionClass);

            applyTheme(next, true);
            saveTheme(next);

            if (toggleAnimationTimer !== null) {
                window.clearTimeout(toggleAnimationTimer);
            }
            toggleAnimationTimer = window.setTimeout(function () {
                button.classList.remove('is-eclipsing', 'is-returning');
                toggleAnimationTimer = null;
            }, ANIMATION_MS);
        });

        document.body.appendChild(button);
        applyTheme(getSavedTheme(), false);
    }

    applyTheme(getSavedTheme(), false);

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', buildToggle, { once: true });
    } else {
        buildToggle();
    }

    window.addEventListener('storage', function (event) {
        if (event.key !== STORAGE_KEY) return;
        applyTheme(getSavedTheme(), false);
    });
})();

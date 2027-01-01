(function () {
    'use strict';

    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const root = document.documentElement;
    root.classList.add('motion-ready');

    function keepHomepageAtTop() {
        if (!document.querySelector('.home-wrapper')) return;
        if ('scrollRestoration' in history) {
            history.scrollRestoration = 'manual';
        }
        if (window.location.hash) return;
        window.scrollTo(0, 0);
        window.addEventListener('pageshow', function () {
            window.requestAnimationFrame(function () {
                window.scrollTo(0, 0);
            });
        });
    }

    function addClass(selector, className) {
        document.querySelectorAll(selector).forEach(function (element) {
            element.classList.add(...className.split(/\s+/).filter(Boolean));
        });
    }

    addClass(
        '.primary-button, .secondary-button, .auth-button, .nav-button, ' +
        '.pink-button, .danger-button, .delete-button, .verify-button, ' +
        '.edit-button, .cancel-button, .machine-danger-button',
        'motion-magnetic'
    );
    addClass(
        '.machine-card, .machine-form-card, .machine-report-card, ' +
        '.glass-card, .stat-card, .table-card, .filter-card, .form-card, ' +
        '.auth-card, .profile-card',
        'motion-card-stack'
    );
    addClass(
        '.machine-card, .machine-form-card, .machine-report-card, ' +
        '.glass-card, .stat-card, .table-card, .filter-card, .form-card',
        'motion-tilt'
    );
    addClass(
        '.nav-links a, .side-link, .role-section-card',
        'motion-pill'
    );
    addClass(
        '.nav-profile-dropdown',
        'motion-menu'
    );
    addClass(
        '.nav-user-avatar, .profile-avatar',
        'motion-avatar'
    );
    addClass(
        '.machine-card, .machine-form-card',
        'motion-plus'
    );
    addClass(
        '.machine-field-error, .error, .error-text, .auth-errors',
        'motion-error'
    );
    addClass(
        'input[type="checkbox"]',
        'motion-checkbox motion-squash'
    );
    addClass(
        '.search-input, input[name="search"]',
        'motion-search'
    );
    addClass(
        'button[type="submit"], .primary-button, .auth-button',
        'motion-progress'
    );

    document.querySelectorAll('.machine-profile-rating-score strong, .machine-count-row strong').forEach(function (element) {
        element.classList.add('motion-number');
    });

    function enhanceTextSwap() {
        document.querySelectorAll(
            '.nav-button, .home-primary-button, .home-secondary-button'
        ).forEach(function (element) {
            if (element.dataset.swapEnhanced) return;
            element.dataset.swapEnhanced = 'true';
            const label = element.textContent.trim();
            element.setAttribute('aria-label', element.getAttribute('aria-label') || label);
            element.style.display = 'inline-grid';
            element.innerHTML =
                '<span aria-hidden="true">' + label + '</span>' +
                '<span aria-hidden="true">' + label + '</span>';
            element.classList.add('motion-swap-text');
        });
    }

    function enhanceRoleSelector() {
        document.querySelectorAll('select[name="role"]:not([disabled])').forEach(function (select) {
            if (select.dataset.roleEnhanced) return;
            select.dataset.roleEnhanced = 'true';

            const wrapper = document.createElement('div');
            wrapper.className = 'role-selector';
            const trigger = document.createElement('button');
            trigger.type = 'button';
            trigger.className = 'role-selector-trigger';
            trigger.setAttribute('aria-haspopup', 'listbox');
            trigger.setAttribute('aria-expanded', 'false');

            const menu = document.createElement('div');
            menu.className = 'role-selector-menu';
            menu.setAttribute('role', 'listbox');
            menu.hidden = true;

            const label = document.querySelector('label[for="' + select.id + '"]');
            if (label) {
                if (!label.id) label.id = select.id + '-label';
                trigger.setAttribute('aria-labelledby', label.id);
            }

            const options = Array.from(select.options).map(function (option) {
                const item = document.createElement('button');
                item.type = 'button';
                item.className = 'role-selector-option';
                item.setAttribute('role', 'option');
                item.dataset.value = option.value;
                item.setAttribute('aria-selected', String(option.value === select.value));

                const icon = document.createElement('span');
                icon.className = 'role-selector-icon';
                icon.setAttribute('aria-hidden', 'true');
                icon.textContent = option.value === 'Maintenance Technician' ? '🔧' : '⚙';

                const copy = document.createElement('span');
                copy.className = 'role-selector-copy';
                const title = document.createElement('strong');
                title.textContent = option.textContent;
                const description = document.createElement('small');
                description.textContent = option.value === 'Maintenance Technician'
                    ? 'Manage machines, recordings, and trained models'
                    : 'Test machines and review analysis results';
                copy.append(title, description);

                item.append(icon, copy);
                menu.appendChild(item);
                return item;
            });

            function sync() {
                const selected = select.options[select.selectedIndex];
                trigger.textContent = '';
                const icon = document.createElement('span');
                icon.className = 'role-selector-icon';
                icon.setAttribute('aria-hidden', 'true');
                icon.textContent = select.value === 'Maintenance Technician' ? '🔧' : '⚙';
                const copy = document.createElement('span');
                copy.className = 'role-selector-copy';
                const title = document.createElement('strong');
                title.textContent = selected ? selected.textContent : 'Choose a role';
                const description = document.createElement('small');
                description.textContent = select.value === 'Maintenance Technician'
                    ? 'Manage machines, recordings, and trained models'
                    : 'Test machines and review analysis results';
                copy.append(title, description);
                trigger.append(icon, copy);
                trigger.insertAdjacentHTML(
                    'beforeend',
                    '<span class="role-selector-chevron" aria-hidden="true">⌄</span>'
                );
                options.forEach(function (item) {
                    item.setAttribute(
                        'aria-selected',
                        String(item.dataset.value === select.value)
                    );
                });
            }

            function close() {
                menu.hidden = true;
                trigger.setAttribute('aria-expanded', 'false');
            }

            function open() {
                menu.hidden = false;
                trigger.setAttribute('aria-expanded', 'true');
                const selected = options.find(function (item) {
                    return item.dataset.value === select.value;
                });
                (selected || options[0]).focus();
            }

            trigger.addEventListener('click', function () {
                if (menu.hidden) open();
                else close();
            });
            trigger.addEventListener('keydown', function (event) {
                if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
                    event.preventDefault();
                    open();
                }
            });
            menu.addEventListener('keydown', function (event) {
                const current = options.indexOf(document.activeElement);
                if (event.key === 'Escape') {
                    event.preventDefault();
                    close();
                    trigger.focus();
                } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
                    event.preventDefault();
                    const step = event.key === 'ArrowDown' ? 1 : -1;
                    options[(current + step + options.length) % options.length].focus();
                } else if (event.key === 'Home' || event.key === 'End') {
                    event.preventDefault();
                    options[event.key === 'Home' ? 0 : options.length - 1].focus();
                }
            });
            options.forEach(function (item) {
                item.addEventListener('click', function () {
                    select.value = item.dataset.value;
                    select.dispatchEvent(new Event('change', { bubbles: true }));
                    sync();
                    close();
                    trigger.focus();
                });
            });
            select.addEventListener('change', sync);
            document.addEventListener('pointerdown', function (event) {
                if (!wrapper.contains(event.target)) close();
            });

            select.parentNode.insertBefore(wrapper, select);
            wrapper.append(select, trigger, menu);
            select.classList.add('role-native');
            select.tabIndex = -1;
            select.setAttribute('aria-hidden', 'true');
            sync();
        });
    }

    function enhanceInputClear() {
        document.querySelectorAll(
            'input[type="text"].form-input, input[type="email"].form-input, ' +
            'input[type="tel"].form-input, input[type="search"], .search-input'
        ).forEach(function (input) {
            if (input.dataset.clearEnhanced) return;
            input.dataset.clearEnhanced = 'true';
            const wrapper = document.createElement('span');
            wrapper.className = 'motion-clear-wrap';
            input.parentNode.insertBefore(wrapper, input);
            wrapper.appendChild(input);

            const clear = document.createElement('button');
            clear.type = 'button';
            clear.className = 'motion-clear-button';
            clear.setAttribute('aria-label', 'Clear input');
            clear.textContent = '×';
            clear.hidden = true;
            wrapper.appendChild(clear);

            function sync() {
                const hasValue = Boolean(input.value);
                wrapper.classList.toggle('has-value', hasValue);
                clear.hidden = !hasValue;
                clear.tabIndex = hasValue ? 0 : -1;
            }
            input.addEventListener('input', sync);
            clear.addEventListener('click', function () {
                input.value = '';
                input.dispatchEvent(new Event('input', { bubbles: true }));
                input.focus();
                sync();
            });
            sync();
        });
    }

    function enhanceImageSkeletons() {
        document.querySelectorAll('img').forEach(function (image) {
            if (image.dataset.skeletonEnhanced) return;
            image.dataset.skeletonEnhanced = 'true';
            let target = image.closest('.nav-user-avatar, .profile-avatar');
            if (!target) {
                target = document.createElement('span');
                target.className = 'motion-skeleton';
                image.parentNode.insertBefore(target, image);
                target.appendChild(image);
            }
            target.classList.add('motion-skeleton');
            function loaded() {
                target.classList.add('is-loaded');
            }
            image.addEventListener('load', loaded, { once: true });
            if (image.complete) loaded();
        });
    }

    function enhanceMagnetic() {
        if (reducedMotion) return;
        document.querySelectorAll('.motion-magnetic').forEach(function (element) {
            element.addEventListener('pointermove', function (event) {
                const rect = element.getBoundingClientRect();
                const x = event.clientX - rect.left - rect.width / 2;
                const y = event.clientY - rect.top - rect.height / 2;
                element.style.setProperty('--magnetic-x', (x * .16).toFixed(2) + 'px');
                element.style.setProperty('--magnetic-y', (y * .16).toFixed(2) + 'px');
            });
            element.addEventListener('pointerleave', function () {
                element.style.setProperty('--magnetic-x', '0px');
                element.style.setProperty('--magnetic-y', '0px');
            });
        });
    }

    function enhanceTilt() {
        if (reducedMotion) return;
        document.querySelectorAll('.motion-tilt').forEach(function (element) {
            let previous = null;
            element.addEventListener('pointermove', function (event) {
                const rect = element.getBoundingClientRect();
                const x = (event.clientX - rect.left) / rect.width - .5;
                const y = (event.clientY - rect.top) / rect.height - .5;
                const now = performance.now();
                const velocity = previous
                    ? Math.min(
                        1.5,
                        Math.hypot(
                            event.clientX - previous.x,
                            event.clientY - previous.y
                        ) / Math.max(1, now - previous.time) * 16
                    )
                    : 0;
                previous = {
                    x: event.clientX,
                    y: event.clientY,
                    time: now,
                };
                element.style.setProperty('--tilt-x', (-y * 5).toFixed(2) + 'deg');
                element.style.setProperty('--tilt-y', (x * 7).toFixed(2) + 'deg');
                element.style.setProperty('--tilt-v', (x * velocity * .35).toFixed(2) + 'deg');
            });
            element.addEventListener('pointerleave', function () {
                previous = null;
                element.style.setProperty('--tilt-x', '0deg');
                element.style.setProperty('--tilt-y', '0deg');
                element.style.setProperty('--tilt-v', '0deg');
            });
        });
    }

    function enhanceHoldConfirmation() {
        document.querySelectorAll(
            '.machine-danger-button, .danger-button, .delete-button, ' +
            '.machine-delete-link'
        ).forEach(function (element) {
            element.classList.add('motion-hold');
            let timer = null;
            let frame = null;
            let start = 0;
            function cancel() {
                if (timer) clearTimeout(timer);
                if (frame) cancelAnimationFrame(frame);
                timer = null;
                frame = null;
                element.classList.remove('is-holding');
                element.style.setProperty('--hold-progress', '0');
            }
            function begin(event) {
                if (
                    event.type === 'keydown'
                    && ![' ', 'Enter'].includes(event.key)
                ) return;
                if (event.type === 'keydown') event.preventDefault();
                if (event.pointerType === 'mouse' && event.button !== 0) return;
                start = performance.now();
                element.classList.add('is-holding');
                function updateProgress(now) {
                    const progress = Math.min(1, (now - start) / 650);
                    element.style.setProperty('--hold-progress', progress.toFixed(3));
                    if (progress < 1) frame = requestAnimationFrame(updateProgress);
                }
                frame = requestAnimationFrame(updateProgress);
                timer = setTimeout(function () {
                    if (frame) cancelAnimationFrame(frame);
                    frame = null;
                    element.dataset.holdComplete = 'true';
                    element.classList.remove('is-holding');
                    element.classList.add('is-held');
                    element.style.setProperty('--hold-progress', '1');
                    element.click();
                    setTimeout(function () {
                        element.classList.remove('is-held');
                        element.style.setProperty('--hold-progress', '0');
                    }, 500);
                }, 650);
            }
            element.addEventListener('pointerdown', begin);
            element.addEventListener('pointerup', cancel);
            element.addEventListener('pointercancel', cancel);
            element.addEventListener('pointerleave', cancel);
            element.addEventListener('keydown', begin);
            element.addEventListener('keyup', cancel);
            element.addEventListener('click', function (event) {
                if (element.dataset.holdComplete === 'true') {
                    element.dataset.holdComplete = 'false';
                    return;
                }
                event.preventDefault();
                event.stopPropagation();
            }, true);
        });
    }

    function enhanceMenus() {
        document.querySelectorAll('.nav-profile-menu').forEach(function (menu) {
            const summary = menu.querySelector(':scope > summary');
            if (summary) {
                summary.addEventListener('click', function (event) {
                    event.preventDefault();
                    menu.open = !menu.open;
                });
            }
            document.addEventListener('pointerdown', function (event) {
                if (!menu.contains(event.target)) menu.open = false;
            });
            menu.addEventListener('toggle', function () {
                const rect = menu.getBoundingClientRect();
                const isRight = rect.left > window.innerWidth / 2;
                menu.style.setProperty('--menu-origin-x', isRight ? '92%' : '8%');
                menu.style.setProperty('--menu-origin-y', '0%');
                menu.dataset.origin = rect.left > window.innerWidth / 2 ? 'right' : 'left';
                const arrow = menu.querySelector('.nav-profile-arrow');
                if (arrow) arrow.textContent = menu.open ? '×' : '⌄';
            });
        });
    }

    function enhanceNumberPop() {
        if (!('IntersectionObserver' in window)) return;
        const observer = new IntersectionObserver(function (entries) {
            entries.forEach(function (entry) {
                if (!entry.isIntersecting) return;
                entry.target.classList.add('is-popping');
                observer.unobserve(entry.target);
            });
        }, { threshold: .35 });
        document.querySelectorAll('.motion-number').forEach(function (element) {
            observer.observe(element);
        });
    }

    function enhanceProgress() {
        document.querySelectorAll('form').forEach(function (form) {
            form.addEventListener('submit', function (event) {
                if (event.defaultPrevented) return;
                const button = form.querySelector('button[type="submit"]');
                if (!button || button.disabled) return;
                button.classList.add('is-progressing');
                button.disabled = true;
                const label = button.textContent;
                button.dataset.motionLabel = label;
                button.textContent = 'Working…';
                setTimeout(function () {
                    if (!document.contains(button)) return;
                    button.classList.remove('is-progressing');
                    button.disabled = false;
                    button.textContent = button.dataset.motionLabel || label;
                }, 2500);
            });
        });
    }

    function enhanceSuccess() {
        window.addEventListener('motion:success', function (event) {
            const element = event.detail && event.detail.element;
            if (!element) return;
            element.classList.add('motion-success');
            setTimeout(function () {
                element.classList.remove('motion-success');
            }, 900);
        });
    }

    keepHomepageAtTop();
    enhanceInputClear();
    enhanceImageSkeletons();
    enhanceMagnetic();
    enhanceTilt();
    enhanceHoldConfirmation();
    enhanceMenus();
    enhanceNumberPop();
    enhanceProgress();
    enhanceTextSwap();
    enhanceRoleSelector();
    enhanceSuccess();

    document.addEventListener('DOMContentLoaded', function () {
        enhanceInputClear();
        enhanceImageSkeletons();
    });
})();

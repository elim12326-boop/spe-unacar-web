(() => {
    const getPageId = () => {
        const file = window.location.pathname.split('/').pop() || 'index.html';
        return file.replace(/\.html$/i, '') || 'index';
    };

    const EDITABLE_TEXT_SELECTORS = [
        '.hero-badge',
        '.hero-title-main',
        '.hero-title .accent-spe',
        '.hero-desc',
        '.hero-photo-badge',
        '.hero-photo-caption',
        '.page-hero-tag',
        '.page-hero-title',
        '.page-hero-desc',
        '.metric-tag',
        '.metric-number',
        '.metric-desc',
        '.section-tag',
        '.section-title',
        '.section-subtitle',
        '.section-lead',
        '.highlight-item h3',
        '.highlight-item p',
        '.ally-pill',
        '.cta-banner h2',
        '.cta-banner p',
        '.welcome-quote',
        '.welcome-author',
        '.mv-card h2',
        '.mv-card p',
        '.pillar-card h3',
        '.pillar-card p',
        '.board-role',
        '.board-name',
        '.board-area',
        '.board-mail-text',
        '.badge-activity',
        '.activity-title',
        '.activity-desc',
        '.activity-aliados',
        '.partner-title',
        '.partner-desc',
        '.partner-tag',
        '.partner-meta',
        '.footer-brand',
        '.footer-copy'
    ];

    const ACTIVITY_CATEGORIES = [
        { value: 'formacion', label: 'Formación' },
        { value: 'competencia', label: 'Competencia' },
        { value: 'comunidad', label: 'Comunidad' },
        { value: 'experiencia', label: 'Experiencia' },
        { value: 'practica', label: 'Práctica' },
        { value: 'dialogo', label: 'Diálogo' }
    ];

    const DEFAULT_BOARD_AREAS = [
        { id: 'presidencia', idx: 0, role: 'Presidencia', leader: 'Ezequías Morales Hernández', area: 'Dirección general y representación institucional' },
        { id: 'vicepresidencia', idx: 1, role: 'Vicepresidencia', leader: 'Leidy Landero Franco', area: 'Coordinación operativa y vinculación' },
        { id: 'secretaria', idx: 2, role: 'Secretaría', leader: 'Johanzy Yerenia Ríos Urbina', area: 'Documentación, actas y seguimiento' },
        { id: 'tesoreria', idx: 3, role: 'Tesorería', leader: 'Elim Poot Carrillo', area: 'Administración financiera y recursos' },
        { id: 'membership', idx: 4, role: 'Membership', leader: 'Erick Josué Pérez Sánchez', area: 'Registro, altas y atención a miembros' }
    ];

    const pageId = getPageId();
    const activeTeamArea = pageId === 'equipo'
        ? (new URLSearchParams(window.location.search).get('area') || 'presidencia').trim() || 'presidencia'
        : '';
    const teamListKey = pageId === 'equipo' ? `equipo::team::${activeTeamArea}` : '';
    const textElements = new Map();
    const imageTargets = new Map();
    const galleryTargets = new Map();
    const linkTargets = new Map();
    let loadedContent = { texts: {}, images: {}, galleries: {}, links: {}, custom_items: {}, custom_activities: [], hidden_activities: [] };

    const escHtml = (s) => String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

    const buildCustomSectionCard = (listKey, item) => {
        if (listKey === 'index::metrics') {
            const el = document.createElement('div');
            el.className = 'metric-card spe-custom-item';
            el.dataset.customList = listKey;
            el.dataset.customItemId = item.id;
            el.style.position = 'relative';
            el.innerHTML = `
                <span class="metric-tag" data-ci-field="tag">${escHtml(item.tag || 'Nuevo Dato')}</span>
                <div class="metric-number" data-ci-field="number">${escHtml(item.number || '+10')}</div>
                <div class="metric-desc" data-ci-field="desc">${escHtml(item.desc || 'Descripción breve')}</div>
            `;
            return el;
        }
        if (listKey === 'index::highlights') {
            const el = document.createElement('div');
            el.className = 'highlight-item spe-custom-item';
            el.dataset.customList = listKey;
            el.dataset.customItemId = item.id;
            el.style.position = 'relative';
            el.innerHTML = `
                <div class="highlight-icon" aria-hidden="true">
                    <svg fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2"><path stroke-linecap="round" stroke-linejoin="round" d="M13 10V3L4 14h7v7l9-11h-7z"/></svg>
                </div>
                <div>
                    <h3 data-ci-field="title">${escHtml(item.title || 'Nuevo Eje Estratégico')}</h3>
                    <p data-ci-field="desc">${escHtml(item.desc || 'Haz clic aquí para describir este eje del capítulo.')}</p>
                </div>
            `;
            return el;
        }
        if (listKey === 'index::allies') {
            const el = document.createElement('div');
            el.className = 'ally-pill spe-custom-item';
            el.dataset.customList = listKey;
            el.dataset.customItemId = item.id;
            el.style.position = 'relative';
            el.innerHTML = `<span data-ci-field="name">${escHtml(item.name || 'Nuevo Aliado')}</span>`;
            return el;
        }
        if (listKey === 'nosotros::pillars') {
            const el = document.createElement('article');
            el.className = 'pillar-card spe-custom-item';
            el.dataset.customList = listKey;
            el.dataset.customItemId = item.id;
            el.style.position = 'relative';
            el.innerHTML = `
                <span class="pillar-num" data-ci-field="num">${escHtml(item.num || '07')}</span>
                <h3 data-ci-field="title">${escHtml(item.title || 'Nuevo Pilar')}</h3>
                <p data-ci-field="desc">${escHtml(item.desc || 'Haz clic aquí para describir este valor institucional.')}</p>
            `;
            return el;
        }
        if (listKey === 'nosotros::board' || listKey.startsWith('equipo::team::')) {
            const isBoard = listKey === 'nosotros::board';
            const el = document.createElement('article');
            el.className = 'board-card spe-custom-item';
            el.dataset.customList = listKey;
            el.dataset.customItemId = item.id;
            el.style.position = 'relative';
            const initials = (item.name || 'NI').split(/\s+/).slice(0, 2).map((w) => w[0] || '').join('').toUpperCase() || 'NI';
            const photoHtml = item.photo ? `<img src="${escHtml(item.photo)}" alt="${escHtml(item.name || 'Integrante')}">` : '';
            const teamBtnHtml = isBoard
                ? `<a href="equipo.html?area=${encodeURIComponent(item.id)}" class="board-team-btn">
                        <svg fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" d="M17 20h5v-2a3 3 0 00-5.356-1.857M17 20H7m10 0v-2c0-.656-.126-1.283-.356-1.857M7 20H2v-2a3 3 0 015.356-1.857M7 20v-2c0-.656.126-1.283.356-1.857m0 0a5.002 5.002 0 019.288 0M15 7a3 3 0 11-6 0 3 3 0 016 0z"/></svg>
                        Equipo de trabajo
                    </a>`
                : '';
            el.innerHTML = `
                <div class="board-card-banner" aria-hidden="true"></div>
                <div class="board-card-body">
                    <div class="board-avatar">${initials}${photoHtml}</div>
                    <span class="board-role" data-ci-field="role">${escHtml(item.role || (isBoard ? 'Coordinación' : 'Colaborador'))}</span>
                    <div class="board-name" data-ci-field="name">${escHtml(item.name || 'Nuevo Integrante')}</div>
                    <p class="board-area" data-ci-field="area">${escHtml(item.area || 'Descripción de responsabilidades')}</p>
                    ${teamBtnHtml}
                    <div class="board-contact-wrap">
                        <span class="board-mail-text" data-ci-field="mail">${escHtml(item.mail || 'correo@mail.unacar.mx')}</span>
                        <a href="mailto:${escHtml(item.mail || 'correo@mail.unacar.mx')}" class="board-mail-btn">
                            <svg fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" d="M3 8l7.89 5.26a2 2 0 002.22 0L21 8M5 19h14a2 2 0 002-2V7a2 2 0 00-2-2H5a2 2 0 00-2 2v10a2 2 0 002 2z"/></svg>
                            Enviar correo
                        </a>
                    </div>
                </div>
            `;
            return el;
        }
        return null;
    };

    const wireSliderControls = (box) => {
        const slider = box?.querySelector('.photo-slider');
        if (!slider) return;
        const counter = box.querySelector('.photo-counter');
        const updateCounter = () => {
            const imgs = slider.querySelectorAll('img');
            if (!counter) return;
            if (imgs.length <= 1) {
                counter.style.display = 'none';
                return;
            }
            counter.style.display = '';
            const idx = Math.round(slider.scrollLeft / Math.max(slider.clientWidth, 1)) + 1;
            counter.textContent = `${Math.min(Math.max(idx, 1), imgs.length)} / ${imgs.length}`;
        };
        slider.addEventListener('scroll', updateCounter, { passive: true });
        box.querySelectorAll('.photo-nav-btn').forEach((btn) => {
            btn.addEventListener('click', () => {
                const dir = Number(btn.dataset.direction || 1);
                const w = slider.clientWidth;
                const max = slider.scrollWidth - w;
                if (dir > 0 && slider.scrollLeft >= max - 4) slider.scrollTo({ left: 0, behavior: 'smooth' });
                else if (dir < 0 && slider.scrollLeft <= 4) slider.scrollTo({ left: max, behavior: 'smooth' });
                else slider.scrollBy({ left: dir * w, behavior: 'smooth' });
            });
        });
        updateCounter();
    };

    const buildCustomActivityCard = (act) => {
        const card = document.createElement('article');
        card.className = 'activity-card spe-custom-activity';
        card.dataset.category = act.category || 'formacion';
        card.dataset.customActId = act.id;
        const photos = Array.isArray(act.photos) && act.photos.length > 0
            ? act.photos
            : [{ src: 'static/fotos/04_Actividades_Realizadas/02_Conferencias_Tecnicas/Conferencias_Tecnicas1.jpeg', alt: act.title || 'Actividad SPE' }];
        const imgsHtml = photos
            .map((p) => `<img src="${p.src}" alt="${(p.alt || '').replace(/"/g, '&quot;')}" loading="lazy">`)
            .join('');
        card.innerHTML = `
            <div class="activity-img-box">
                <button type="button" class="photo-nav-btn prev" data-direction="-1" aria-label="Foto anterior">‹</button>
                <div class="photo-slider">${imgsHtml}</div>
                <button type="button" class="photo-nav-btn next" data-direction="1" aria-label="Foto siguiente">›</button>
                <span class="photo-counter" aria-hidden="true">1 / ${photos.length}</span>
            </div>
            <div class="activity-body">
                <div>
                    <span class="badge-activity">${act.badge || 'Formación'}</span>
                    <h2 class="activity-title">${act.title || 'Nueva Actividad'}</h2>
                    <p class="activity-desc">${act.desc || 'Haz clic aquí para describir esta actividad.'}</p>
                </div>
                <div class="activity-aliados">${act.allies || 'SPE UNACAR'}</div>
            </div>
        `;
        wireSliderControls(card.querySelector('.activity-img-box'));
        return card;
    };

    const collectEditableElements = () => {
        if (pageId === 'admin' || pageId === 'unete') return;

        if (pageId === 'actividades') {
            document.querySelectorAll('.activities-grid .activity-card:not(.spe-custom-activity)').forEach((card, idx) => {
                card.dataset.defaultActIdx = String(idx);
            });
        }

        // 1. Text elements
        EDITABLE_TEXT_SELECTORS.forEach((selector) => {
            const nodes = document.querySelectorAll(selector);
            nodes.forEach((el, idx) => {
                if (el.closest('.spe-custom-activity')) return;
                if (el.querySelector('a[href^="mailto:"]')) return;
                const scope = el.closest('footer')
                    ? 'global'
                    : (pageId === 'equipo' ? `equipo::${activeTeamArea}` : pageId);
                const key = `${scope}::${selector}::${idx}`;
                el.dataset.speEditable = key;
                textElements.set(key, el);
            });
        });

        // 2. Single images (Hero photo & Board avatars)
        const heroImg = document.querySelector('.hero-photo-box img');
        if (heroImg) {
            const key = `${pageId}::hero_photo`;
            imageTargets.set(key, { type: 'img', el: heroImg, container: heroImg.closest('.hero-photo-box') });
        }

        document.querySelectorAll('.board-avatar').forEach((avatar, idx) => {
            const key = `${pageId}::board_avatar::${idx}`;
            imageTargets.set(key, { type: 'avatar', el: avatar, container: avatar });
        });

        // 3. Original activity photo galleries
        document.querySelectorAll('.activity-img-box').forEach((box, idx) => {
            if (box.closest('.spe-custom-activity')) return;
            const slider = box.querySelector('.photo-slider');
            if (!slider) return;
            const key = `${pageId}::gallery::${idx}`;
            galleryTargets.set(key, { box, slider });
        });

        // 4. Footer official & social links (global across all pages)
        const footerMail = document.querySelector('footer a[href^="mailto:"]');
        if (footerMail) {
            linkTargets.set('global::footer_email', footerMail);
        }
        document.querySelectorAll('footer .footer-links-column a[target="_blank"]').forEach((a, idx) => {
            linkTargets.set(`global::footer_social::${idx}`, a);
        });
    };

    const applySavedContent = (content) => {
        if (!content || typeof content !== 'object') return;
        loadedContent = {
            texts: content.texts || {},
            images: content.images || {},
            galleries: content.galleries || {},
            links: content.links || {},
            custom_items: content.custom_items && typeof content.custom_items === 'object' ? content.custom_items : {},
            custom_activities: Array.isArray(content.custom_activities) ? content.custom_activities : [],
            hidden_activities: Array.isArray(content.hidden_activities) ? content.hidden_activities : []
        };

        // Apply texts
        textElements.forEach((el, key) => {
            if (typeof loadedContent.texts[key] === 'string') {
                el.textContent = loadedContent.texts[key];
                if (el.classList.contains('board-mail-text')) {
                    const btn = el.closest('.board-contact-wrap')?.querySelector('.board-mail-btn');
                    if (btn) btn.href = `mailto:${loadedContent.texts[key].trim()}`;
                }
            }
        });

        // Apply footer social & official links + custom footer links
        linkTargets.forEach((a, key) => {
            const saved = loadedContent.links[key];
            if (saved && saved.label && saved.href) {
                a.textContent = saved.label;
                a.href = saved.href;
            }
        });

        const footerCols = document.querySelectorAll('footer .footer-links-column');
        const officialCol = footerCols[footerCols.length - 1];
        const savedFooterLinks = loadedContent.custom_items['global::footer_links'];
        if (officialCol && Array.isArray(savedFooterLinks)) {
            savedFooterLinks.forEach((item) => {
                if (!item || !item.label || !item.href) return;
                const a = document.createElement('a');
                a.href = item.href;
                a.target = '_blank';
                a.rel = 'noopener noreferrer';
                a.textContent = item.label;
                a.dataset.customLinkId = item.id;
                officialCol.appendChild(a);
            });
        }

        // Render Equipo de Trabajo page (equipo.html)
        if (pageId === 'equipo') {
            const areas = DEFAULT_BOARD_AREAS.map((a) => ({
                id: a.id,
                role: loadedContent.texts[`nosotros::.board-role::${a.idx}`] || a.role,
                leader: loadedContent.texts[`nosotros::.board-name::${a.idx}`] || a.leader,
                area: loadedContent.texts[`nosotros::.board-area::${a.idx}`] || a.area
            }));
            const customBoard = loadedContent.custom_items['nosotros::board'];
            if (Array.isArray(customBoard)) {
                customBoard.forEach((b) => {
                    if (!b || !b.id) return;
                    areas.push({
                        id: b.id,
                        role: b.role || 'Coordinación',
                        leader: b.name || 'Coordinador',
                        area: b.area || 'Área de responsabilidad'
                    });
                });
            }

            const currentArea = areas.find((a) => a.id === activeTeamArea) || areas[0];
            const tabsEl = document.getElementById('team-area-tabs');
            if (tabsEl) {
                tabsEl.innerHTML = '';
                areas.forEach((a) => {
                    const link = document.createElement('a');
                    link.href = `equipo.html?area=${encodeURIComponent(a.id)}`;
                    link.className = `team-area-tab${a.id === currentArea.id ? ' active' : ''}`;
                    link.setAttribute('role', 'tab');
                    link.setAttribute('aria-selected', a.id === currentArea.id ? 'true' : 'false');
                    link.textContent = a.role;
                    tabsEl.appendChild(link);
                });
            }

            const bcEl = document.getElementById('team-breadcrumb-area');
            const titleEl = document.getElementById('team-hero-title');
            const descEl = document.getElementById('team-hero-desc');
            const leaderTagEl = document.getElementById('team-leader-tag');
            const secTitleEl = document.getElementById('team-section-title');
            if (bcEl) bcEl.textContent = `Equipo de ${currentArea.role}`;
            if (titleEl && !loadedContent.texts[`equipo::${activeTeamArea}::.page-hero-title::0`]) {
                titleEl.textContent = `Equipo de ${currentArea.role}`;
            }
            if (descEl && !loadedContent.texts[`equipo::${activeTeamArea}::.page-hero-desc::0`]) {
                descEl.textContent = `${currentArea.area}. Conoce a los integrantes que colaboran junto a ${currentArea.leader}.`;
            }
            if (leaderTagEl && !loadedContent.texts[`equipo::${activeTeamArea}::.section-tag::0`]) {
                leaderTagEl.textContent = `Coordinación: ${currentArea.leader}`;
            }
            if (secTitleEl && !loadedContent.texts[`equipo::${activeTeamArea}::.section-subtitle::0`]) {
                secTitleEl.textContent = `Integrantes — ${currentArea.role}`;
            }
            document.title = `SPE UNACAR — Equipo de ${currentArea.role}`;

            const teamGrid = document.getElementById('team-members-grid');
            const emptyState = document.getElementById('team-empty-state');
            if (teamGrid) {
                teamGrid.innerHTML = '';
                const teamItems = loadedContent.custom_items[teamListKey];
                if (Array.isArray(teamItems) && teamItems.length > 0) {
                    teamItems.forEach((item) => {
                        const node = buildCustomSectionCard(teamListKey, item);
                        if (node) teamGrid.appendChild(node);
                    });
                    if (emptyState) emptyState.style.display = 'none';
                } else if (emptyState) {
                    emptyState.style.display = 'block';
                }
            }
        }

        // Render saved custom cards for Inicio & Nosotros
        const sectionMounts = [
            { key: 'index::metrics', sel: '.metrics-grid', page: 'index' },
            { key: 'index::highlights', sel: '.about-highlights', page: 'index' },
            { key: 'index::allies', sel: '.allies-strip', page: 'index' },
            { key: 'nosotros::pillars', sel: '.pillars-grid', page: 'nosotros' },
            { key: 'nosotros::board', sel: '.board-grid', page: 'nosotros' }
        ];
        sectionMounts.forEach(({ key, sel, page }) => {
            if (pageId !== page) return;
            const container = document.querySelector(sel);
            const items = loadedContent.custom_items[key];
            if (!container || !Array.isArray(items)) return;
            items.forEach((item) => {
                const node = buildCustomSectionCard(key, item);
                if (node) container.appendChild(node);
            });
        });

        // Apply single images & board avatars
        imageTargets.forEach((target, key) => {
            const url = loadedContent.images[key];
            if (!url) return;
            if (target.type === 'img') {
                target.el.src = url;
            } else if (target.type === 'avatar') {
                let img = target.el.querySelector('img');
                if (!img) {
                    img = document.createElement('img');
                    img.alt = target.el.getAttribute('aria-label') || 'Foto de integrante';
                    img.onerror = function () {
                        this.onerror = null;
                        this.remove();
                    };
                    target.el.appendChild(img);
                }
                img.src = url;
            }
        });

        // Apply original activity galleries
        galleryTargets.forEach((target, key) => {
            const list = loadedContent.galleries[key];
            if (!Array.isArray(list) || list.length === 0) return;

            target.slider.innerHTML = '';
            list.forEach((item) => {
                if (!item || !item.src) return;
                const img = document.createElement('img');
                img.src = item.src;
                img.alt = item.alt || 'Actividad SPE UNACAR';
                img.loading = 'lazy';
                target.slider.appendChild(img);
            });

            const counter = target.box.querySelector('.photo-counter');
            if (counter) {
                counter.textContent = `1 / ${list.length}`;
                counter.style.display = list.length > 1 ? '' : 'none';
            }
        });

        // Render custom activities & hide deleted default activities on actividades.html
        if (pageId === 'actividades') {
            const grid = document.querySelector('.activities-grid');
            if (grid) {
                loadedContent.hidden_activities.forEach((idx) => {
                    const card = grid.querySelector(`.activity-card[data-default-act-idx="${idx}"]`);
                    if (card) card.style.display = 'none';
                });

                loadedContent.custom_activities.forEach((act) => {
                    const card = buildCustomActivityCard(act);
                    grid.prepend(card);
                });
            }
        }
    };

    const showToast = (message) => {
        let toast = document.getElementById('spe-editor-toast');
        if (!toast) {
            toast = document.createElement('div');
            toast.id = 'spe-editor-toast';
            toast.className = 'spe-editor-toast';
            toast.setAttribute('role', 'status');
            document.body.appendChild(toast);
        }
        toast.textContent = message;
        toast.classList.add('show');
        clearTimeout(toast._timer);
        toast._timer = setTimeout(() => toast.classList.remove('show'), 3600);
    };

    const readFileAsDataUrl = (file) =>
        new Promise((resolve, reject) => {
            const reader = new FileReader();
            reader.onload = () => {
                const rawUrl = reader.result;
                if (!file.type || !file.type.startsWith('image/') || file.type === 'image/gif') {
                    return resolve(rawUrl);
                }
                const img = new Image();
                img.onload = () => {
                    const maxDim = 1600;
                    let w = img.width;
                    let h = img.height;
                    if (w <= maxDim && h <= maxDim && file.size < 450 * 1024) {
                        return resolve(rawUrl);
                    }
                    if (w > maxDim || h > maxDim) {
                        const scale = Math.min(maxDim / w, maxDim / h);
                        w = Math.round(w * scale);
                        h = Math.round(h * scale);
                    }
                    const canvas = document.createElement('canvas');
                    canvas.width = w;
                    canvas.height = h;
                    const ctx = canvas.getContext('2d');
                    ctx.drawImage(img, 0, 0, w, h);
                    const outMime = file.type === 'image/png' ? 'image/webp' : 'image/jpeg';
                    const compressed = canvas.toDataURL(outMime, 0.82);
                    resolve(compressed && compressed.length < rawUrl.length ? compressed : rawUrl);
                };
                img.onerror = () => resolve(rawUrl);
                img.src = rawUrl;
            };
            reader.onerror = () => reject(new Error('No se pudo leer el archivo'));
            reader.readAsDataURL(file);
        });

    const uploadImageFile = async (file) => {
        const dataUrl = await readFileAsDataUrl(file);
        const res = await fetch('/api/upload', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ filename: file.name, dataUrl })
        });
        const data = await res.json();
        if (!res.ok || !data.url) {
            throw new Error(data.error || 'Error al subir la imagen');
        }
        return data.url;
    };

    const enableInlineEditor = (username) => {
        if (pageId === 'admin' || pageId === 'unete') return;

        document.body.classList.add('spe-editor-active');

        const pendingChanges = {
            texts: {},
            images: {},
            galleries: {},
            links: {}
        };
        let customActivitiesState = JSON.parse(JSON.stringify(loadedContent.custom_activities || []));
        let hiddenActivitiesState = [...(loadedContent.hidden_activities || [])];
        let customItemsState = JSON.parse(JSON.stringify(loadedContent.custom_items || {}));
        let customItemsDirty = false;
        let activitiesListDirty = false;
        let isDirty = false;
        const undoStack = [];

        // Floating SPE Admin Editor Bar
        const bar = document.createElement('div');
        bar.className = 'spe-editor-bar';
        bar.innerHTML = `
            <span class="spe-editor-status" id="spe-ed-status">
                <span class="spe-editor-dot"></span>
                <span id="spe-ed-label">Modo Edición (${username})</span>
            </span>
            <div class="spe-ed-pages" aria-label="Cambiar sección a editar">
                <a href="index.html" class="spe-ed-page-link ${pageId === 'index' ? 'active' : ''}">Inicio</a>
                <a href="nosotros.html" class="spe-ed-page-link ${pageId === 'nosotros' || pageId === 'equipo' ? 'active' : ''}">Nosotros</a>
                <a href="actividades.html" class="spe-ed-page-link ${pageId === 'actividades' ? 'active' : ''}">Actividades</a>
            </div>
            <div class="spe-editor-actions">
                <button type="button" class="spe-ed-btn spe-ed-btn-save" id="spe-ed-save" disabled>Guardar cambios</button>
                <button type="button" class="spe-ed-btn spe-ed-btn-ghost" id="spe-ed-undo" disabled title="Deshacer último cambio de texto">↩ Deshacer</button>
                <button type="button" class="spe-ed-btn spe-ed-btn-ghost" id="spe-ed-discard" style="display:none;">Descartar</button>
                <button type="button" class="spe-ed-btn spe-ed-btn-ghost" id="spe-ed-preview">👁 Vista Previa</button>
                <button type="button" class="spe-ed-btn spe-ed-btn-ghost" id="spe-ed-reset" title="Restablecer esta página a su contenido original">↻ Restablecer</button>
                <button type="button" class="spe-ed-btn spe-ed-btn-ghost" id="spe-ed-help" title="Guía rápida del editor">? Ayuda</button>
                <a href="/admin?tab=tab-portal-editor" class="spe-ed-btn spe-ed-btn-ghost" id="spe-ed-admin-link">Panel Admin</a>
                <button type="button" class="spe-ed-btn spe-ed-btn-danger" id="spe-ed-logout">Salir</button>
            </div>
        `;
        document.body.appendChild(bar);

        // Quick Help Modal
        const helpModal = document.createElement('div');
        helpModal.id = 'spe-help-modal';
        helpModal.className = 'spe-help-modal-bg';
        helpModal.innerHTML = `
            <div class="spe-help-modal" role="dialog" aria-modal="true" aria-label="Guía rápida del Editor Visual">
                <h3>Guía Rápida — Editor Visual SPE UNACAR</h3>
                <ul class="spe-help-list">
                    <li><strong>✏️ Editar textos:</strong> haz clic sobre cualquier texto con borde punteado azul y escribe directamente.</li>
                    <li><strong>📷 Cambiar o arrastrar fotos:</strong> usa los botones de cámara o arrastra una imagen desde tu carpeta encima de cualquier foto.</li>
                    <li><strong>🌐 Redes sociales y correo:</strong> al final de la página (footer), haz clic en <strong>✏️ Editar Redes y Enlaces</strong> para cambiar correo, Instagram, Facebook y enlaces oficiales en todo el sitio.</li>
                    <li><strong>↩ Deshacer y 💾 Guardar:</strong> usa <strong>Deshacer</strong> para revertir el último texto y presiona <strong>Guardar cambios</strong> (o <code>Ctrl+S</code>) al terminar.</li>
                </ul>
                <button type="button" class="btn-cta-navy" id="spe-help-close" style="width:100%;">Entendido</button>
            </div>
        `;
        document.body.appendChild(helpModal);

        // Footer Social & Official Links Modal (with "＋ Agregar Red / Enlace")
        const socialModal = document.createElement('div');
        socialModal.id = 'spe-social-modal';
        socialModal.className = 'spe-help-modal-bg';
        socialModal.innerHTML = `
            <div class="spe-help-modal" role="dialog" aria-modal="true" aria-label="Editar redes sociales y enlaces oficiales" style="max-width: 620px; max-height: 85vh; overflow-y: auto;">
                <h3>Editar Redes Sociales y Enlaces Oficiales</h3>
                <p style="font-size:0.82rem; color:#475569; margin-bottom:14px;">Edita tus enlaces existentes o agrega nuevas redes (TikTok, LinkedIn, YouTube, etc.). Se aplican en todo el portal.</p>
                <form id="spe-social-form">
                    <div id="spe-social-fields"></div>
                    <div id="spe-social-custom-fields"></div>
                    <button type="button" class="spe-section-add-btn" id="spe-add-social-row" style="margin: 8px 0 12px 0;">＋ Agregar Red / Enlace</button>
                    <div style="display:flex; gap:10px; margin-top:8px;">
                        <button type="button" class="btn-outline-navy" id="spe-social-cancel" style="flex:1;">Cancelar</button>
                        <button type="submit" class="btn-cta-navy" style="flex:1.4;">Aplicar cambios</button>
                    </div>
                </form>
            </div>
        `;
        document.body.appendChild(socialModal);

        const statusEl = document.getElementById('spe-ed-status');
        const labelEl = document.getElementById('spe-ed-label');
        const saveBtn = document.getElementById('spe-ed-save');
        const undoBtn = document.getElementById('spe-ed-undo');
        const discardBtn = document.getElementById('spe-ed-discard');
        const previewBtn = document.getElementById('spe-ed-preview');
        const resetBtn = document.getElementById('spe-ed-reset');
        const helpBtn = document.getElementById('spe-ed-help');
        const helpClose = document.getElementById('spe-help-close');
        const logoutBtn = document.getElementById('spe-ed-logout');

        const setNavLocked = (locked) => {
            document.body.classList.toggle('spe-nav-locked', locked);
            if (discardBtn) discardBtn.style.display = locked ? 'inline-flex' : 'none';
        };

        const countPending = () =>
            Object.keys(pendingChanges.texts).length +
            Object.keys(pendingChanges.images).length +
            Object.keys(pendingChanges.galleries).length +
            Object.keys(pendingChanges.links).length +
            (activitiesListDirty ? 1 : 0) +
            (customItemsDirty ? 1 : 0);

        const markDirty = () => {
            isDirty = true;
            setNavLocked(true);
            statusEl.classList.add('dirty');
            const total = countPending();
            labelEl.textContent = '🔒 Cambios sin guardar (Ctrl+S)';
            saveBtn.textContent = total > 0 ? `Guardar cambios (${total})` : 'Guardar cambios';
            saveBtn.disabled = false;
        };

        // Open Social Links Editor Modal
        const addCustomSocialRowToModal = (customContainer, item) => {
            const row = document.createElement('div');
            row.className = 'spe-social-row has-del';
            row.dataset.customLinkRow = item.id;
            row.innerHTML = `
                <input type="text" data-cl-part="label" placeholder="Ej. TikTok @spe_unacar" required>
                <input type="text" data-cl-part="href" placeholder="https://tiktok.com/@..." required>
                <button type="button" class="spe-social-del" title="Quitar red">🗑</button>
            `;
            row.querySelector('[data-cl-part="label"]').value = item.label || '';
            row.querySelector('[data-cl-part="href"]').value = item.href || '';
            row.querySelector('.spe-social-del').addEventListener('click', () => row.remove());
            customContainer.appendChild(row);
        };

        const openSocialModal = () => {
            const container = document.getElementById('spe-social-fields');
            const customContainer = document.getElementById('spe-social-custom-fields');
            container.innerHTML = '';
            customContainer.innerHTML = '';
            linkTargets.forEach((a, key) => {
                const isEmail = key === 'global::footer_email';
                const row = document.createElement('div');
                row.className = 'spe-social-row';
                const currentLabel = a.textContent.trim();
                const currentHref = isEmail ? a.href.replace(/^mailto:/i, '') : a.getAttribute('href') || a.href;
                row.innerHTML = `
                    <input type="text" data-link-key="${key}" data-link-part="label" placeholder="${isEmail ? 'Correo visible' : 'Texto visible'}" required>
                    <input type="text" data-link-key="${key}" data-link-part="href" placeholder="${isEmail ? 'correo@ejemplo.com' : 'https://...'}" required>
                `;
                row.querySelector('[data-link-part="label"]').value = currentLabel;
                row.querySelector('[data-link-part="href"]').value = currentHref;
                container.appendChild(row);
            });
            (customItemsState['global::footer_links'] || []).forEach((item) => addCustomSocialRowToModal(customContainer, item));
            socialModal.classList.add('open');
        };

        document.getElementById('spe-add-social-row').addEventListener('click', () => {
            const customContainer = document.getElementById('spe-social-custom-fields');
            addCustomSocialRowToModal(customContainer, { id: `link_${Date.now()}`, label: '', href: '' });
        });

        document.getElementById('spe-social-cancel').addEventListener('click', () => socialModal.classList.remove('open'));
        socialModal.addEventListener('click', (e) => { if (e.target === socialModal) socialModal.classList.remove('open'); });
        document.getElementById('spe-social-form').addEventListener('submit', (e) => {
            e.preventDefault();
            linkTargets.forEach((a, key) => {
                const labelIn = socialModal.querySelector(`[data-link-key="${key}"][data-link-part="label"]`);
                const hrefIn = socialModal.querySelector(`[data-link-key="${key}"][data-link-part="href"]`);
                if (!labelIn || !hrefIn) return;
                const label = labelIn.value.trim();
                let href = hrefIn.value.trim();
                if (!label || !href) return;
                if (key === 'global::footer_email') {
                    href = href.startsWith('mailto:') ? href : `mailto:${href}`;
                } else if (!/^https?:\/\//i.test(href)) {
                    href = `https://${href}`;
                }
                a.textContent = label;
                a.href = href;
                pendingChanges.links[key] = { label, href };
            });

            // Sync custom added footer links
            const newCustomLinks = [];
            socialModal.querySelectorAll('[data-custom-link-row]').forEach((row) => {
                const label = row.querySelector('[data-cl-part="label"]')?.value.trim();
                let href = row.querySelector('[data-cl-part="href"]')?.value.trim();
                if (!label || !href) return;
                if (!/^https?:\/\//i.test(href) && !href.startsWith('mailto:')) href = `https://${href}`;
                newCustomLinks.push({ id: row.dataset.customLinkRow, label, href });
            });
            customItemsState['global::footer_links'] = newCustomLinks;
            customItemsDirty = true;

            // Re-render custom links in footer immediately
            const footerColsNow = document.querySelectorAll('footer .footer-links-column');
            const officialColNow = footerColsNow[footerColsNow.length - 1];
            const editBtnNow = document.getElementById('spe-edit-socials-btn');
            if (officialColNow) {
                officialColNow.querySelectorAll('a[data-custom-link-id]').forEach((el) => el.remove());
                newCustomLinks.forEach((item) => {
                    const a = document.createElement('a');
                    a.href = item.href;
                    a.target = '_blank';
                    a.rel = 'noopener noreferrer';
                    a.textContent = item.label;
                    a.dataset.customLinkId = item.id;
                    a.addEventListener('click', (ev) => {
                        if (document.body.classList.contains('spe-editor-preview-mode')) return;
                        ev.preventDefault();
                        openSocialModal();
                    });
                    if (editBtnNow) officialColNow.insertBefore(a, editBtnNow);
                    else officialColNow.appendChild(a);
                });
            }

            socialModal.classList.remove('open');
            markDirty();
            showToast('Redes y enlaces actualizados. Presiona "Guardar cambios" para confirmar.');
        });

        // Attach "✏️ Editar Redes y Enlaces" button in footer + click interception on footer social links
        const footerLinksCols = document.querySelectorAll('footer .footer-links-column');
        const officialCol = footerLinksCols[footerLinksCols.length - 1];
        if (officialCol && linkTargets.size > 0) {
            const editSocialBtn = document.createElement('button');
            editSocialBtn.type = 'button';
            editSocialBtn.id = 'spe-edit-socials-btn';
            editSocialBtn.className = 'spe-footer-edit-btn';
            editSocialBtn.textContent = '✏️ Editar Redes y Enlaces';
            editSocialBtn.addEventListener('click', openSocialModal);
            officialCol.appendChild(editSocialBtn);

            linkTargets.forEach((a) => {
                a.title = 'Clic para editar enlace / red social';
                a.addEventListener('click', (e) => {
                    if (document.body.classList.contains('spe-editor-preview-mode')) return;
                    e.preventDefault();
                    e.stopPropagation();
                    openSocialModal();
                });
            });
        }

        // Preview toggle
        previewBtn.addEventListener('click', () => {
            const inPreview = document.body.classList.toggle('spe-editor-preview-mode');
            previewBtn.textContent = inPreview ? '✏️ Seguir Editando' : '👁 Vista Previa';
            document.querySelectorAll('[data-spe-editable]').forEach((el) => {
                el.setAttribute('contenteditable', inPreview ? 'false' : 'true');
            });
        });

        // Help modal toggle
        helpBtn.addEventListener('click', () => helpModal.classList.add('open'));
        helpClose.addEventListener('click', () => helpModal.classList.remove('open'));
        helpModal.addEventListener('click', (e) => { if (e.target === helpModal) helpModal.classList.remove('open'); });

        // Undo button
        undoBtn.addEventListener('click', () => {
            if (undoStack.length === 0) return;
            const last = undoStack.pop();
            if (last && last.el) {
                last.el.textContent = last.prevValue;
                if (last.key) {
                    pendingChanges.texts[last.key] = last.prevValue;
                } else if (last.onRestore) {
                    last.onRestore(last.prevValue);
                }
                showToast('↩ Cambio de texto deshecho.');
            }
            undoBtn.disabled = undoStack.length === 0;
        });

        // Reset current page to original defaults
        resetBtn.addEventListener('click', async () => {
            if (!confirm(`¿Restablecer toda la página "${pageId}" a su contenido original? Esta acción borrará los cambios guardados en esta sección.`)) {
                return;
            }
            try {
                const res = await fetch('/api/content', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ reset_page: pageId })
                });
                if (!res.ok) throw new Error('No se pudo restablecer la página');
                isDirty = false;
                setNavLocked(false);
                window.location.reload();
            } catch (err) {
                showToast(err.message || 'Error al restablecer');
            }
        });

        // Keyboard shortcuts: Ctrl+S save, Escape close modals
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape') {
                helpModal.classList.remove('open');
                socialModal.classList.remove('open');
                return;
            }
            if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
                e.preventDefault();
                if (isDirty && !saveBtn.disabled) saveBtn.click();
                else showToast('No hay cambios pendientes por guardar.');
            }
        });

        // Block accidental navigation clicks while unsaved edits exist
        document.addEventListener('click', (e) => {
            if (!isDirty) return;
            const link = e.target.closest('a[href]');
            if (!link) return;
            if (link.closest('.spe-editor-bar')) {
                e.preventDefault();
                showToast('🔒 Guarda o descarta tus cambios antes de cambiar de sección.');
                return;
            }
            if (link.matches('header a, .mobile-bottom-nav a, footer a, .hero-actions a, .cta-banner a, .btn-outline-navy, .btn-cta-navy, .board-team-btn, .team-back-link, .team-area-tab')) {
                e.preventDefault();
                e.stopPropagation();
                showToast('🔒 Navegación bloqueada mientras editas. Presiona "Guardar cambios" o "Descartar" primero.');
            }
        }, true);

        discardBtn.addEventListener('click', () => {
            isDirty = false;
            setNavLocked(false);
            window.location.reload();
        });

        // Shared hidden file input for image uploads
        const fileInput = document.createElement('input');
        fileInput.type = 'file';
        fileInput.accept = 'image/jpeg,image/png,image/webp,image/gif';
        fileInput.style.display = 'none';
        document.body.appendChild(fileInput);

        let onFileSelected = null;
        fileInput.addEventListener('change', async () => {
            const file = fileInput.files?.[0];
            fileInput.value = '';
            if (!file || !onFileSelected) return;
            try {
                showToast('Subiendo imagen...');
                const url = await uploadImageFile(file);
                onFileSelected(url, file.name);
                markDirty();
                showToast('Imagen cargada. Presiona "Guardar cambios" para confirmar.');
            } catch (err) {
                showToast(err.message || 'Error al subir la imagen');
            }
        });

        const pickImage = (callback) => {
            onFileSelected = callback;
            fileInput.click();
        };

        const bindImageDrop = (dropEl, onUploaded) => {
            if (!dropEl) return;
            ['dragenter', 'dragover'].forEach((ev) => {
                dropEl.addEventListener(ev, (e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    dropEl.classList.add('spe-drop-over');
                });
            });
            ['dragleave', 'drop'].forEach((ev) => {
                dropEl.addEventListener(ev, (e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    dropEl.classList.remove('spe-drop-over');
                });
            });
            dropEl.addEventListener('drop', async (e) => {
                const file = Array.from(e.dataTransfer?.files || []).find((f) => f.type.startsWith('image/'));
                if (!file) {
                    showToast('Suelta un archivo de imagen válido (JPG, PNG, WebP).');
                    return;
                }
                try {
                    showToast('Subiendo imagen...');
                    const url = await uploadImageFile(file);
                    onUploaded(url, file.name);
                    markDirty();
                    showToast('Imagen cargada. Presiona "Guardar cambios" para confirmar.');
                } catch (err) {
                    showToast(err.message || 'Error al subir la imagen');
                }
            });
        };

        // 1. Standard editable texts with Undo snapshots
        textElements.forEach((el, key) => {
            el.setAttribute('contenteditable', 'true');
            el.setAttribute('spellcheck', 'true');
            el.title = 'Clic para editar';

            let snapshotOnFocus = el.textContent;
            el.addEventListener('focus', () => {
                snapshotOnFocus = el.textContent;
            });

            el.addEventListener('click', (e) => {
                if (el.closest('a')) e.preventDefault();
            });

            el.addEventListener('input', () => {
                if (snapshotOnFocus !== null) {
                    undoStack.push({ el, key, prevValue: snapshotOnFocus });
                    if (undoStack.length > 30) undoStack.shift();
                    snapshotOnFocus = null;
                    undoBtn.disabled = false;
                }
                const value = el.textContent.trim();
                pendingChanges.texts[key] = value;
                if (el.classList.contains('board-mail-text')) {
                    const btn = el.closest('.board-contact-wrap')?.querySelector('.board-mail-btn');
                    if (btn) btn.href = `mailto:${value}`;
                }
                markDirty();
            });
        });

        // 2. Single images & Board Member Avatars
        imageTargets.forEach((target, key) => {
            if (target.type === 'img' && target.container) {
                const wrap = document.createElement('div');
                wrap.className = 'spe-img-edit-controls';
                const btn = document.createElement('button');
                btn.type = 'button';
                btn.className = 'spe-img-edit-btn';
                btn.textContent = '📷 Cambiar foto';
                btn.addEventListener('click', (e) => {
                    e.stopPropagation();
                    pickImage((url) => {
                        target.el.src = url;
                        pendingChanges.images[key] = url;
                    });
                });
                wrap.appendChild(btn);
                target.container.appendChild(wrap);
                bindImageDrop(target.container, (url) => {
                    target.el.src = url;
                    pendingChanges.images[key] = url;
                });
            } else if (target.type === 'avatar') {
                const applyAvatar = (url) => {
                    let img = target.el.querySelector('img');
                    if (!img) {
                        img = document.createElement('img');
                        img.alt = target.el.getAttribute('aria-label') || 'Foto';
                        target.el.appendChild(img);
                    }
                    img.src = url;
                    pendingChanges.images[key] = url;
                };
                const btn = document.createElement('button');
                btn.type = 'button';
                btn.className = 'board-avatar-edit-btn';
                btn.textContent = '📷 Foto';
                btn.addEventListener('click', (e) => {
                    e.stopPropagation();
                    pickImage(applyAvatar);
                });
                target.el.appendChild(btn);
                bindImageDrop(target.el, applyAvatar);
            }
        });

        // Helper for activity gallery photo controls
        const attachGalleryEditorControls = (box, slider, onSync) => {
            const getCurrentSlideIndex = () => {
                const w = Math.max(slider.clientWidth, 1);
                return Math.round(slider.scrollLeft / w);
            };
            const updateCounter = () => {
                const imgs = slider.querySelectorAll('img');
                const counter = box.querySelector('.photo-counter');
                if (counter) {
                    counter.textContent = `1 / ${imgs.length}`;
                    counter.style.display = imgs.length > 1 ? '' : 'none';
                }
            };

            const wrap = document.createElement('div');
            wrap.className = 'spe-img-edit-controls';

            const replaceBtn = document.createElement('button');
            replaceBtn.type = 'button';
            replaceBtn.className = 'spe-img-edit-btn';
            replaceBtn.textContent = '📷 Cambiar';
            replaceBtn.addEventListener('click', (e) => {
                e.stopPropagation();
                pickImage((url) => {
                    const imgs = Array.from(slider.querySelectorAll('img'));
                    const idx = Math.min(getCurrentSlideIndex(), Math.max(imgs.length - 1, 0));
                    if (imgs[idx]) imgs[idx].src = url;
                    updateCounter();
                    onSync();
                });
            });

            const addBtn = document.createElement('button');
            addBtn.type = 'button';
            addBtn.className = 'spe-img-edit-btn';
            addBtn.textContent = '+ Foto';
            addBtn.addEventListener('click', (e) => {
                e.stopPropagation();
                pickImage((url, name) => {
                    const img = document.createElement('img');
                    img.src = url;
                    img.alt = name;
                    slider.appendChild(img);
                    updateCounter();
                    onSync();
                    slider.scrollTo({ left: slider.scrollWidth, behavior: 'smooth' });
                });
            });

            const removeBtn = document.createElement('button');
            removeBtn.type = 'button';
            removeBtn.className = 'spe-img-edit-btn danger';
            removeBtn.textContent = '🗑';
            removeBtn.title = 'Quitar foto actual';
            removeBtn.addEventListener('click', (e) => {
                e.stopPropagation();
                const imgs = Array.from(slider.querySelectorAll('img'));
                if (imgs.length <= 1) {
                    showToast('Cada actividad debe conservar al menos 1 foto.');
                    return;
                }
                const idx = Math.min(getCurrentSlideIndex(), imgs.length - 1);
                imgs[idx].remove();
                updateCounter();
                onSync();
                markDirty();
                showToast('Foto removida. Presiona "Guardar cambios" para confirmar.');
            });

            wrap.appendChild(replaceBtn);
            wrap.appendChild(addBtn);
            wrap.appendChild(removeBtn);
            box.appendChild(wrap);
            bindImageDrop(box, (url, name) => {
                const img = document.createElement('img');
                img.src = url;
                img.alt = name;
                slider.appendChild(img);
                updateCounter();
                onSync();
                slider.scrollTo({ left: slider.scrollWidth, behavior: 'smooth' });
            });
        };

        // 3. Original activity photo galleries
        galleryTargets.forEach((target, key) => {
            attachGalleryEditorControls(target.box, target.slider, () => {
                const imgs = Array.from(target.slider.querySelectorAll('img'));
                pendingChanges.galleries[key] = imgs.map((img) => ({
                    src: img.getAttribute('src') || img.src,
                    alt: img.alt || 'Actividad SPE UNACAR'
                }));
            });
        });

        // 4. Add & Delete Activity Cards on actividades.html
        if (pageId === 'actividades') {
            const grid = document.querySelector('.activities-grid');
            const controlsBar = document.querySelector('.directory-controls');

            const wireCustomActivityEdit = (card, actObj) => {
                const box = card.querySelector('.activity-img-box');
                const slider = card.querySelector('.photo-slider');

                const delCardBtn = document.createElement('button');
                delCardBtn.type = 'button';
                delCardBtn.className = 'spe-act-delete-btn';
                delCardBtn.textContent = '🗑 Eliminar';
                delCardBtn.addEventListener('click', (e) => {
                    e.stopPropagation();
                    if (!confirm(`¿Eliminar la actividad "${actObj.title}"?`)) return;
                    customActivitiesState = customActivitiesState.filter((a) => a.id !== actObj.id);
                    card.remove();
                    activitiesListDirty = true;
                    markDirty();
                    showToast('Actividad eliminada. Presiona "Guardar cambios" para confirmar.');
                });
                box.appendChild(delCardBtn);

                attachGalleryEditorControls(box, slider, () => {
                    const imgs = Array.from(slider.querySelectorAll('img'));
                    actObj.photos = imgs.map((img) => ({
                        src: img.getAttribute('src') || img.src,
                        alt: img.alt || actObj.title
                    }));
                    activitiesListDirty = true;
                });

                const badgeEl = card.querySelector('.badge-activity');
                const catSelect = document.createElement('select');
                catSelect.className = 'spe-act-cat-select';
                catSelect.setAttribute('aria-label', 'Categoría de actividad');
                ACTIVITY_CATEGORIES.forEach((c) => {
                    const opt = document.createElement('option');
                    opt.value = c.value;
                    opt.textContent = c.label;
                    if (c.value === actObj.category) opt.selected = true;
                    catSelect.appendChild(opt);
                });
                catSelect.addEventListener('change', () => {
                    const found = ACTIVITY_CATEGORIES.find((c) => c.value === catSelect.value);
                    actObj.category = catSelect.value;
                    actObj.badge = found ? found.label : catSelect.value;
                    card.dataset.category = actObj.category;
                    if (badgeEl) badgeEl.textContent = actObj.badge;
                    activitiesListDirty = true;
                    markDirty();
                });
                if (badgeEl) badgeEl.insertAdjacentElement('afterend', catSelect);

                [
                    { sel: '.activity-title', field: 'title' },
                    { sel: '.activity-desc', field: 'desc' },
                    { sel: '.activity-aliados', field: 'allies' }
                ].forEach(({ sel, field }) => {
                    const el = card.querySelector(sel);
                    if (!el) return;
                    el.dataset.speEditable = `custom::${actObj.id}::${field}`;
                    el.setAttribute('contenteditable', 'true');
                    el.setAttribute('spellcheck', 'true');
                    let snap = el.textContent;
                    el.addEventListener('focus', () => { snap = el.textContent; });
                    el.addEventListener('input', () => {
                        if (snap !== null) {
                            undoStack.push({
                                el,
                                prevValue: snap,
                                onRestore: (v) => { actObj[field] = v; activitiesListDirty = true; }
                            });
                            snap = null;
                            undoBtn.disabled = false;
                        }
                        actObj[field] = el.textContent.trim();
                        activitiesListDirty = true;
                        markDirty();
                    });
                });
            };

            if (grid) {
                grid.querySelectorAll('.activity-card.spe-custom-activity').forEach((card) => {
                    const actObj = customActivitiesState.find((a) => a.id === card.dataset.customActId);
                    if (actObj) wireCustomActivityEdit(card, actObj);
                });

                grid.querySelectorAll('.activity-card[data-default-act-idx]').forEach((card) => {
                    const idx = Number(card.dataset.defaultActIdx);
                    const box = card.querySelector('.activity-img-box');
                    if (!box) return;
                    const delBtn = document.createElement('button');
                    delBtn.type = 'button';
                    delBtn.className = 'spe-act-delete-btn';
                    delBtn.textContent = '🗑 Eliminar';
                    delBtn.addEventListener('click', (e) => {
                        e.stopPropagation();
                        const title = card.querySelector('.activity-title')?.textContent?.trim() || 'esta actividad';
                        if (!confirm(`¿Ocultar "${title}" del portal? (Puedes recuperarla con "↻ Restablecer").`)) return;
                        if (!hiddenActivitiesState.includes(idx)) hiddenActivitiesState.push(idx);
                        card.style.display = 'none';
                        activitiesListDirty = true;
                        markDirty();
                        showToast('Actividad ocultada. Presiona "Guardar cambios" para confirmar.');
                    });
                    box.appendChild(delBtn);
                });
            }

            if (controlsBar && grid) {
                const addActBtn = document.createElement('button');
                addActBtn.type = 'button';
                addActBtn.id = 'spe-add-activity-btn';
                addActBtn.className = 'spe-act-add-btn';
                addActBtn.textContent = '＋ Nueva Actividad';
                addActBtn.addEventListener('click', () => {
                    const newAct = {
                        id: `act_${Date.now()}`,
                        category: 'formacion',
                        badge: 'Formación',
                        title: 'Nueva Actividad SPE',
                        desc: 'Haz clic aquí para describir el evento, ponencia o visita realizada.',
                        allies: 'Capítulo Estudiantil SPE UNACAR',
                        photos: [{
                            src: 'static/fotos/04_Actividades_Realizadas/02_Conferencias_Tecnicas/Conferencias_Tecnicas1.jpeg',
                            alt: 'Nueva Actividad SPE'
                        }]
                    };
                    customActivitiesState.push(newAct);
                    const newCard = buildCustomActivityCard(newAct);
                    grid.prepend(newCard);
                    wireCustomActivityEdit(newCard, newAct);
                    activitiesListDirty = true;
                    markDirty();
                    newCard.scrollIntoView({ behavior: 'smooth', block: 'center' });
                    newCard.querySelector('.activity-title')?.focus();
                    showToast('✓ Nueva actividad creada. Edita sus datos y presiona "Guardar cambios".');
                });
                controlsBar.appendChild(addActBtn);
            }
        }

        // 5. Add New Cards / Blocks in Inicio & Nosotros (Metrics, Highlights, Allies, Pillars, Board)
        const wireCustomSectionItem = (listKey, el, itemObj) => {
            if (!el || !itemObj) return;
            el.style.position = 'relative';

            // Delete button
            const delBtn = document.createElement('button');
            delBtn.type = 'button';
            delBtn.className = 'spe-item-del-btn';
            delBtn.textContent = '✕';
            delBtn.title = 'Eliminar cuadro';
            delBtn.addEventListener('click', (e) => {
                e.stopPropagation();
                if (!confirm('¿Eliminar este cuadro agregado?')) return;
                customItemsState[listKey] = (customItemsState[listKey] || []).filter((x) => x.id !== itemObj.id);
                el.remove();
                if (listKey.startsWith('equipo::team::') && customItemsState[listKey].length === 0) {
                    const emptyState = document.getElementById('team-empty-state');
                    if (emptyState) emptyState.style.display = 'block';
                }
                customItemsDirty = true;
                markDirty();
                showToast('Cuadro eliminado. Presiona "Guardar cambios" para confirmar.');
            });
            el.appendChild(delBtn);

            // Board & Team member photo upload & drag/drop
            if (listKey === 'nosotros::board' || listKey.startsWith('equipo::team::')) {
                const av = el.querySelector('.board-avatar');
                if (av) {
                    const applyPhoto = (url) => {
                        let img = av.querySelector('img');
                        if (!img) {
                            img = document.createElement('img');
                            img.alt = itemObj.name || 'Integrante';
                            av.appendChild(img);
                        }
                        img.src = url;
                        itemObj.photo = url;
                        customItemsDirty = true;
                    };
                    const pBtn = document.createElement('button');
                    pBtn.type = 'button';
                    pBtn.className = 'board-avatar-edit-btn';
                    pBtn.textContent = '📷 Foto';
                    pBtn.addEventListener('click', (e) => { e.stopPropagation(); pickImage(applyPhoto); });
                    av.appendChild(pBtn);
                    bindImageDrop(av, applyPhoto);
                }
            }

            // Inline editable fields inside custom card
            el.querySelectorAll('[data-ci-field]').forEach((fieldEl) => {
                const f = fieldEl.dataset.ciField;
                fieldEl.dataset.speEditable = `ci::${itemObj.id}::${f}`;
                fieldEl.setAttribute('contenteditable', 'true');
                fieldEl.setAttribute('spellcheck', 'true');
                let snap = fieldEl.textContent;
                fieldEl.addEventListener('focus', () => { snap = fieldEl.textContent; });
                fieldEl.addEventListener('input', () => {
                    if (snap !== null) {
                        undoStack.push({
                            el: fieldEl,
                            prevValue: snap,
                            onRestore: (v) => { itemObj[f] = v; customItemsDirty = true; }
                        });
                        snap = null;
                        undoBtn.disabled = false;
                    }
                    itemObj[f] = fieldEl.textContent.trim();
                    if (f === 'mail') {
                        const btn = el.querySelector('.board-mail-btn');
                        if (btn) btn.href = `mailto:${itemObj[f]}`;
                    }
                    customItemsDirty = true;
                    markDirty();
                });
            });
        };

        const addableSections = [
            {
                page: 'index', key: 'index::metrics', sel: '.metrics-grid', btnLabel: '＋ Nueva Métrica',
                factory: () => ({ id: `m_${Date.now()}`, tag: '05 • Nuevo', number: '+50', desc: 'Nuevo Indicador' })
            },
            {
                page: 'index', key: 'index::highlights', sel: '.about-highlights', btnLabel: '＋ Nuevo Eje',
                factory: () => ({ id: `h_${Date.now()}`, title: 'Nuevo Eje Estratégico', desc: 'Haz clic aquí para describir este eje.' })
            },
            {
                page: 'index', key: 'index::allies', sel: '.allies-strip', btnLabel: '＋ Nuevo Aliado',
                factory: () => ({ id: `a_${Date.now()}`, name: 'Nuevo Aliado' })
            },
            {
                page: 'nosotros', key: 'nosotros::pillars', sel: '.pillars-grid', btnLabel: '＋ Nuevo Pilar',
                factory: () => {
                    const nextNum = String(6 + (customItemsState['nosotros::pillars']?.length || 0) + 1).padStart(2, '0');
                    return { id: `p_${Date.now()}`, num: nextNum, title: 'Nuevo Pilar', desc: 'Haz clic aquí para describir este valor.' };
                }
            },
            {
                page: 'nosotros', key: 'nosotros::board', sel: '.board-grid', btnLabel: '＋ Nuevo Integrante',
                factory: () => ({ id: `b_${Date.now()}`, role: 'Coordinación', name: 'Nuevo Integrante', area: 'Área de responsabilidad', mail: 'correo@mail.unacar.mx', photo: '' })
            },
            {
                page: 'equipo', key: teamListKey, sel: '#team-members-grid', btnLabel: '＋ Nuevo Integrante',
                factory: () => ({ id: `tm_${Date.now()}`, role: 'Colaborador', name: 'Nuevo Integrante', area: 'Funciones dentro del equipo de trabajo', mail: 'correo@mail.unacar.mx', photo: '' })
            }
        ];

        if (pageId === 'equipo') {
            const emptyText = document.getElementById('team-empty-text');
            if (emptyText) {
                emptyText.textContent = 'Aún no hay integrantes registrados en este equipo. Haz clic en "＋ Nuevo Integrante" para agregar el primer recuadro.';
            }
        }

        addableSections.forEach((cfg) => {
            if (pageId !== cfg.page) return;
            const container = document.querySelector(cfg.sel);
            if (!container) return;

            // Wire existing saved custom items
            container.querySelectorAll(`.spe-custom-item[data-custom-list="${cfg.key}"]`).forEach((node) => {
                const obj = (customItemsState[cfg.key] || []).find((x) => x.id === node.dataset.customItemId);
                if (obj) wireCustomSectionItem(cfg.key, node, obj);
            });

            // Add button right below the section
            const wrap = document.createElement('div');
            wrap.className = 'spe-section-add-wrap';
            const addBtn = document.createElement('button');
            addBtn.type = 'button';
            addBtn.className = 'spe-section-add-btn';
            addBtn.textContent = cfg.btnLabel;
            addBtn.addEventListener('click', () => {
                const newItem = cfg.factory();
                customItemsState[cfg.key] = customItemsState[cfg.key] || [];
                customItemsState[cfg.key].push(newItem);
                const node = buildCustomSectionCard(cfg.key, newItem);
                if (node) {
                    container.appendChild(node);
                    wireCustomSectionItem(cfg.key, node, newItem);
                    node.querySelector('[data-ci-field]')?.focus();
                }
                if (cfg.page === 'equipo') {
                    const emptyState = document.getElementById('team-empty-state');
                    if (emptyState) emptyState.style.display = 'none';
                }
                customItemsDirty = true;
                markDirty();
                showToast('✓ Nuevo cuadro agregado. Edítalo y presiona "Guardar cambios".');
            });
            wrap.appendChild(addBtn);
            container.insertAdjacentElement('afterend', wrap);
        });

        // Save button -> PUT /api/content
        saveBtn.addEventListener('click', async () => {
            if (!isDirty) return;
            saveBtn.disabled = true;
            saveBtn.textContent = 'Guardando...';
            try {
                const payload = { ...pendingChanges };
                if (activitiesListDirty) {
                    payload.custom_activities = customActivitiesState;
                    payload.hidden_activities = hiddenActivitiesState;
                }
                if (customItemsDirty) {
                    payload.custom_items = customItemsState;
                }
                const res = await fetch('/api/content', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload)
                });
                const data = await res.json();
                if (!res.ok) throw new Error(data.error || 'No se pudieron guardar los cambios');

                isDirty = false;
                activitiesListDirty = false;
                customItemsDirty = false;
                setNavLocked(false);
                pendingChanges.texts = {};
                pendingChanges.images = {};
                pendingChanges.galleries = {};
                pendingChanges.links = {};
                statusEl.classList.remove('dirty');
                const now = new Date();
                const hh = String(now.getHours()).padStart(2, '0');
                const mm = String(now.getMinutes()).padStart(2, '0');
                labelEl.textContent = `✓ Guardado ${hh}:${mm}`;
                saveBtn.textContent = 'Guardar cambios';
                showToast(`✓ Cambios guardados a las ${hh}:${mm}. Navegación desbloqueada.`);
            } catch (err) {
                saveBtn.disabled = false;
                saveBtn.textContent = `Guardar cambios (${countPending()})`;
                showToast(err.message || 'Error al guardar');
            }
        });

        // Logout button
        logoutBtn.addEventListener('click', async () => {
            await fetch('/api/logout', { method: 'POST' }).catch(() => {});
            window.location.reload();
        });

        window.addEventListener('beforeunload', (e) => {
            if (isDirty) {
                e.preventDefault();
                e.returnValue = '';
            }
        });
    };

    document.addEventListener('DOMContentLoaded', async () => {
        collectEditableElements();

        let applied = false;
        try {
            const res = await fetch('static/data/site-content.json', { cache: 'no-store' });
            if (res.ok) {
                const content = await res.json();
                applySavedContent(content);
                applied = true;
            }
        } catch (_) {}
        if (!applied) applySavedContent({});

        try {
            const res = await fetch('/api/me', { cache: 'no-store' });
            if (res.ok) {
                const data = await res.json();
                if (data.authenticated) {
                    enableInlineEditor(data.username || 'admin');
                }
            }
        } catch (_) {}
    });
})();

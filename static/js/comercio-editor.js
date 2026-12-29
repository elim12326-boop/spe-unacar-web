(() => {
    const match = window.location.pathname.match(/^\/perfil\/(\d+)/);
    if (!match) return;
    const localId = Number(match[1]);

    const injectStyles = () => {
        if (document.getElementById('spe-comercio-editor-css')) return;
        const style = document.createElement('style');
        style.id = 'spe-comercio-editor-css';
        style.textContent = `
            body.spe-ce-active { padding-bottom: 88px; }
            /* Ocultar barra superior completa (logos UNACAR/SPE, breadcrumbs, Inicio, Directorio, Membresía) al editar */
            body.spe-ce-active .navbar-overlay,
            body.spe-ce-active .mobile-bottom-nav {
                display: none !important;
            }
            /* Ocultar opción de publicar recomendaciones para dueños de comercio y administradores secundarios (solo Patriarca) */
            body.spe-ce-no-reviews .btn-rate-hero,
            body.spe-ce-no-reviews .reviews-teaser-card,
            body.spe-ce-no-reviews .btn-toggle-review-form,
            body.spe-ce-no-reviews .review-form-collapse,
            body.spe-ce-no-reviews #review-form {
                display: none !important;
            }
            body.spe-ce-nav-locked header a,
            body.spe-ce-nav-locked nav a,
            body.spe-ce-nav-locked .breadcrumbs a,
            body.spe-ce-nav-locked .mobile-bottom-nav a,
            body.spe-ce-nav-locked footer a {
                opacity: 0.42 !important;
                cursor: not-allowed !important;
                filter: grayscale(40%);
            }
            body.spe-ce-active [data-ce-field],
            body.spe-ce-active [data-ce-esp-field] {
                cursor: text !important;
                border-radius: 6px;
                outline: 1.5px dashed rgba(0, 156, 222, 0.45);
                outline-offset: 2px;
                transition: outline 0.15s ease, background-color 0.15s ease;
            }
            body.spe-ce-active [data-ce-field]:hover,
            body.spe-ce-active [data-ce-esp-field]:hover {
                outline: 2px dashed #009cde;
                outline-offset: 3px;
            }
            body.spe-ce-active [data-ce-field]:focus,
            body.spe-ce-active [data-ce-esp-field]:focus {
                outline: 2px solid #ffc72c;
                outline-offset: 3px;
                background-color: rgba(255, 199, 44, 0.14);
            }
            /* Quick chips inside visual editor */
            .spe-ce-chips {
                display: flex;
                flex-wrap: wrap;
                gap: 6px;
                margin-top: 8px;
            }
            .spe-ce-chip {
                background: #ebf4ff;
                color: #0d4c92;
                border: 1px solid #93c5fd;
                border-radius: 9999px;
                padding: 4px 10px;
                font-size: 0.7rem;
                font-weight: 700;
                font-family: 'Inter', sans-serif;
                cursor: pointer;
                transition: all 0.15s ease;
            }
            .spe-ce-chip:hover,
            .spe-ce-chip.active {
                background: #0d4c92;
                color: #ffffff;
                border-color: #0d4c92;
            }
            /* Modo Vista Previa (oculta temporalmente bordes y controles de edición) */
            body.spe-ce-preview-mode [data-ce-field],
            body.spe-ce-preview-mode [data-ce-esp-field] {
                outline: none !important;
                cursor: default !important;
            }
            body.spe-ce-preview-mode .spe-ce-cam-btn,
            body.spe-ce-preview-mode .spe-ce-avatar-btn,
            body.spe-ce-preview-mode .spe-ce-mini-tools,
            body.spe-ce-preview-mode .spe-ce-section-add,
            body.spe-ce-preview-mode .spe-ce-inline-box,
            body.spe-ce-preview-mode .spe-ce-chips {
                display: none !important;
            }
            body.spe-ce-preview-mode .spe-ce-pill-select {
                border-style: solid;
                border-color: transparent;
                pointer-events: none;
            }
            .spe-ce-bar {
                position: fixed;
                left: 50%;
                bottom: 16px;
                transform: translateX(-50%);
                z-index: 2500;
                background: rgba(5, 27, 54, 0.96);
                backdrop-filter: blur(12px);
                color: #ffffff;
                border: 1px solid rgba(56, 189, 248, 0.35);
                border-radius: 9999px;
                padding: 8px 14px 8px 18px;
                display: flex;
                align-items: center;
                gap: 8px;
                box-shadow: 0 18px 42px rgba(0, 0, 0, 0.38);
                max-width: calc(100vw - 24px);
                flex-wrap: wrap;
                justify-content: center;
                font-family: 'Inter', sans-serif;
            }
            .spe-ce-status {
                display: inline-flex;
                align-items: center;
                gap: 8px;
                font-size: 0.76rem;
                font-weight: 700;
                white-space: nowrap;
            }
            .spe-ce-dot { width: 8px; height: 8px; border-radius: 50%; background: #22c55e; }
            .spe-ce-status.dirty .spe-ce-dot { background: #ffc72c; }
            .spe-ce-actions { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
            .spe-ce-btn {
                border: none;
                border-radius: 9999px;
                padding: 7px 13px;
                font-size: 0.74rem;
                font-weight: 700;
                font-family: inherit;
                cursor: pointer;
                text-decoration: none;
                display: inline-flex;
                align-items: center;
                gap: 5px;
            }
            .spe-ce-btn-save { background: linear-gradient(135deg, #ffc72c 0%, #e6a800 100%); color: #051b36; }
            .spe-ce-btn-save:disabled { opacity: 0.5; cursor: default; }
            .spe-ce-btn-ghost { background: rgba(255, 255, 255, 0.14); color: #ffffff; }
            .spe-ce-btn-ghost:hover { background: rgba(255, 255, 255, 0.24); }
            .spe-ce-cam-btn {
                position: absolute;
                top: 14px;
                right: 14px;
                z-index: 60;
                background: rgba(5, 27, 54, 0.92);
                color: #ffffff;
                border: 1.5px solid rgba(255, 199, 44, 0.85);
                border-radius: 9999px;
                padding: 7px 14px;
                font-size: 0.74rem;
                font-weight: 700;
                font-family: 'Inter', sans-serif;
                cursor: pointer;
                box-shadow: 0 6px 16px rgba(0, 0, 0, 0.3);
            }
            .spe-ce-cam-btn:hover { background: #ffc72c; color: #051b36; }
            .spe-ce-avatar-btn {
                position: absolute;
                inset: 0;
                border-radius: 50%;
                background: rgba(5, 27, 54, 0.7);
                color: #ffffff;
                border: none;
                font-size: 0.72rem;
                font-weight: 700;
                cursor: pointer;
                opacity: 0;
                transition: opacity 0.2s ease;
                z-index: 15;
            }
            .profile-avatar:hover .spe-ce-avatar-btn,
            .spe-ce-avatar-btn:focus-visible { opacity: 1; }
            .spe-ce-mini-tools {
                position: absolute;
                top: 8px;
                right: 8px;
                z-index: 20;
                display: flex;
                gap: 5px;
            }
            .spe-ce-mini-btn {
                background: rgba(5, 27, 54, 0.86);
                color: #ffffff;
                border: 1px solid rgba(255, 255, 255, 0.3);
                border-radius: 9999px;
                padding: 4px 9px;
                font-size: 0.68rem;
                font-weight: 700;
                cursor: pointer;
            }
            .spe-ce-mini-btn:hover { background: #ffc72c; color: #051b36; }
            .spe-ce-mini-btn.danger:hover { background: #ef4444; color: #ffffff; }
            .spe-ce-inline-box {
                margin-top: 12px;
                padding: 10px 12px;
                border: 1.5px dashed #93c5fd;
                border-radius: 10px;
                background: #f8fafc;
                font-size: 0.82rem;
                color: #334155;
            }
            .spe-ce-inline-label {
                font-size: 0.68rem;
                font-weight: 700;
                text-transform: uppercase;
                color: #0d4c92;
                margin-bottom: 4px;
                display: block;
            }
            .spe-ce-section-add {
                display: inline-flex;
                align-items: center;
                gap: 6px;
                margin-top: 12px;
                background: #0d4c92;
                color: #ffffff;
                border: none;
                border-radius: 9999px;
                padding: 7px 14px;
                font-size: 0.74rem;
                font-weight: 700;
                cursor: pointer;
            }
            .spe-ce-section-add:hover { background: #051b36; }
            .spe-ce-pill-select {
                appearance: auto;
                background: rgba(5, 27, 54, 0.78);
                color: #ffffff;
                border: 1.5px dashed #38bdf8;
                border-radius: 9999px;
                padding: 4px 12px;
                font-family: 'Space Mono', monospace;
                font-size: 0.72rem;
                font-weight: 700;
                text-transform: uppercase;
                cursor: pointer;
                outline: none;
                max-width: 100%;
            }
            .spe-ce-pill-select:hover,
            .spe-ce-pill-select:focus {
                border-color: #ffc72c;
                background: #051b36;
            }
            .spe-ce-pill-select option {
                background: #051b36;
                color: #ffffff;
            }
            .spe-ce-toast {
                position: fixed;
                top: 24px;
                right: 24px;
                z-index: 2700;
                background: #051b36;
                color: #ffffff;
                border-left: 4px solid #ffc72c;
                padding: 12px 18px;
                border-radius: 8px;
                font-size: 0.84rem;
                font-weight: 600;
                font-family: 'Inter', sans-serif;
                box-shadow: 0 12px 30px rgba(0, 0, 0, 0.35);
                opacity: 0;
                transform: translateY(-10px);
                pointer-events: none;
                transition: opacity 0.25s ease, transform 0.25s ease;
            }
            .spe-ce-toast.show { opacity: 1; transform: translateY(0); }
            .spe-ce-modal-bg {
                display: none;
                position: fixed;
                inset: 0;
                background: rgba(5, 27, 54, 0.75);
                backdrop-filter: blur(6px);
                z-index: 2600;
                align-items: center;
                justify-content: center;
                padding: 20px;
            }
            .spe-ce-modal-bg.open { display: flex; }
            .spe-ce-modal {
                background: #ffffff;
                color: #0f172a;
                border-radius: 16px;
                width: 100%;
                max-width: 620px;
                max-height: 86vh;
                overflow-y: auto;
                padding: 26px;
                font-family: 'Inter', sans-serif;
                box-shadow: 0 24px 60px rgba(0, 0, 0, 0.35);
            }
            .spe-ce-modal-head {
                display: flex;
                justify-content: space-between;
                align-items: center;
                margin-bottom: 18px;
                border-bottom: 1px solid #e2e8f0;
                padding-bottom: 12px;
            }
            .spe-ce-modal-head h3 { font-size: 1.15rem; font-weight: 800; color: #051b36; }
            .spe-ce-close { background: none; border: none; font-size: 24px; cursor: pointer; color: #475569; }
            .spe-ce-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
            .spe-ce-field { margin-bottom: 12px; }
            .spe-ce-field label { display: block; font-size: 0.74rem; font-weight: 700; color: #334155; margin-bottom: 5px; text-transform: uppercase; }
            .spe-ce-field input, .spe-ce-field textarea {
                width: 100%; padding: 9px 12px; border: 1px solid #cbd5e1; border-radius: 8px; font-family: inherit; font-size: 0.86rem;
            }
            @media (max-width: 768px) {
                .spe-ce-bar { bottom: 68px; border-radius: 16px; padding: 10px 12px; }
                .spe-ce-avatar-btn { opacity: 0.85; }
                .spe-ce-grid { grid-template-columns: 1fr; }
            }
        `;
        document.head.appendChild(style);
    };

    const showToast = (msg) => {
        let toast = document.getElementById('spe-ce-toast');
        if (!toast) {
            toast = document.createElement('div');
            toast.id = 'spe-ce-toast';
            toast.className = 'spe-ce-toast';
            document.body.appendChild(toast);
        }
        toast.textContent = msg;
        toast.classList.add('show');
        clearTimeout(toast._t);
        toast._t = setTimeout(() => toast.classList.remove('show'), 3400);
    };

    const readDataUrl = (file) =>
        new Promise((resolve, reject) => {
            const r = new FileReader();
            r.onload = () => {
                const rawUrl = r.result;
                // Comprimir automáticamente fotos pesadas (JPG/PNG/WebP) en celular y escritorio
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
            r.onerror = () => reject(new Error('No se pudo leer el archivo'));
            r.readAsDataURL(file);
        });

    const uploadBusinessPhoto = async (tipo, file) => {
        const dataUrl = await readDataUrl(file);
        const res = await fetch(`/api/comercios/${localId}/foto`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ tipo, filename: file.name, dataUrl })
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || 'Error al subir foto');
        return data.url;
    };

    const initEditor = async (username, isPatriarca, returnUrl) => {
        injectStyles();
        document.body.classList.add('spe-ce-active');
        if (!isPatriarca) {
            document.body.classList.add('spe-ce-no-reviews');
            // Ocultar también cualquier botón "Calificar" en el hero si no tiene clase fija
            document.querySelectorAll('button, a').forEach((el) => {
                if (/calificar/i.test(el.textContent || '') && !el.closest('.spe-ce-bar')) {
                    el.style.display = 'none';
                }
            });
        }

        // Fetch full business record so even empty sections can be edited inline
        let localData = {};
        try {
            const res = await fetch(`/api/comercios/${localId}`, { cache: 'no-store' });
            if (res.ok) localData = await res.json();
        } catch (_) {}

        const pending = {};
        const pendingEspeciales = {};
        let isDirty = false;

        // Floating Editor Bar
        const bar = document.createElement('div');
        bar.className = 'spe-ce-bar';
        bar.innerHTML = `
            <span class="spe-ce-status" id="spe-ce-status">
                <span class="spe-ce-dot"></span>
                <span id="spe-ce-label">Modo Edición Comercio (${username}) — Haz clic en cualquier sección</span>
            </span>
            <div class="spe-ce-actions">
                <button type="button" class="spe-ce-btn spe-ce-btn-save" id="spe-ce-save" disabled>Guardar cambios</button>
                <button type="button" class="spe-ce-btn spe-ce-btn-ghost" id="spe-ce-discard" style="display:none;">Descartar</button>
                <button type="button" class="spe-ce-btn spe-ce-btn-ghost" id="spe-ce-preview">👁 Vista Previa</button>
                <button type="button" class="spe-ce-btn spe-ce-btn-ghost" id="spe-ce-meta">⚙ Contacto y Redes</button>
                <button type="button" class="spe-ce-btn spe-ce-btn-ghost" id="spe-ce-menu">📄 Subir Menú</button>
                <a href="${returnUrl || '/admin?tab=tab-local-form'}" class="spe-ce-btn spe-ce-btn-ghost">${returnUrl === '/comercio/panel' ? 'Mi Panel' : 'Panel Admin'}</a>
            </div>
        `;
        document.body.appendChild(bar);

        const statusEl = document.getElementById('spe-ce-status');
        const labelEl = document.getElementById('spe-ce-label');
        const saveBtn = document.getElementById('spe-ce-save');
        const discardBtn = document.getElementById('spe-ce-discard');
        const previewBtn = document.getElementById('spe-ce-preview');

        const setNavLocked = (locked) => {
            document.body.classList.toggle('spe-ce-nav-locked', locked);
            if (discardBtn) discardBtn.style.display = locked ? 'inline-flex' : 'none';
        };

        const countPendingChanges = () => {
            const baseCount = Object.keys(pending).length;
            const espCount = Object.values(pendingEspeciales).reduce((acc, obj) => acc + Object.keys(obj).length, 0);
            return baseCount + espCount;
        };

        if (previewBtn) {
            previewBtn.addEventListener('click', () => {
                const inPreview = document.body.classList.toggle('spe-ce-preview-mode');
                previewBtn.textContent = inPreview ? '✏️ Seguir Editando' : '👁 Vista Previa';
                document.querySelectorAll('[data-ce-field], [data-ce-esp-field]').forEach((el) => {
                    el.setAttribute('contenteditable', inPreview ? 'false' : 'true');
                });
            });
        }

        document.addEventListener('keydown', (e) => {
            if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
                e.preventDefault();
                if (isDirty && !saveBtn.disabled) {
                    saveBtn.click();
                } else {
                    showToast('No hay cambios pendientes por guardar.');
                }
            }
        });

        document.addEventListener('click', (e) => {
            if (!isDirty) return;
            const link = e.target.closest('a[href]');
            if (!link) return;
            if (link.closest('.spe-ce-bar')) {
                e.preventDefault();
                showToast('🔒 Guarda o descarta tus cambios antes de salir al Panel Admin.');
                return;
            }
            if (link.matches('header a, nav a, .breadcrumbs a, .mobile-bottom-nav a, footer a')) {
                e.preventDefault();
                e.stopPropagation();
                showToast('🔒 Navegación bloqueada mientras editas. Presiona "Guardar cambios" o "Descartar" primero.');
            }
        }, true);

        const markDirty = () => {
            isDirty = true;
            setNavLocked(true);
            statusEl.classList.add('dirty');
            const total = countPendingChanges();
            labelEl.textContent = '🔒 Editando — Presiona Guardar cambios (Ctrl+S)';
            saveBtn.textContent = total > 0 ? `Guardar cambios (${total})` : 'Guardar cambios';
            saveBtn.disabled = false;
        };

        if (discardBtn) {
            discardBtn.addEventListener('click', () => {
                isDirty = false;
                setNavLocked(false);
                window.location.reload();
            });
        }

        window.addEventListener('beforeunload', (e) => {
            if (isDirty) {
                e.preventDefault();
                e.returnValue = '';
            }
        });

        const bindField = (el, fieldName, stripPrefix = '') => {
            if (!el) return;
            el.dataset.ceField = fieldName;
            el.setAttribute('contenteditable', 'true');
            el.setAttribute('spellcheck', 'true');
            el.title = 'Clic para editar';
            if (el.hasAttribute('onclick')) el.removeAttribute('onclick');
            el.addEventListener('input', () => {
                let val = el.innerText.trim();
                if (stripPrefix && val.startsWith(stripPrefix)) {
                    val = val.slice(stripPrefix.length).trim();
                }
                pending[fieldName] = val;
                markDirty();
            });
        };

        // 1. Header fields (Nombre, Categoría <select>, Rango de Precio <select>, Dirección, Descuento)
        bindField(document.querySelector('.profile-title'), 'nombre');

        const OFFICIAL_CATEGORY_GROUPS = [
            {
                label: 'Alimentos y Bebidas',
                items: [
                    'Restaurantes / Snacks',
                    'Alimentos / Cafetería',
                    'Comida Rápida / Antojitos',
                    'Mariscos / Parrilla / Carnes',
                    'Postres / Panadería / Heladería',
                    'Bebidas / Jugos / Smoothies',
                    'Comida Saludable / Fit / Meal Prep'
                ]
            },
            {
                label: 'Educación y Papelería',
                items: [
                    'Papelería / Copias / Impresión',
                    'Librería / Material Didáctico',
                    'Servicios Escolares / Cursos',
                    'Idiomas / Asesorías / Tutorías',
                    'Diseño Gráfico / Imprenta / Bordados',
                    'Uniformes / Equipo de Seguridad Industrial (EPP)'
                ]
            },
            {
                label: 'Tecnología y Electrónica',
                items: [
                    'Tecnología / Reparación / Celulares',
                    'Cómputo / Accesorios / Soporte Técnico',
                    'Fotografía / Video / Producción Audiovisual'
                ]
            },
            {
                label: 'Moda, Regalos y Compras',
                items: [
                    'Ropa / Accesorios / Moda',
                    'Calzado / Zapatería / Tenis',
                    'Joyería / Relojería / Regalos',
                    'Florería / Detalles / Eventos',
                    'Abarrotes / Minisúper / Tienda Local'
                ]
            },
            {
                label: 'Salud, Belleza y Bienestar',
                items: [
                    'Salud / Belleza / Barbería',
                    'Uñas / Spa / Estética / Maquillaje',
                    'Gimnasios / CrossFit / Deportes',
                    'Consultorios Médicos / Enfermería',
                    'Odontología / Dentistas',
                    'Ópticas / Salud Visual',
                    'Psicología / Nutrición / Fisioterapia',
                    'Farmacias / Laboratorios Clínicos'
                ]
            },
            {
                label: 'Movilidad, Autos y Viajes',
                items: [
                    'Talleres Mecánicos / Refacciones / Llanteras',
                    'Autolavado / Estética Automotriz',
                    'Transporte / Motos / Bicicletas',
                    'Agencias de Viajes / Hoteles / Hospedaje'
                ]
            },
            {
                label: 'Hogar, Mascotas y Servicios Generales',
                items: [
                    'Lavandería / Tintorería',
                    'Vivienda / Rentas Estudiantiles / Cuartos',
                    'Veterinaria / Pet Shop / Estética Canina',
                    'Mantenimiento / Ferretería / Hogar',
                    'Servicios Profesionales / Contables / Legales'
                ]
            },
            {
                label: 'Entretenimiento y Otros',
                items: [
                    'Entretenimiento / Ocio',
                    'Eventos / Banquetes / Salones / Música',
                    'Otros Servicios'
                ]
            }
        ];
        const OFFICIAL_CATEGORIES = OFFICIAL_CATEGORY_GROUPS.flatMap((g) => g.items);
        const OFFICIAL_PRICES = [
            { value: '', label: 'Sin rango de precio' },
            { value: '$ · Económico', label: '$ · Económico' },
            { value: '$$ · Moderado', label: '$$ · Moderado' },
            { value: '$$$ · Premium', label: '$$$ · Premium' }
        ];

        const catBadge = document.querySelector('.badge-pill:not(.badge-price-mobile-hide)');
        if (catBadge) {
            const currentCat = (localData.categoria || catBadge.textContent || '').trim();
            const catSelect = document.createElement('select');
            catSelect.id = 'ce-select-categoria';
            catSelect.className = 'spe-ce-pill-select';
            catSelect.setAttribute('aria-label', 'Cambiar categoría del comercio');
            if (currentCat && !OFFICIAL_CATEGORIES.includes(currentCat)) {
                const legacyOpt = document.createElement('option');
                legacyOpt.value = currentCat;
                legacyOpt.textContent = currentCat;
                legacyOpt.selected = true;
                catSelect.appendChild(legacyOpt);
            }
            OFFICIAL_CATEGORY_GROUPS.forEach((group) => {
                const og = document.createElement('optgroup');
                og.label = group.label;
                group.items.forEach((optText) => {
                    const opt = document.createElement('option');
                    opt.value = optText;
                    opt.textContent = optText;
                    if (optText === currentCat) opt.selected = true;
                    og.appendChild(opt);
                });
                catSelect.appendChild(og);
            });
            catSelect.addEventListener('change', () => {
                pending.categoria = catSelect.value;
                markDirty();
            });
            catBadge.replaceWith(catSelect);
        }

        const priceBadge = document.querySelector('.badge-price-mobile-hide');
        const currentPrice = (localData.rango_precio || priceBadge?.textContent || '').trim();
        const priceSelect = document.createElement('select');
        priceSelect.id = 'ce-select-precio';
        priceSelect.className = 'spe-ce-pill-select';
        priceSelect.setAttribute('aria-label', 'Cambiar rango de precio');
        OFFICIAL_PRICES.forEach(({ value, label }) => {
            const opt = document.createElement('option');
            opt.value = value;
            opt.textContent = label;
            if (value === currentPrice) opt.selected = true;
            priceSelect.appendChild(opt);
        });
        if (currentPrice && !OFFICIAL_PRICES.some((p) => p.value === currentPrice)) {
            const extra = document.createElement('option');
            extra.value = currentPrice;
            extra.textContent = currentPrice;
            extra.selected = true;
            priceSelect.prepend(extra);
        }
        priceSelect.addEventListener('change', () => {
            pending.rango_precio = priceSelect.value;
            markDirty();
        });
        if (priceBadge) {
            priceBadge.replaceWith(priceSelect);
        } else {
            const catSel = document.getElementById('ce-select-categoria');
            if (catSel && catSel.parentElement) catSel.parentElement.insertBefore(priceSelect, catSel.nextSibling);
        }

        bindField(document.querySelector('.profile-address'), 'direccion', '📍');
        const couponPercent = document.querySelector('.coupon-percent');
        bindField(couponPercent, 'descuento');
        if (couponPercent && couponPercent.parentElement) {
            const discChips = document.createElement('div');
            discChips.className = 'spe-ce-chips';
            ['10% OFF', '15% OFF', '20% OFF', '2x1'].forEach((val) => {
                const b = document.createElement('button');
                b.type = 'button';
                b.className = 'spe-ce-chip';
                b.textContent = val;
                b.addEventListener('click', () => {
                    couponPercent.textContent = val;
                    pending.descuento = val;
                    markDirty();
                });
                discChips.appendChild(b);
            });
            couponPercent.parentElement.appendChild(discChips);
        }

        // 2. Sobre nosotros + Servicios Extra inline
        const aboutP = document.getElementById('about-text-p');
        if (aboutP) {
            const wrapper = document.getElementById('about-text-wrapper');
            if (wrapper) wrapper.style.maxHeight = 'none';
            const mask = document.getElementById('about-fade-mask');
            if (mask) mask.style.display = 'none';
            bindField(aboutP, 'descripcion');

            const aboutCard = aboutP.closest('.content-card');
            if (aboutCard) {
                const srvBox = document.createElement('div');
                srvBox.className = 'spe-ce-inline-box';
                srvBox.innerHTML = `<span class="spe-ce-inline-label">Servicios extra (separados por coma) — Clic para editar</span><div id="ce-inline-servicios"></div>`;
                const srvDiv = srvBox.querySelector('#ce-inline-servicios');
                srvDiv.textContent = localData.servicios_extra || 'Wi-Fi, Climatizado, Estacionamiento';
                bindField(srvDiv, 'servicios_extra');

                const srvChips = document.createElement('div');
                srvChips.className = 'spe-ce-chips';
                ['Wi-Fi', 'Climatizado', 'Estacionamiento', 'Acepta Tarjeta', 'Servicio a Domicilio', 'Para Llevar'].forEach((srv) => {
                    const b = document.createElement('button');
                    b.type = 'button';
                    b.className = 'spe-ce-chip';
                    b.textContent = `+ ${srv}`;
                    b.addEventListener('click', () => {
                        const list = srvDiv.textContent.split(',').map((s) => s.trim()).filter(Boolean);
                        const idx = list.findIndex((s) => s.toLowerCase() === srv.toLowerCase());
                        if (idx >= 0) list.splice(idx, 1);
                        else list.push(srv);
                        srvDiv.textContent = list.join(', ');
                        pending.servicios_extra = srvDiv.textContent;
                        markDirty();
                    });
                    srvChips.appendChild(b);
                });
                srvBox.appendChild(srvChips);
                aboutCard.appendChild(srvBox);
            }
        }

        // 3. Sidebar: Horarios & Condiciones inline (even if empty!)
        const sidebar = document.querySelector('.sidebar-column');
        if (sidebar) {
            // Horarios
            let horariosH3 = Array.from(sidebar.querySelectorAll('h3')).find((h) => h.textContent.trim().toLowerCase() === 'horarios');
            let horariosP = horariosH3?.closest('.content-card, .sidebar-card, div')?.querySelector('p');
            if (!horariosP) {
                const hCard = document.createElement('div');
                hCard.className = 'content-card';
                hCard.innerHTML = `<h3>Horarios</h3><p id="ce-inline-horarios" style="margin-bottom:0; font-family:'Space Mono',monospace; font-size:0.85rem; white-space: pre-line;"></p>`;
                horariosP = hCard.querySelector('#ce-inline-horarios');
                horariosP.textContent = localData.horarios || 'Lun - Sáb: 09:00 - 20:00 (clic para editar)';
                sidebar.prepend(hCard);
            }
            bindField(horariosP, 'horarios');
            if (horariosP && horariosP.parentElement) {
                const hChips = document.createElement('div');
                hChips.className = 'spe-ce-chips';
                [
                    { label: 'Lun-Sáb', val: 'Lun - Vie: 09:00 - 19:00 | Sáb: 09:00 - 14:00' },
                    { label: 'Todos los días', val: 'Lun - Dom: 08:00 - 21:00' }
                ].forEach(({ label, val }) => {
                    const b = document.createElement('button');
                    b.type = 'button';
                    b.className = 'spe-ce-chip';
                    b.textContent = label;
                    b.addEventListener('click', () => {
                        horariosP.textContent = val;
                        pending.horarios = val;
                        markDirty();
                    });
                    hChips.appendChild(b);
                });
                horariosP.parentElement.appendChild(hChips);
            }

            // Condiciones
            let condH3 = Array.from(sidebar.querySelectorAll('h3')).find((h) => h.textContent.trim().toLowerCase() === 'condiciones');
            if (condH3) {
                const condCard = condH3.parentElement;
                const condBox = document.createElement('div');
                condBox.className = 'spe-ce-inline-box';
                condBox.innerHTML = `<span class="spe-ce-inline-label">Editar condiciones (una por línea)</span><div id="ce-inline-condiciones" style="white-space: pre-line;"></div>`;
                const condDiv = condBox.querySelector('#ce-inline-condiciones');
                condDiv.textContent = localData.condiciones || '';
                bindField(condDiv, 'condiciones');
                condCard.appendChild(condBox);
            }
        }

        // Hidden file inputs
        const fileInput = document.createElement('input');
        fileInput.type = 'file';
        fileInput.accept = 'image/jpeg,image/png,image/webp,image/gif';
        fileInput.style.display = 'none';
        document.body.appendChild(fileInput);

        const menuInput = document.createElement('input');
        menuInput.type = 'file';
        menuInput.accept = 'application/pdf,image/jpeg,image/png,image/webp';
        menuInput.style.display = 'none';
        document.body.appendChild(menuInput);

        let onFileChosen = null;
        fileInput.addEventListener('change', async () => {
            const file = fileInput.files?.[0];
            fileInput.value = '';
            if (file && onFileChosen) await onFileChosen(file);
        });

        const pickImage = (handler) => {
            onFileChosen = handler;
            fileInput.click();
        };

        // 4. Cover photo & Profile avatar buttons
        const heroBox = document.querySelector('.profile-hero');
        if (heroBox) {
            heroBox.removeAttribute('onclick');
            heroBox.removeAttribute('title');
            if (getComputedStyle(heroBox).position === 'static') heroBox.style.position = 'relative';
            const coverBtn = document.createElement('button');
            coverBtn.type = 'button';
            coverBtn.className = 'spe-ce-cam-btn';
            coverBtn.textContent = '📷 Cambiar portada';
            coverBtn.addEventListener('click', () => {
                pickImage(async (file) => {
                    try {
                        showToast('Subiendo foto de portada...');
                        const url = await uploadBusinessPhoto('portada', file);
                        let img = heroBox.querySelector('.profile-hero-img');
                        if (!img) {
                            img = document.createElement('img');
                            img.className = 'profile-hero-img';
                            heroBox.prepend(img);
                        }
                        img.src = `${url}?t=${Date.now()}`;
                        showToast('✓ Foto de portada actualizada');
                    } catch (err) { showToast(err.message); }
                });
            });
            heroBox.appendChild(coverBtn);
        }

        const avatarBox = document.querySelector('.profile-avatar');
        if (avatarBox) {
            if (getComputedStyle(avatarBox).position === 'static') avatarBox.style.position = 'relative';
            const avBtn = document.createElement('button');
            avBtn.type = 'button';
            avBtn.className = 'spe-ce-avatar-btn';
            avBtn.textContent = '📷 Foto';
            avBtn.addEventListener('click', () => {
                pickImage(async (file) => {
                    try {
                        showToast('Subiendo logo/foto de perfil...');
                        const url = await uploadBusinessPhoto('perfil', file);
                        const ph = avatarBox.querySelector('.profile-avatar-placeholder');
                        if (ph) ph.remove();
                        let img = avatarBox.querySelector('img');
                        if (!img) {
                            img = document.createElement('img');
                            avatarBox.prepend(img);
                        }
                        img.src = `${url}?t=${Date.now()}`;
                        showToast('✓ Foto de perfil actualizada');
                    } catch (err) { showToast(err.message); }
                });
            });
            avatarBox.appendChild(avBtn);
        }

        // 5. Gallery section (add photo + delete individual photo; auto-create card if empty)
        const panelDetalles = document.getElementById('panel-detalles');
        let galleryCard = Array.from(document.querySelectorAll('#panel-detalles .content-card')).find((c) =>
            c.querySelector('.gallery-grid')
        );
        if (!galleryCard && panelDetalles) {
            galleryCard = document.createElement('div');
            galleryCard.className = 'content-card';
            galleryCard.innerHTML = `<h3>Galería de fotos</h3><div class="gallery-grid"></div>`;
            panelDetalles.appendChild(galleryCard);
        }
        if (galleryCard) {
            const attachGalleryDeleteTool = (item, fotoName) => {
                if (!item || !fotoName) return;
                if (getComputedStyle(item).position === 'static') item.style.position = 'relative';
                const tools = document.createElement('div');
                tools.className = 'spe-ce-mini-tools';
                const delBtn = document.createElement('button');
                delBtn.type = 'button';
                delBtn.className = 'spe-ce-mini-btn danger';
                delBtn.textContent = '🗑';
                delBtn.title = 'Eliminar foto';
                delBtn.addEventListener('click', async (e) => {
                    e.stopPropagation();
                    if (!confirm('¿Eliminar esta foto de la galería?')) return;
                    const res = await fetch(`/api/comercios/${localId}/galeria`, {
                        method: 'DELETE',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ foto: fotoName })
                    });
                    if (res.ok) {
                        item.remove();
                        showToast('✓ Foto eliminada de la galería');
                    }
                });
                tools.appendChild(delBtn);
                item.appendChild(tools);
            };

            galleryCard.querySelectorAll('.gallery-item').forEach((item) => {
                attachGalleryDeleteTool(item, item.dataset.fotoName);
            });

            const addGalBtn = document.createElement('button');
            addGalBtn.type = 'button';
            addGalBtn.className = 'spe-ce-section-add';
            addGalBtn.textContent = '+ Subir foto a galería';
            addGalBtn.addEventListener('click', () => {
                pickImage(async (file) => {
                    try {
                        showToast('Subiendo foto a la galería...');
                        const dataUrl = await readDataUrl(file);
                        const res = await fetch(`/api/comercios/${localId}/foto`, {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ tipo: 'galeria', filename: file.name, dataUrl })
                        });
                        const data = await res.json();
                        if (!res.ok) throw new Error(data.error || 'Error al subir foto');

                        const grid = galleryCard.querySelector('.gallery-grid');
                        if (grid) {
                            const newItem = document.createElement('div');
                            newItem.className = 'gallery-item';
                            newItem.dataset.fotoName = data.filename;
                            const img = document.createElement('img');
                            img.src = `${data.url}?t=${Date.now()}`;
                            img.alt = file.name;
                            newItem.appendChild(img);
                            attachGalleryDeleteTool(newItem, data.filename);
                            grid.appendChild(newItem);
                        }
                        showToast('✓ Foto agregada a la galería sin perder tus cambios');
                    } catch (err) { showToast(err.message); }
                });
            });
            galleryCard.appendChild(addGalBtn);
        }

        // 6. Specials section (inline edit title, each card's title/desc/price/photo, delete, and add new WITHOUT page reload)
        let specialsCard = document.querySelector('.specials-card');
        if (!specialsCard && panelDetalles) {
            specialsCard = document.createElement('div');
            specialsCard.className = 'content-card specials-card';
            const h3Esp = document.createElement('h3');
            h3Esp.textContent = localData.titulo_especiales || 'Especiales para Estudiantes';
            const scrollCont = document.createElement('div');
            scrollCont.className = 'specials-scroll-container';
            specialsCard.appendChild(h3Esp);
            specialsCard.appendChild(scrollCont);
            panelDetalles.prepend(specialsCard);
        }
        if (specialsCard) {
            bindField(specialsCard.querySelector('h3'), 'titulo_especiales');

            const wireSpecialCard = (card) => {
                const espId = card.dataset.espId;
                if (!espId) return;
                card.removeAttribute('onclick');
                if (getComputedStyle(card).position === 'static') card.style.position = 'relative';

                const bindEsp = (el, field) => {
                    if (!el) return;
                    el.dataset.ceEspField = field;
                    el.setAttribute('contenteditable', 'true');
                    el.addEventListener('click', (e) => e.stopPropagation());
                    el.addEventListener('input', () => {
                        pendingEspeciales[espId] = pendingEspeciales[espId] || {};
                        pendingEspeciales[espId][field] = el.textContent.trim();
                        markDirty();
                    });
                };

                const body = card.querySelector('.special-product-body');
                if (body) {
                    const topDiv = body.querySelector('div') || body;
                    if (!topDiv.querySelector('p')) {
                        const p = document.createElement('p');
                        p.textContent = 'Clic para agregar descripción';
                        topDiv.appendChild(p);
                    }
                    if (!body.querySelector('.special-price-tag')) {
                        const span = document.createElement('span');
                        span.className = 'special-price-tag';
                        span.textContent = '$0 MXN';
                        body.appendChild(span);
                    }
                }

                bindEsp(card.querySelector('h4'), 'titulo');
                bindEsp(card.querySelector('p'), 'descripcion');
                bindEsp(card.querySelector('.special-price-tag'), 'precio');

                const tools = document.createElement('div');
                tools.className = 'spe-ce-mini-tools';

                const photoBtn = document.createElement('button');
                photoBtn.type = 'button';
                photoBtn.className = 'spe-ce-mini-btn';
                photoBtn.textContent = '📷';
                photoBtn.title = 'Cambiar foto del especial';
                photoBtn.addEventListener('click', (e) => {
                    e.stopPropagation();
                    pickImage(async (file) => {
                        try {
                            showToast('Subiendo foto del especial...');
                            const dataUrl = await readDataUrl(file);
                            const res = await fetch(`/api/comercios/${localId}/especiales/${espId}`, {
                                method: 'PUT',
                                headers: { 'Content-Type': 'application/json' },
                                body: JSON.stringify({ filename: file.name, dataUrl })
                            });
                            const data = await res.json();
                            if (res.ok && data.foto) {
                                const newSrc = `/static/fotos/${data.foto}?t=${Date.now()}`;
                                let img = card.querySelector('img.special-product-img');
                                if (img) {
                                    img.src = newSrc;
                                } else {
                                    const ph = card.querySelector('.special-product-img');
                                    img = document.createElement('img');
                                    img.className = 'special-product-img';
                                    img.src = newSrc;
                                    img.alt = card.querySelector('h4')?.textContent || 'Especial';
                                    if (ph) ph.replaceWith(img);
                                    else card.prepend(img);
                                }
                                showToast('✓ Foto del especial actualizada sin recargar');
                            }
                        } catch (err) { showToast(err.message); }
                    });
                });

                const delBtn = document.createElement('button');
                delBtn.type = 'button';
                delBtn.className = 'spe-ce-mini-btn danger';
                delBtn.textContent = '🗑';
                delBtn.title = 'Eliminar especial';
                delBtn.addEventListener('click', async (e) => {
                    e.stopPropagation();
                    if (!confirm('¿Eliminar esta promoción especial?')) return;
                    const res = await fetch(`/api/comercios/${localId}/especiales/${espId}`, { method: 'DELETE' });
                    if (res.ok) {
                        delete pendingEspeciales[espId];
                        card.remove();
                        showToast('✓ Especial eliminado');
                    }
                });

                tools.appendChild(photoBtn);
                tools.appendChild(delBtn);
                card.appendChild(tools);
            };

            specialsCard.querySelectorAll('.special-product-card').forEach(wireSpecialCard);

            const addEspBtn = document.createElement('button');
            addEspBtn.type = 'button';
            addEspBtn.className = 'spe-ce-section-add';
            addEspBtn.textContent = '+ Agregar Especial';
            addEspBtn.addEventListener('click', async () => {
                const payload = {
                    titulo: 'Nuevo Especial SPE',
                    descripcion: 'Haz clic aquí para describir este combo o promoción.',
                    precio: '$99 MXN'
                };
                const res = await fetch(`/api/comercios/${localId}/especiales`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload)
                });
                const data = await res.json();
                if (res.ok && data.id) {
                    const container = specialsCard.querySelector('.specials-scroll-container');
                    if (container) {
                        const newCard = document.createElement('div');
                        newCard.className = 'special-product-card';
                        newCard.dataset.espId = String(data.id);
                        newCard.innerHTML = `
                            <div class="special-product-img" style="display:flex; align-items:center; justify-content:center; color:#999; font-size:12px; font-family:'Space Mono',monospace;">SPE ESPECIAL</div>
                            <div class="special-product-body">
                                <div>
                                    <h4>${payload.titulo}</h4>
                                    <p>${payload.descripcion}</p>
                                </div>
                                <span class="special-price-tag">${payload.precio}</span>
                            </div>
                        `;
                        container.appendChild(newCard);
                        wireSpecialCard(newCard);
                        newCard.querySelector('h4')?.focus();
                    }
                    showToast('✓ Especial agregado en vivo (sin perder tus cambios)');
                }
            });
            specialsCard.appendChild(addEspBtn);
        }

        // 7. Upload Menu / Catalog button
        document.getElementById('spe-ce-menu').addEventListener('click', () => menuInput.click());
        menuInput.addEventListener('change', async () => {
            const file = menuInput.files?.[0];
            menuInput.value = '';
            if (!file) return;
            try {
                showToast('Subiendo menú / catálogo...');
                const dataUrl = await readDataUrl(file);
                const res = await fetch(`/api/comercios/${localId}/menu`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ filename: file.name, dataUrl })
                });
                const data = await res.json();
                if (!res.ok) throw new Error(data.error || 'Error al subir menú');
                showToast('✓ Menú / catálogo actualizado. Recargando...');
                setTimeout(() => window.location.reload(), 700);
            } catch (err) { showToast(err.message); }
        });

        // 8. Save all inline text + specials edits
        saveBtn.addEventListener('click', async () => {
            if (!isDirty) return;
            saveBtn.disabled = true;
            saveBtn.textContent = 'Guardando...';
            try {
                if (Object.keys(pending).length > 0) {
                    const res = await fetch(`/api/comercios/${localId}`, {
                        method: 'PUT',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify(pending)
                    });
                    const data = await res.json();
                    if (!res.ok) throw new Error(data.error || 'Error al guardar');
                }
                for (const [espId, espUpdates] of Object.entries(pendingEspeciales)) {
                    const res = await fetch(`/api/comercios/${localId}/especiales/${espId}`, {
                        method: 'PUT',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify(espUpdates)
                    });
                    if (!res.ok) throw new Error('Error al guardar un especial');
                }
                Object.keys(pending).forEach((k) => delete pending[k]);
                Object.keys(pendingEspeciales).forEach((k) => delete pendingEspeciales[k]);
                isDirty = false;
                setNavLocked(false);
                statusEl.classList.remove('dirty');
                labelEl.textContent = `Modo Edición Comercio (${username}) — Todo guardado`;
                saveBtn.textContent = 'Guardar cambios';
                showToast('✓ Todos los cambios guardados. Navegación desbloqueada.');
            } catch (err) {
                saveBtn.disabled = false;
                saveBtn.textContent = 'Guardar cambios';
                showToast(err.message || 'Error al guardar');
            }
        });

        // 9. Modal for Phone, Socials, Appointments & Google Maps
        const modalBg = document.createElement('div');
        modalBg.className = 'spe-ce-modal-bg';
        modalBg.innerHTML = `
            <div class="spe-ce-modal" role="dialog" aria-modal="true" aria-label="Editar contacto y redes del comercio">
                <div class="spe-ce-modal-head">
                    <h3>Contacto, Redes y Mapa</h3>
                    <button type="button" class="spe-ce-close" id="spe-ce-modal-close">&times;</button>
                </div>
                <form id="spe-ce-meta-form">
                    <div class="spe-ce-grid">
                        <div class="spe-ce-field"><label>Teléfono / WhatsApp</label><input id="ce-telefono" type="text"></div>
                        <div class="spe-ce-field"><label>Enlace de Citas / Reservas</label><input id="ce-citas" type="text"></div>
                        <div class="spe-ce-field"><label>Facebook (URL)</label><input id="ce-facebook" type="text"></div>
                        <div class="spe-ce-field"><label>Instagram (URL o @usuario)</label><input id="ce-instagram" type="text"></div>
                        <div class="spe-ce-field"><label>TikTok (URL o @usuario)</label><input id="ce-tiktok" type="text"></div>
                        <div class="spe-ce-field"><label>URL de Google Maps</label><input id="ce-mapa" type="text"></div>
                    </div>
                    <button type="submit" class="spe-ce-btn spe-ce-btn-save" style="width:100%; justify-content:center; padding:11px;">Guardar Contacto y Recargar</button>
                </form>
            </div>
        `;
        document.body.appendChild(modalBg);

        const closeModal = () => modalBg.classList.remove('open');
        document.getElementById('spe-ce-modal-close').addEventListener('click', closeModal);
        modalBg.addEventListener('click', (e) => { if (e.target === modalBg) closeModal(); });

        document.getElementById('spe-ce-meta').addEventListener('click', async () => {
            try {
                const res = await fetch(`/api/comercios/${localId}`, { cache: 'no-store' });
                const data = await res.json();
                if (!res.ok) throw new Error(data.error || 'No se pudieron cargar los datos');
                document.getElementById('ce-telefono').value = data.telefono || '';
                document.getElementById('ce-citas').value = data.enlace_citas || '';
                document.getElementById('ce-facebook').value = data.facebook || '';
                document.getElementById('ce-instagram').value = data.instagram || '';
                document.getElementById('ce-tiktok').value = data.tiktok || '';
                document.getElementById('ce-mapa').value = data.mapa_url || '';
                modalBg.classList.add('open');
            } catch (err) { showToast(err.message); }
        });

        document.getElementById('spe-ce-meta-form').addEventListener('submit', async (e) => {
            e.preventDefault();
            const payload = {
                telefono: document.getElementById('ce-telefono').value.trim(),
                enlace_citas: document.getElementById('ce-citas').value.trim(),
                facebook: document.getElementById('ce-facebook').value.trim(),
                instagram: document.getElementById('ce-instagram').value.trim(),
                tiktok: document.getElementById('ce-tiktok').value.trim(),
                mapa_url: document.getElementById('ce-mapa').value.trim()
            };
            try {
                const res = await fetch(`/api/comercios/${localId}`, {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload)
                });
                const data = await res.json();
                if (!res.ok) throw new Error(data.error || 'Error al guardar');
                closeModal();
                showToast('✓ Contacto y redes guardados. Actualizando vista...');
                setTimeout(() => window.location.reload(), 650);
            } catch (err) { showToast(err.message); }
        });
    };

    document.addEventListener('DOMContentLoaded', async () => {
        try {
            const res = await fetch(`/api/comercios/permiso?local_id=${localId}`, { cache: 'no-store' });
            if (!res.ok) return;
            const data = await res.json();
            if (data.canEdit) {
                initEditor(data.username || 'Admin', Boolean(data.isPatriarca), data.returnUrl || '/admin?tab=tab-local-form');
            }
        } catch (_) {}
    });
})();

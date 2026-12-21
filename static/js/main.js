document.addEventListener('DOMContentLoaded', () => {
    // Sticky header elevation on scroll
    const header = document.querySelector('.unified-header');
    if (header) {
        const updateHeaderShadow = () => {
            header.classList.toggle('scrolled', window.scrollY > 12);
        };
        updateHeaderShadow();
        window.addEventListener('scroll', updateHeaderShadow, { passive: true });
    }

    // Mobile navigation toggle
    const navToggleBtn = document.getElementById('nav-toggle-btn');
    const navMenuPanel = document.getElementById('nav-menu-panel');

    if (navToggleBtn && navMenuPanel) {
        navToggleBtn.addEventListener('click', () => {
            const isOpen = navMenuPanel.classList.toggle('active');
            navToggleBtn.setAttribute('aria-expanded', String(isOpen));
        });

        document.addEventListener('click', (event) => {
            if (
                navMenuPanel.classList.contains('active') &&
                !navMenuPanel.contains(event.target) &&
                !navToggleBtn.contains(event.target)
            ) {
                navMenuPanel.classList.remove('active');
                navToggleBtn.setAttribute('aria-expanded', 'false');
            }
        });
    }

    // Subtle scroll reveal animations
    const revealEls = document.querySelectorAll('.reveal');
    if (revealEls.length > 0 && 'IntersectionObserver' in window) {
        const observer = new IntersectionObserver(
            (entries) => {
                entries.forEach((entry) => {
                    if (entry.isIntersecting) {
                        entry.target.classList.add('visible');
                        observer.unobserve(entry.target);
                    }
                });
            },
            { threshold: 0.12 }
        );
        revealEls.forEach((el) => observer.observe(el));
    } else {
        revealEls.forEach((el) => el.classList.add('visible'));
    }

    // Ensure Virtual Assistant Widget is available across all pages
    if (!document.getElementById('spe-ai-widget')) {
        const widget = document.createElement('div');
        widget.id = 'spe-ai-widget';
        widget.innerHTML = `
            <button type="button" id="spe-ai-btn" title="Asistente Virtual SPE UNACAR" aria-label="Abrir asistente virtual" aria-expanded="false" aria-controls="spe-ai-chatbox">💬</button>
            <div id="spe-ai-chatbox" role="dialog" aria-label="Asistente SPE UNACAR">
                <div class="spe-ai-header">
                    <div class="spe-ai-status">
                        <span class="spe-ai-dot" aria-hidden="true"></span>
                        <span>Asistente SPE UNACAR</span>
                    </div>
                    <button type="button" id="spe-ai-close" aria-label="Cerrar asistente">&times;</button>
                </div>
                <div id="spe-ai-messages" aria-live="polite">
                    <div class="spe-ai-msg spe-ai-bot">¡Hola! Soy el asistente de <strong>SPE UNACAR</strong>. ¿En qué puedo ayudarte hoy?</div>
                </div>
                <div class="spe-ai-quick-replies" aria-label="Preguntas frecuentes">
                    <button type="button" class="spe-quick-btn" data-question="¿Cómo me uno?">Membresía</button>
                    <button type="button" class="spe-quick-btn" data-question="¿Quiénes integran la Mesa Directiva?">Directiva</button>
                    <button type="button" class="spe-quick-btn" data-question="¿Qué actividades realizan?">Actividades</button>
                    <button type="button" class="spe-quick-btn" data-question="¿Cuál es el contacto oficial?">Contacto</button>
                </div>
                <form id="spe-ai-form">
                    <input type="text" id="spe-ai-input" placeholder="Escribe tu consulta..." aria-label="Escribe tu pregunta" autocomplete="off" required>
                    <button type="submit" id="spe-ai-submit" aria-label="Enviar mensaje">➤</button>
                </form>
            </div>
        `;
        document.body.appendChild(widget);
    }

    // Virtual Assistant Logic
    const speBtn = document.getElementById('spe-ai-btn');
    const speBox = document.getElementById('spe-ai-chatbox');
    const speClose = document.getElementById('spe-ai-close');
    const speForm = document.getElementById('spe-ai-form');
    const speInput = document.getElementById('spe-ai-input');
    const speMessages = document.getElementById('spe-ai-messages');

    const toggleChatbox = (forceState) => {
        if (!speBox || !speBtn) return;
        const shouldOpen = typeof forceState === 'boolean'
            ? forceState
            : !speBox.classList.contains('open');
        speBox.classList.toggle('open', shouldOpen);
        speBtn.setAttribute('aria-expanded', String(shouldOpen));
        if (shouldOpen && speInput) {
            speInput.focus();
        }
    };

    if (speBtn && speBox && speClose) {
        speBtn.addEventListener('click', () => toggleChatbox());
        speClose.addEventListener('click', () => toggleChatbox(false));

        document.addEventListener('keydown', (event) => {
            if (event.key === 'Escape' && speBox.classList.contains('open')) {
                toggleChatbox(false);
            }
        });
    }

    const getAssistantReply = (rawText) => {
        const text = rawText
            .toLowerCase()
            .normalize('NFD')
            .replace(/[\u0300-\u036f]/g, '');

        if (/(membres|unirme|unete|card|registrar|inscrib|uno)/.test(text)) {
            return 'Para integrarte a SPE UNACAR, entra a la sección "Únete" (unete.html), completa el formulario con tu matrícula y correo institucional, y la coordinación de Membership te contactará.';
        }
        if (/(directiv|president|vicepresid|secretar|tesorer|mesa|lider)/.test(text)) {
            return 'La Mesa Directiva 2025–2026 está integrada por Ezequías Morales Hernández (Presidencia), Leidy Landero Franco (Vicepresidencia), Johanzy Yerenia Ríos Urbina (Secretaría), Elim Poot Carrillo (Tesorería) y Erick Josué Pérez Sánchez (Membership).';
        }
        if (/(actividad|evento|conferenc|visita|petrobowl|taller|foro|comunidad)/.test(text)) {
            return 'Realizamos conferencias técnicas, visitas industriales (PEMEX, Halliburton, SLB), preparación para PetroBowl y Drillbotics, talleres de seguridad y voluntariado SPE Cares. Explora la galería completa en "Actividades".';
        }
        if (/(convenio|directorio|aliado|empresa|pemex|halliburton|slb)/.test(text)) {
            return 'Mantenemos vinculación con PEMEX, Halliburton, SLB, DC Training Center, UNACAR y SPE Internacional. Consulta los detalles en la sección "Directorio".';
        }
        if (/(correo|contacto|email|ubicacion|direccion|donde|redes|instagram|facebook)/.test(text)) {
            return 'Ubicación: Calle 56 Núm. 4 Esq. Av. Concordia, Col. Benito Juárez, CP 24180, Ciudad del Carmen, Campeche. Correo oficial: unacarspe.sc@gmail.com | Instagram y Facebook: @spe_unacar.';
        }
        if (/(hola|buen|saludo|hey)/.test(text)) {
            return '¡Hola! Puedo orientarte sobre membresía, actividades, mesa directiva, convenios o datos de contacto del Capítulo Estudiantil SPE UNACAR.';
        }
        return 'Gracias por escribirnos. Puedes consultarme sobre membresía, actividades, mesa directiva, directorio de convenios o contacto, o enviarnos un correo a unacarspe.sc@gmail.com.';
    };

    const submitAssistantMessage = (userText) => {
        if (!userText || !speMessages) return;

        const userMsg = document.createElement('div');
        userMsg.className = 'spe-ai-msg spe-ai-user';
        userMsg.textContent = userText;
        speMessages.appendChild(userMsg);

        const botMsg = document.createElement('div');
        botMsg.className = 'spe-ai-msg spe-ai-bot';
        botMsg.textContent = getAssistantReply(userText);
        speMessages.appendChild(botMsg);
        speMessages.scrollTop = speMessages.scrollHeight;
    };

    if (speForm && speInput && speMessages) {
        speForm.addEventListener('submit', (event) => {
            event.preventDefault();
            const userText = speInput.value.trim();
            if (!userText) return;
            speInput.value = '';
            submitAssistantMessage(userText);
        });

        document.querySelectorAll('.spe-quick-btn').forEach((btn) => {
            btn.addEventListener('click', () => {
                const question = btn.dataset.question;
                if (question) submitAssistantMessage(question);
            });
        });
    }

    // Photo sliders with live counter (Actividades)
    document.querySelectorAll('.activity-img-box').forEach((box) => {
        const slider = box.querySelector('.photo-slider');
        if (!slider) return;
        const images = slider.querySelectorAll('img');
        const counter = box.querySelector('.photo-counter');

        const updateCounter = () => {
            if (!counter || images.length <= 1) return;
            const index = Math.round(slider.scrollLeft / Math.max(slider.clientWidth, 1)) + 1;
            const clamped = Math.min(Math.max(index, 1), images.length);
            counter.textContent = `${clamped} / ${images.length}`;
        };

        slider.addEventListener('scroll', updateCounter, { passive: true });
        updateCounter();

        box.querySelectorAll('.photo-nav-btn').forEach((button) => {
            button.addEventListener('click', () => {
                const direction = Number(button.dataset.direction || 1);
                const width = slider.clientWidth;
                const maxScroll = slider.scrollWidth - width;

                if (direction > 0 && slider.scrollLeft >= maxScroll - 4) {
                    slider.scrollTo({ left: 0, behavior: 'smooth' });
                } else if (direction < 0 && slider.scrollLeft <= 4) {
                    slider.scrollTo({ left: maxScroll, behavior: 'smooth' });
                } else {
                    slider.scrollBy({ left: direction * width, behavior: 'smooth' });
                }
            });
        });
    });

    // Category filter for Actividades
    const activityFilterPills = document.querySelectorAll('[data-activity-filter]');
    const activityCards = document.querySelectorAll('.activity-card[data-category]');

    if (activityFilterPills.length > 0 && activityCards.length > 0) {
        activityFilterPills.forEach((pill) => {
            pill.addEventListener('click', () => {
                activityFilterPills.forEach((p) => p.classList.remove('active'));
                pill.classList.add('active');
                const category = pill.dataset.activityFilter || 'todas';

                activityCards.forEach((card) => {
                    const matches = category === 'todas' || card.dataset.category === category;
                    card.classList.toggle('hidden', !matches);
                });
            });
        });
    }

    // Fullscreen Lightbox for activity gallery photos
    const gallerySliders = document.querySelectorAll('.photo-slider');
    if (gallerySliders.length > 0) {
        const lightbox = document.createElement('div');
        lightbox.id = 'spe-lightbox';
        lightbox.className = 'spe-lightbox';
        lightbox.setAttribute('role', 'dialog');
        lightbox.setAttribute('aria-modal', 'true');
        lightbox.setAttribute('aria-label', 'Visor de fotografía');
        lightbox.innerHTML = `
            <div class="spe-lightbox-topbar">
                <div class="spe-lightbox-meta">
                    <span class="spe-lightbox-title" id="spe-lb-title"></span>
                    <span class="spe-lightbox-counter" id="spe-lb-counter"></span>
                </div>
                <button type="button" class="spe-lightbox-close" id="spe-lb-close" aria-label="Cerrar visor">&times;</button>
            </div>
            <button type="button" class="spe-lightbox-nav prev" id="spe-lb-prev" aria-label="Imagen anterior">‹</button>
            <div class="spe-lightbox-stage">
                <img src="" alt="" class="spe-lightbox-img" id="spe-lb-img">
            </div>
            <button type="button" class="spe-lightbox-nav next" id="spe-lb-next" aria-label="Imagen siguiente">›</button>
            <p class="spe-lightbox-caption" id="spe-lb-caption"></p>
        `;
        document.body.appendChild(lightbox);

        const lbImg = document.getElementById('spe-lb-img');
        const lbTitle = document.getElementById('spe-lb-title');
        const lbCounter = document.getElementById('spe-lb-counter');
        const lbCaption = document.getElementById('spe-lb-caption');
        const lbClose = document.getElementById('spe-lb-close');
        const lbPrev = document.getElementById('spe-lb-prev');
        const lbNext = document.getElementById('spe-lb-next');

        let currentGroup = [];
        let currentIndex = 0;
        let currentTitle = '';

        const renderLightbox = () => {
            const item = currentGroup[currentIndex];
            if (!item) return;
            lbImg.src = item.src;
            lbImg.alt = item.alt || currentTitle;
            lbTitle.textContent = currentTitle;
            lbCaption.textContent = item.alt || '';
            const hasMultiple = currentGroup.length > 1;
            lbCounter.textContent = hasMultiple ? `${currentIndex + 1} / ${currentGroup.length}` : '1 / 1';
            lbPrev.classList.toggle('hidden', !hasMultiple);
            lbNext.classList.toggle('hidden', !hasMultiple);
        };

        const openLightbox = (images, index, title) => {
            currentGroup = images;
            currentIndex = index;
            currentTitle = title;
            renderLightbox();
            lightbox.classList.add('open');
            document.body.style.overflow = 'hidden';
            lbClose.focus();
        };

        const closeLightbox = () => {
            lightbox.classList.remove('open');
            document.body.style.overflow = '';
        };

        const stepLightbox = (delta) => {
            if (currentGroup.length <= 1) return;
            currentIndex = (currentIndex + delta + currentGroup.length) % currentGroup.length;
            renderLightbox();
        };

        gallerySliders.forEach((slider) => {
            const box = slider.closest('.activity-img-box');
            const card = slider.closest('.activity-card');
            const title = card?.querySelector('.activity-title')?.textContent?.trim() || 'Galería SPE UNACAR';
            const imgs = Array.from(slider.querySelectorAll('img'));

            if (box && !box.querySelector('.photo-zoom-hint')) {
                const hint = document.createElement('span');
                hint.className = 'photo-zoom-hint';
                hint.setAttribute('aria-hidden', 'true');
                hint.textContent = 'Ampliar';
                box.appendChild(hint);
            }

            // Event delegation so dynamically loaded/edited gallery images always open in Lightbox
            slider.addEventListener('click', (event) => {
                const clickedImg = event.target.closest('img');
                if (!clickedImg || !slider.contains(clickedImg)) return;
                const currentImgs = Array.from(slider.querySelectorAll('img'));
                const idx = currentImgs.indexOf(clickedImg);
                if (idx === -1) return;
                const group = currentImgs.map((el) => ({ src: el.src, alt: el.alt }));
                openLightbox(group, idx, title);
            });
        });

        lbClose.addEventListener('click', closeLightbox);
        lbPrev.addEventListener('click', () => stepLightbox(-1));
        lbNext.addEventListener('click', () => stepLightbox(1));

        lightbox.addEventListener('click', (event) => {
            if (event.target === lightbox) {
                closeLightbox();
            }
        });

        document.addEventListener('keydown', (event) => {
            if (!lightbox.classList.contains('open')) return;
            if (event.key === 'Escape') closeLightbox();
            if (event.key === 'ArrowRight') stepLightbox(1);
            if (event.key === 'ArrowLeft') stepLightbox(-1);
        });
    }

    // Directory search, category filter & dynamic result counter (Directorio)
    const dirFilterPills = document.querySelectorAll('[data-filter]');
    const searchInput = document.getElementById('directory-search');
    const partnerCards = document.querySelectorAll('.partner-card');
    const dirCount = document.getElementById('directory-count');
    const dirEmpty = document.getElementById('directory-empty');
    const dirResetBtn = document.getElementById('directory-reset-btn');

    if (partnerCards.length > 0) {
        let activeCategory = 'todos';

        const applyDirectoryFilters = () => {
            const query = (searchInput?.value || '')
                .toLowerCase()
                .normalize('NFD')
                .replace(/[\u0300-\u036f]/g, '')
                .trim();

            let visibleCount = 0;

            partnerCards.forEach((card) => {
                const category = card.dataset.category || '';
                const text = card.textContent
                    .toLowerCase()
                    .normalize('NFD')
                    .replace(/[\u0300-\u036f]/g, '');

                const matchesCategory = activeCategory === 'todos' || category === activeCategory;
                const matchesQuery = !query || text.includes(query);
                const isVisible = matchesCategory && matchesQuery;
                card.classList.toggle('hidden', !isVisible);
                if (isVisible) visibleCount++;
            });

            if (dirCount) {
                const label = visibleCount === 1 ? 'alianza' : 'alianzas';
                dirCount.textContent = `Mostrando ${visibleCount} de ${partnerCards.length} ${label}`;
            }

            if (dirEmpty) {
                dirEmpty.classList.toggle('visible', visibleCount === 0);
            }
        };

        dirFilterPills.forEach((pill) => {
            pill.addEventListener('click', () => {
                dirFilterPills.forEach((p) => p.classList.remove('active'));
                pill.classList.add('active');
                activeCategory = pill.dataset.filter || 'todos';
                applyDirectoryFilters();
            });
        });

        if (searchInput) {
            searchInput.addEventListener('input', applyDirectoryFilters);
        }

        if (dirResetBtn) {
            dirResetBtn.addEventListener('click', () => {
                activeCategory = 'todos';
                if (searchInput) searchInput.value = '';
                dirFilterPills.forEach((p) => p.classList.toggle('active', p.dataset.filter === 'todos'));
                applyDirectoryFilters();
            });
        }

        applyDirectoryFilters();
    }

    // Membership registration form (Únete)
    const joinForm = document.getElementById('join-form');
    const joinFeedback = document.getElementById('join-feedback');

    if (joinForm && joinFeedback) {
        joinForm.addEventListener('submit', (event) => {
            event.preventDefault();
            const nombre = joinForm.querySelector('#nombre')?.value.trim();
            const matricula = joinForm.querySelector('#matricula')?.value.trim();
            const correo = joinForm.querySelector('#correo')?.value.trim();
            const carrera = joinForm.querySelector('#carrera')?.value.trim();

            if (!nombre || !matricula || !correo || !carrera) {
                joinFeedback.className = 'form-feedback error';
                joinFeedback.textContent = 'Por favor completa todos los campos obligatorios antes de enviar tu solicitud.';
                return;
            }

            if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(correo)) {
                joinFeedback.className = 'form-feedback error';
                joinFeedback.textContent = 'Por favor ingresa un correo electrónico válido.';
                return;
            }

            joinFeedback.className = 'form-feedback success';
            joinFeedback.textContent = `¡Solicitud recibida, ${nombre}! Hemos registrado tu interés y nos pondremos en contacto contigo al correo ${correo} para completar tu alta en SPE UNACAR.`;
            joinForm.reset();
        });
    }
});

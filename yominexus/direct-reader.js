/* Suwayomi direct reading inside Jellyfin; no native download queue. */
(() => {
  'use strict';
  if (window.YomiNexusDirectReader) return;
  const stylesheet = document.createElement('style');
  stylesheet.textContent = /* DIRECT_READER_CSS */ ""; document.head.append(stylesheet);
  let active = null;
  const make = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const button = (label, action, cls = '') => {
    const node = make('button', 'ldr-button ' + cls, label);
    node.type = 'button'; node.addEventListener('click', action); return node;
  };
  async function api(route, body, keepalive = false, signal) {
    const token = window.ApiClient?.accessToken?.();
    if (!token) throw Error('Reconnecte-toi à Jellyfin.');
    const response = await fetch('/yominexus/requests/search', {
      method: 'POST', redirect: 'error', keepalive,
      signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(60000)]) : AbortSignal.timeout(60000),
      headers: {'X-Emby-Token': token, Authorization: 'MediaBrowser Token="' + token + '"',
        'Content-Type': 'application/json'}, body: JSON.stringify({...body, directReader: route})
    });
    if (route === 'image' && response.ok) {
      if (!response.headers.get('content-type')?.startsWith('image/')) throw Error('Image indisponible.');
      return response.blob();
    }
    const data = await response.json();
    if (!response.ok) throw Error(data.error || 'La lecture directe est indisponible.');
    return data;
  }
  function open(options) {
    if (active) active.close();
    const dialog = make('dialog', 'ldr-dialog');
    dialog.setAttribute('aria-label', 'Lecture directe');
    const head = make('header', 'ldr-head'), heading = make('div', 'ldr-heading');
    const eyebrow = make('small', 'ldr-eyebrow', 'LECTURE DIRECTE'), title = make('strong', '', options.title || 'Manga');
    heading.append(eyebrow, title);
    const listButton = button('Chapitres', () => showList()), closeButton = button('Fermer', close);
    const fullscreenButton = button('Plein écran', toggleFullscreen);
    fullscreenButton.setAttribute('aria-label', 'Passer en plein écran');
    fullscreenButton.setAttribute('aria-pressed', 'false');
    head.append(heading, listButton, fullscreenButton, closeButton);
    const tools = make('div', 'ldr-tools'), body = make('div', 'ldr-body'), foot = make('footer', 'ldr-foot');
    const notice = make('p', 'ldr-notice', 'Chargement des chapitres…');
    notice.setAttribute('role', 'status');
    dialog.append(head, tools, body, foot, notice); document.body.append(dialog);
    let series = null, current = null, page = 0, revision = 0, finished = false, destroyed = false;
    let mode = options.kind === 'webtoon' ? 'vertical' : 'page', width = false;
    const display = make('select', 'ldr-select');
    display.setAttribute('aria-label', 'Mode de lecture');
    for (const [value, label] of [['page', 'Page par page'], ['vertical', 'Webtoon · défilement vertical']]) {
      const option = make('option', '', label);
      option.value = value;
      display.append(option);
    }
    display.value = mode;
    display.addEventListener('change', () => {
      mode = display.value;
      if (!current) return;
      flush();
      renderReader();
      display.focus();
    });
    let saveTimer = null, pending = null, saveChain = Promise.resolve(), observer = null, raf = null;
    let loaded = new Set(), figures = [], chapterTitle = null, position = null, pageInput = null;
    let fullscreen = false, nativeFullscreen = false, browserFullscreenOwned = false, chromeTimer = null;
    let gesture = null, suppressClickUntil = 0;
    const slides = new Map();
    const lifetime = new AbortController();
    let view = new AbortController();
    const imageUrls = new Map();
    function releaseImage(img) {
      const url = imageUrls.get(img);
      if (url) { URL.revokeObjectURL(url); imageUrls.delete(img); }
    }

    function showControls() {
      clearTimeout(chromeTimer); dialog.classList.remove('controls-hidden');
      if (current) chromeTimer = setTimeout(() => {
        if (current && !dialog.contains(document.activeElement?.closest('input,select')))
          dialog.classList.add('controls-hidden');
      }, 2500);
    }
    function updateFullscreen(value) {
      fullscreen = value; dialog.classList.toggle('ldr-fullscreen', value);
      fullscreenButton.textContent = value ? 'Réduire' : 'Plein écran';
      fullscreenButton.setAttribute('aria-label', value ? 'Quitter le plein écran' : 'Passer en plein écran');
      fullscreenButton.setAttribute('aria-pressed', String(value)); showControls();
    }
    function fullscreenChanged() {
      if (!nativeFullscreen) updateFullscreen(Boolean(document.fullscreenElement));
    }
    async function exitFullscreen() {
      if (nativeFullscreen) {
        try { window.NativeShell?.disableFullscreen?.(); } catch {}
        nativeFullscreen = false;
      }
      if (browserFullscreenOwned && document.fullscreenElement) {
        try { await document.exitFullscreen(); } catch {}
      }
      browserFullscreenOwned = false; updateFullscreen(false);
    }
    async function toggleFullscreen() {
      if (fullscreen) return exitFullscreen();
      try {
        // Native Jellyfin Android exposes its own immersive-mode bridge.
        if (window.NativeShell?.enableFullscreen && window.NativeShell?.disableFullscreen) {
          window.NativeShell.enableFullscreen(); nativeFullscreen = true; updateFullscreen(true);
        } else if (document.documentElement.requestFullscreen && document.fullscreenEnabled) {
          // HTML dialog elements cannot themselves be fullscreen targets.
          await document.documentElement.requestFullscreen();
          browserFullscreenOwned = true; updateFullscreen(true);
        } else status('Le plein écran n’est pas disponible dans ce navigateur.', true);
      } catch { status('Le plein écran n’a pas pu être activé. Réessaie avec le bouton.', true); }
    }
    document.addEventListener('fullscreenchange', fullscreenChanged);
    dialog.addEventListener('pointermove', event => { if (event.pointerType === 'mouse') showControls(); });
    // Leave vertical scrolling and pinch zoom to the browser. Only a single,
    // horizontal gesture in fitted page mode turns a page.
    body.addEventListener('pointerdown', event => {
      if (event.pointerType === 'mouse' || !event.isPrimary) { gesture = null; placeSlides(); return; }
      if (!current || mode !== 'page' || width || event.target.closest('button,input,select')) return;
      gesture = {id: event.pointerId, x: event.clientX, y: event.clientY,
        time: performance.now(), chapter: current, page};
    });
    body.addEventListener('pointermove', event => {
      if (!gesture || gesture.id !== event.pointerId) return;
      const dx = event.clientX - gesture.x, dy = event.clientY - gesture.y;
      if (Math.abs(dy) > Math.abs(dx) && Math.abs(dy) > 12) { gesture = null; placeSlides(); return; }
      if (Math.abs(dx) > 8) {
        gesture.dragged = true;
        const edge = page === 0 && dx > 0 || page === current.pageCount - 1 && dx < 0;
        placeSlides(edge ? dx * .2 : dx, true);
      }
    });
    body.addEventListener('pointercancel', () => { gesture = null; placeSlides(); });
    body.addEventListener('pointerup', event => {
      const start = gesture; gesture = null;
      if (!start || start.id !== event.pointerId || start.chapter !== current || start.page !== page ||
          mode !== 'page' || width) { placeSlides(); return; }
      const dx = event.clientX - start.x, dy = event.clientY - start.y;
      if (start.dragged) suppressClickUntil = performance.now() + 500;
      if (Math.abs(dx) < 50 || Math.abs(dx) < Math.abs(dy) * 1.5) { placeSlides(); return; }
      suppressClickUntil = performance.now() + 500;
      goPage(page + (dx < 0 ? 1 : -1));
    });
    body.addEventListener('click', event => {
      if (performance.now() < suppressClickUntil || !current || event.target.closest('button,input,select')) return;
      if (event.pointerType === 'mouse') { showControls(); return; }
      if (dialog.classList.contains('controls-hidden')) showControls();
      else { clearTimeout(chromeTimer); dialog.classList.add('controls-hidden'); }
    });
    for (const panel of [head, tools, foot]) panel.addEventListener('focusin', showControls);

    function status(text, error = false) { notice.textContent = text; notice.classList.toggle('is-error', error); }
    function queueSave(completed = false) {
      if (!current || !loaded.has(page)) return;
      pending = {ticket: current.ticket, mangaId: options.mangaId, chapterId: current.chapterId, page,
        completed: !!completed && page === current.pageCount - 1};
      clearTimeout(saveTimer); saveTimer = setTimeout(() => flush(), 900);
    }
    function flush(keepalive = false) {
      clearTimeout(saveTimer);
      if (!pending) return saveChain;
      const record = pending; pending = null;
      saveChain = saveChain.catch(() => {}).then(() => api('progress', record, keepalive)).then(() => {
        const chapter = series?.chapters.find(c => c.id === record.chapterId);
        if (chapter) Object.assign(chapter, {page: record.page, completed: record.completed,
          pageCount: current?.chapterId === record.chapterId ? current.pageCount : chapter.pageCount});
        if (series) {
          series.hasProgress = true;
          const index = series.chapters.findIndex(c => c.id === record.chapterId);
          series.resumeChapterId = record.completed && series.chapters[index + 1]
            ? series.chapters[index + 1].id : record.chapterId;
        }
      }).catch(() => {
        if (!pending) pending = record;
        if (!destroyed) status('Progression non enregistrée. La lecture reste disponible ; réessaie avant de fermer.', true);
      });
      return saveChain;
    }
    function teardownView() {
      view.abort(); view = new AbortController();
      for (const img of imageUrls.keys()) releaseImage(img);
      gesture = null;
      slides.clear();
      observer?.disconnect(); observer = null;
      if (raf !== null) cancelAnimationFrame(raf);
      raf = null; body.removeEventListener('scroll', verticalScroll);
    }
    function close() {
      if (destroyed) return;
      destroyed = true; revision++; flush(true); teardownView();
      lifetime.abort(); view.abort();
      clearTimeout(chromeTimer); exitFullscreen(); clearTimeout(chromeTimer);
      document.removeEventListener('fullscreenchange', fullscreenChanged);
      document.removeEventListener('keydown', keys, true);
      window.removeEventListener('pagehide', onPageHide);
      window.removeEventListener('hashchange', close);
      if (dialog.open) dialog.close(); dialog.remove(); if (active?.dialog === dialog) active = null;
    }
    function onPageHide() { flush(true); }
    dialog.addEventListener('cancel', event => { event.preventDefault(); fullscreen ? exitFullscreen() : close(); });
    dialog.addEventListener('close', close);
    document.addEventListener('keydown', keys, true);
    window.addEventListener('pagehide', onPageHide);
    window.addEventListener('hashchange', close);
    active = {dialog, close}; dialog.showModal();

    async function loadList(refresh = false) {
      const generation = ++revision;
      status('Chargement des chapitres…'); body.replaceChildren(); tools.replaceChildren(); foot.replaceChildren();
      try {
        const result = await api('chapters', {mangaId: options.mangaId, refresh}, false, lifetime.signal);
        if (destroyed || generation !== revision) return;
        series = result; title.textContent = result.title; showList();
      } catch (error) {
        if (destroyed || generation !== revision) return;
        status(error.message, true); body.append(button('Réessayer', () => loadList(refresh)));
      }
    }
    async function showList() {
      await flush(); if (destroyed || !series) return;
      revision++; teardownView(); current = null; loaded.clear();
      dialog.classList.remove('ldr-reading'); showControls();
      tools.replaceChildren(); body.replaceChildren(); foot.replaceChildren(); body.className = 'ldr-body is-list';
      status('Les pages sont chargées au fil de la lecture. Ta progression est liée à ton compte Jellyfin.');
      listButton.hidden = true;
      const intro = make('section', 'ldr-intro');
      intro.append(make('p', 'ldr-source', options.sourceName || ''), make('h2', '', series.title),
        make('p', '', series.chapters.length + ' entrées disponibles · chapitres ou tomes'));
      const actions = make('div', 'ldr-actions');
      if (series.resumeChapterId) actions.append(button(series.hasProgress ? 'Reprendre la lecture' : 'Commencer la lecture',
        () => openChapter(series.resumeChapterId), 'is-primary'));
      actions.append(display);
      actions.append(button('Actualiser les chapitres', () => loadList(true)));
      const filter = make('input', 'ldr-filter'); filter.type = 'search';
      filter.placeholder = 'Filtrer les chapitres'; filter.setAttribute('aria-label', filter.placeholder);
      intro.append(actions, filter); body.append(intro);
      const chapters = make('div', 'ldr-chapters'); body.append(chapters);
      function render() {
        const query = filter.value.trim().toLocaleLowerCase('fr'); chapters.replaceChildren();
        for (const chapter of series.chapters) {
          if (query && !(chapter.name + ' ' + (chapter.scanlator || '')).toLocaleLowerCase('fr').includes(query)) continue;
          const row = button('', () => openChapter(chapter.id), 'ldr-chapter');
          const text = make('div'); text.append(make('strong', '', chapter.name));
          if (chapter.scanlator) text.append(make('small', '', chapter.scanlator));
          const state = chapter.completed ? 'Lu' : chapter.page !== null && chapter.page !== undefined
            ? 'Page ' + (chapter.page + 1) + ' / ' + chapter.pageCount : 'Lire';
          row.append(text, make('span', 'ldr-chapter-state', state)); chapters.append(row);
        }
        if (!chapters.childElementCount) chapters.append(make('p', '', 'Aucun chapitre correspondant.'));
      }
      filter.addEventListener('input', render); render();
    }
    async function openChapter(cid) {
      await flush(); if (destroyed) return;
      const generation = ++revision; teardownView(); current = null;
      listButton.hidden = false; tools.replaceChildren(); foot.replaceChildren(); body.replaceChildren();
      body.className = 'ldr-body'; status('Ouverture du chapitre…');
      try {
        const result = await api('open', {mangaId: options.mangaId, chapterId: cid}, false, lifetime.signal);
        if (destroyed || generation !== revision) return;
        current = result; page = result.page; finished = result.completed; renderReader();
      } catch (error) {
        if (destroyed || generation !== revision) return;
        status(error.message, true); body.append(button('Réessayer ce chapitre', () => openChapter(cid)));
      }
    }
    function chapterStep(delta) {
      const index = series.chapters.findIndex(c => c.id === current?.chapterId);
      const target = series.chapters[index + delta]; if (target) openChapter(target.id);
    }
    function updatePosition() {
      if (!current || !position) return;
      position.textContent = (page + 1) + ' / ' + current.pageCount;
      pageInput.value = String(page + 1);
      const previous = tools.querySelector('[data-step="-1"]'), next = tools.querySelector('[data-step="1"]');
      if (previous) previous.disabled = page <= 0;
      if (next) next.disabled = page >= current.pageCount - 1;
    }
    function renderReader() {
      dialog.classList.add('ldr-reading');
      teardownView(); loaded.clear(); figures = []; tools.replaceChildren(); foot.replaceChildren();
      body.replaceChildren(); body.className = 'ldr-body is-reading ' + (mode === 'vertical' ? 'is-vertical' : 'is-paged') + (width ? ' fit-width' : '');
      const index = series.chapters.findIndex(c => c.id === current.chapterId);
      chapterTitle = make('span', 'ldr-chapter-title', current.name);
      const prev = button('Page précédente', () => goPage(page - 1)), next = button('Page suivante', () => goPage(page + 1));
      prev.dataset.step = '-1'; next.dataset.step = '1';
      position = make('span', 'ldr-position'); position.setAttribute('aria-live', 'polite');
      pageInput = make('input', 'ldr-page-input'); pageInput.type = 'number'; pageInput.inputMode = 'numeric';
      pageInput.min = '1'; pageInput.max = String(current.pageCount); pageInput.setAttribute('aria-label', 'Aller à la page');
      pageInput.addEventListener('change', () => goPage(Number(pageInput.value) - 1));
      tools.append(chapterTitle, display, prev, position, next, pageInput);
      if (mode === 'page') tools.append(button(width ? 'Ajuster à l’écran' : 'Ajuster à la largeur', () => { width = !width; renderReader(); }));
      const before = button('Chapitre précédent', () => chapterStep(-1)), after = button('Chapitre suivant', () => chapterStep(1));
      before.disabled = index <= 0; after.disabled = index >= series.chapters.length - 1;
      foot.append(before, after); updatePosition();
      showControls();
      if (mode === 'vertical') {
        for (let number = 0; number < current.pageCount; number++) {
          const frame = make('figure', 'ldr-frame'); frame.dataset.page = String(number);
          frame.setAttribute('aria-label', 'Page ' + (number + 1)); figures.push(frame); body.append(frame);
        }
        observer = new IntersectionObserver(entries => {
          for (const entry of entries) if (entry.isIntersecting) loadImage(Number(entry.target.dataset.page), entry.target);
        }, {root: body, rootMargin: '600px 0px'});
        figures.forEach(frame => observer.observe(frame));
        body.addEventListener('scroll', verticalScroll, {passive: true});
        body.scrollTop = figures[page].offsetTop - body.offsetTop;
        loadImage(page, figures[page]);
      } else renderPage();
    }
    function loadImage(number, frame) {
      if (!current || frame.querySelector('img') || frame.querySelector('.ldr-retry')) return;
      const chapter = current, generation = revision, img = make('img', 'ldr-image');
      img.alt = chapter.name + ' — page ' + (number + 1); img.decoding = 'async';
      frame.append(img);
      img.addEventListener('load', () => {
        if (destroyed || generation !== revision || current !== chapter || !frame.isConnected || !frame.contains(img)) return;
        loaded.add(number); frame.style.aspectRatio = img.naturalWidth + ' / ' + img.naturalHeight;
        frame.classList.add('is-loaded');
        if (number === page) {
          status(''); queueSave(mode === 'page' && page === chapter.pageCount - 1 || finished);
          if (mode === 'page' && !width) warmNeighbours();
        }
        if (mode === 'vertical') verticalScroll();
      });
      img.addEventListener('error', () => {
        if (destroyed || generation !== revision || current !== chapter) return;
        releaseImage(img);
        img.remove(); loaded.delete(number); frame.classList.remove('is-loaded');
        const retry = button('Réessayer la page ' + (number + 1), () => { retry.remove(); loadImage(number, frame); }, 'ldr-retry');
        frame.append(retry);
        if (number === page) {
          status('La source ne fournit pas cette page pour le moment. Tu peux réessayer.', true);
          showControls();
        }
      });
      const signal = view.signal;
      api('image', {ticket: chapter.ticket, page: number}, false, signal).then(blob => {
        if (destroyed || signal.aborted || generation !== revision || current !== chapter || !img.isConnected) return;
        const url = URL.createObjectURL(blob); imageUrls.set(img, url); img.src = url;
      }).catch(() => {if (!signal.aborted && img.isConnected) img.dispatchEvent(new Event('error'));});
    }
    function renderPage() {
      if (!width) {
        body.classList.add('is-carousel');
        for (const [number, frame] of slides) {
          if (Math.abs(number - page) > 1) { releaseImage(frame.querySelector('img')); frame.remove(); slides.delete(number); loaded.delete(number); }
        }
        for (let n = Math.max(0, page - 1); n <= Math.min(current.pageCount - 1, page + 1); n++) {
          if (slides.has(n)) continue;
          const frame = make('figure', 'ldr-frame ldr-slide'); frame.dataset.page = String(n);
          frame.style.transform = 'translate3d(' + ((n - page) * body.clientWidth) + 'px,0,0)';
          slides.set(n, frame); body.append(frame);
        }
        placeSlides();
        const frame = slides.get(page);
        if (loaded.has(page)) {
          status(''); queueSave(page === current.pageCount - 1 || finished); warmNeighbours();
        } else { status('Chargement de la page…'); loadImage(page, frame); }
        updatePosition(); return;
      }
      loaded.delete(page);
      for (const img of body.querySelectorAll('img')) releaseImage(img);
      body.replaceChildren(); const frame = make('figure', 'ldr-frame'); body.append(frame);
      body.scrollTop = 0; status('Chargement de la page…'); loadImage(page, frame); updatePosition();
    }
    function placeSlides(offset = 0, dragging = false) {
      if (!slides.size) return;
      for (const [number, frame] of slides) {
        frame.style.transition = dragging ? 'none' : '';
        frame.style.transform = 'translate3d(calc(' + ((number - page) * 100) + '% + ' + offset + 'px),0,0)';
        frame.setAttribute('aria-hidden', String(number !== page));
        frame.inert = number !== page;
      }
    }
    function warmNeighbours() {
      // Keep at most the current page and its two neighbours in the DOM.
      if (!current || mode !== 'page' || width) return;
      for (const number of [page + 1, page - 1]) {
        const frame = slides.get(number);
        if (frame) loadImage(number, frame);
      }
    }
    function goPage(number) {
      if (!current || !Number.isInteger(number)) return;
      const target = Math.max(0, Math.min(number, current.pageCount - 1));
      if (target === page) { placeSlides(); return; }
      gesture = null; page = target; updatePosition();
      if (mode === 'vertical') { body.scrollTop = figures[page].offsetTop - body.offsetTop; loadImage(page, figures[page]); }
      else renderPage();
    }
    function verticalScroll() {
      if (raf !== null || !current || mode !== 'vertical') return;
      raf = requestAnimationFrame(() => {
        raf = null; if (!current || mode !== 'vertical') return;
        const line = body.getBoundingClientRect().top + Math.min(120, body.clientHeight * .2);
        const found = figures.findIndex(frame => frame.getBoundingClientRect().bottom > line);
        if (found < 0) return;
        page = found; updatePosition(); loadImage(page, figures[page]);
        for (let n = 0; n < figures.length; n++) {
          if (Math.abs(n - page) > 4 && figures[n].querySelector('img') && loaded.has(n)) {
            const img = figures[n].querySelector('img'); releaseImage(img); img.remove(); loaded.delete(n);
          }
        }
        const completed = page === current.pageCount - 1 && body.scrollHeight - body.scrollTop - body.clientHeight < 100;
        finished = finished || completed; queueSave(finished);
      });
    }
    function keys(event) {
      if (destroyed || !current || event.altKey || event.ctrlKey || event.metaKey ||
          event.target.closest('input,select,textarea,[contenteditable="true"]')) return;
      if (event.key.toLowerCase() === 'f') {
        event.preventDefault(); event.stopImmediatePropagation(); toggleFullscreen();
      } else if (['ArrowRight', 'PageDown'].includes(event.key) && mode === 'page') {
        showControls();
        event.preventDefault(); event.stopImmediatePropagation(); goPage(page + 1);
      } else if (['ArrowLeft', 'PageUp'].includes(event.key) && mode === 'page') {
        showControls();
        event.preventDefault(); event.stopImmediatePropagation(); goPage(page - 1);
      }
    }
    loadList();
  }
  window.YomiNexusDirectReader = {open, version: '2.0.0'};
})();

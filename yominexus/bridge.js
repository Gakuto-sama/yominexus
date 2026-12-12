(() => {
    const source = document.currentScript?.src;
    const mapped = new Set(/* MAPPED_ITEMS */ []);
    const komgaBooks = new Set(/* KOMGA_BOOKS */ []);
    const webtoonBooks = new Set(/* WEBTOON_BOOKS */ []);
    const webtoonBridge = /* WEBTOON_BRIDGE */ false;
    const frameOrigin = /* FRAME_ORIGIN */ null;
    const requestsEnabled = /* REQUESTS_ENABLED */ false;
    const buttonId = "yominexus-bridge";
    if (!source || window.yomiNexusBridgeLoaded) return;
    window.yomiNexusBridgeLoaded = true;
    for (const type of ["keydown", "keypress", "keyup"]) {
        window.addEventListener(type, isolateRequestEditing, true);
    }

    async function loadComicPage(itemId, page, signal, webtoon = false, options = {}, priority = "auto") {
        const token = window.ApiClient?.accessToken?.();
        if (!token) throw new Error("Session Jellyfin indisponible.");
        const response = await fetch("/yominexus/requests/search", {
            method: "POST", redirect: "error", signal, priority,
            headers: {"Content-Type": "application/json", "X-Emby-Token": token, Authorization: 'MediaBrowser Token="' + token + '"'},
            body: JSON.stringify({[webtoon ? "webtoonItem" : "komgaItem"]: itemId,
                ...(page ? {page} : {}), ...options})
        });
        if (options.pageIndex && response.status === 404) return response;
        if (!response.ok) throw new Error(webtoon ? "Chapitre Webtoon indisponible." : "Page Komga indisponible.");
        return response;
    }

    const comicPageCounts = new Map();
    const download = window.fetch.bind(window);
    window.fetch = async function (input, options) {
        const url = new URL(typeof input === "string" || input instanceof URL ? input : input.url, location.href);
        const itemId = /\/Items\/([0-9a-f-]{32,36})\/Download\/?$/i.exec(url.pathname)?.[1]
            ?.replace(/-/g, "").toLowerCase();
        if (url.origin === location.origin && itemId && document.getElementById("comicsPlayer") &&
            (options?.method ?? input?.method ?? "GET").toUpperCase() === "GET") {
            const signal = options?.signal ?? input?.signal;
            if (!signal?.aborted) {
                try {
                    const response = await loadComicPage(itemId, 0, signal, false, {pageIndex: true});
                    const count = Number(response.headers.get("X-YomiNexus-Pages"));
                    if (response.ok && Number.isInteger(count) && count > 0) {
                        if (comicPageCounts.size >= 24) comicPageCounts.delete(comicPageCounts.keys().next().value);
                        comicPageCounts.set(itemId, count);
                        return response;
                    }
                } catch (error) {
                    if (signal?.aborted) throw error;
                    // Komga is optional. Let Jellyfin load its own archive if the bridge fails.
                }
            }
        }
        return download(input, options);
    };

    // The native reader uses this tiny ZIP to retain its page count and progress.
    // Only its visible slides are replaced with images fetched from Komga.
    const marker = /^mm-komga-([a-f0-9]{32})-(\d{5})-([a-zA-Z0-9_-]{1,80}\.[a-f0-9]{64})\.png$/;
    const makeObjectUrl = URL.createObjectURL.bind(URL);
    URL.createObjectURL = function (object) {
        if (object instanceof File && marker.test(object.name)) return "data:," + object.name;
        return makeObjectUrl(object);
    };

    function mountMangaReadingSettings(root, swiper) {
        const key = "yominexus-manga-reading";
        const toolbar = root.querySelector(".bookOsdRow");
        if (!toolbar || !swiper?.params) return;
        const existing = root.querySelector(".mm-manga-options");
        if (existing?.swiper === swiper && existing.toggle.parentElement === toolbar) return;
        existing?.toggle.remove();
        existing?.remove();

        let saved = {};
        try { saved = JSON.parse(localStorage.getItem(key)) || {}; } catch {}
        const preferences = {
            transitions: saved.transitions !== false,
            touch: saved.touch !== false,
            fullscreen: saved.fullscreen === true,
            background: ["black", "module", "paper"].includes(saved.background) ? saved.background : "black",
            scale: saved.scale === "width" ? "width" : "screen"
        };
        const nativeSpeed = swiper.originalParams?.speed || swiper.params.speed || 300;
        const wrapper = document.createElement("div");
        wrapper.className = "mm-manga-options";
        wrapper.swiper = swiper;
        const style = document.createElement("style");
        style.textContent = `
            #comicsPlayer .mm-manga-options{position:absolute;inset:0;pointer-events:none;z-index:10;color:#eee;font:15px/1.5 "Segoe UI",Roboto,Arial,sans-serif}
            #comicsPlayer .mm-manga-options [hidden]{display:none!important}
            #comicsPlayer .mm-manga-options button,#comicsPlayer .mm-manga-options select{font:inherit;color:inherit;background:#292929;border:1px solid #444;border-radius:4px;padding:8px 12px;min-height:44px}
            #comicsPlayer .mm-manga-options button{cursor:pointer}
            #comicsPlayer .mm-manga-options button:hover{background:#383838}
            #comicsPlayer .mm-manga-options :focus-visible{outline:2px solid #8cd9f5;outline-offset:2px}
            #comicsPlayer .mm-manga-settings{position:absolute;top:max(62px,env(safe-area-inset-top));right:max(12px,env(safe-area-inset-right));pointer-events:auto}
            #comicsPlayer .mm-manga-settings{width:min(420px,calc(100% - 24px));max-height:calc(100% - 78px);overflow:auto;background:#181818;border:1px solid #404040;border-radius:6px;box-shadow:0 12px 40px #0009}
            #comicsPlayer .mm-manga-settings header{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:12px 16px;border-bottom:2px solid #00a4dc}
            #comicsPlayer .mm-manga-settings h2{margin:0;font-size:17px}
            #comicsPlayer .mm-manga-settings fieldset{margin:12px 16px;padding:0;border:0}
            #comicsPlayer .mm-manga-settings legend{color:#aaa;font-weight:650;margin-bottom:6px}
            #comicsPlayer .mm-manga-settings label{display:flex;align-items:center;justify-content:space-between;gap:10px;min-height:44px;padding-block:4px}
            #comicsPlayer .mm-manga-settings select{max-width:52%}
            #comicsPlayer .mm-manga-settings input{width:20px;height:20px;accent-color:#00a4dc}
            #comicsPlayer[data-mm-manga-background="black"],#comicsPlayer[data-mm-manga-background="black"] .slideshowSwiperContainer{background:#000}
            #comicsPlayer[data-mm-manga-background="module"],#comicsPlayer[data-mm-manga-background="module"] .slideshowSwiperContainer{background:#181818}
            #comicsPlayer[data-mm-manga-background="paper"],#comicsPlayer[data-mm-manga-background="paper"] .slideshowSwiperContainer{background:#e8e1d6}
            #comicsPlayer[data-mm-manga-scale="width"] .swiper-slide{overflow:auto;align-items:start}
            #comicsPlayer[data-mm-manga-scale="width"] .swiper-slide img{width:100%!important;height:auto!important;max-height:none!important;object-fit:contain}
        `;
        const toggle = document.createElement("button");
        toggle.type = "button";
        toggle.className = "paper-icon-button-light mm-manga-settings-toggle";
        toggle.title = "Réglages";
        toggle.setAttribute("aria-label", "Réglages");
        const icon = document.createElement("span");
        icon.className = "material-icons settings";
        icon.setAttribute("aria-hidden", "true");
        toggle.append(icon);
        wrapper.toggle = toggle;
        toggle.setAttribute("aria-expanded", "false");
        toggle.setAttribute("aria-controls", "mm-manga-reading-settings");
        const panel = document.createElement("section");
        panel.id = "mm-manga-reading-settings";
        panel.className = "mm-manga-settings";
        panel.hidden = true;
        panel.setAttribute("aria-labelledby", "mm-manga-reading-heading");
        const header = document.createElement("header");
        const heading = document.createElement("h2");
        heading.id = "mm-manga-reading-heading";
        heading.textContent = "Paramètres de lecture";
        const done = document.createElement("button");
        done.type = "button"; done.textContent = "Fermer";
        header.append(heading, done); panel.append(header);

        function setOpen(open) {
            panel.hidden = !open; toggle.hidden = open;
            toggle.setAttribute("aria-expanded", String(open));
            (open ? done : toggle).focus();
        }
        toggle.addEventListener("click", event => { event.stopPropagation(); setOpen(true); });
        done.addEventListener("click", () => setOpen(false));
        panel.addEventListener("keydown", event => {
            event.stopPropagation();
            if (event.key === "Escape") { event.preventDefault(); setOpen(false); }
        });

        function enterFullscreen() {
            if (preferences.fullscreen && !document.fullscreenElement && document.fullscreenEnabled)
                root.requestFullscreen?.().catch(() => {});
        }
        function apply(name) {
            switch (name) {
                case "transitions": swiper.params.speed = preferences.transitions && !window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ? nativeSpeed : 0; break;
                case "touch": swiper.allowTouchMove = swiper.params.allowTouchMove = preferences.touch; break;
                case "fullscreen":
                    if (preferences.fullscreen) enterFullscreen();
                    else if (document.fullscreenElement === root) document.exitFullscreen?.().catch(() => {});
                    break;
                case "background": root.dataset.mmMangaBackground = preferences.background; break;
                case "scale": root.dataset.mmMangaScale = preferences.scale; break;
            }
        }
        function group(title) {
            const fieldset = document.createElement("fieldset");
            const legend = document.createElement("legend");
            legend.textContent = title;
            fieldset.append(legend); panel.append(fieldset);
            return fieldset;
        }
        function setting(parent, name, label, choices) {
            const row = document.createElement("label");
            row.textContent = label;
            const control = document.createElement(choices ? "select" : "input");
            if (choices) {
                for (const [value, text] of choices) {
                    const option = document.createElement("option");
                    option.value = value; option.textContent = text; control.append(option);
                }
                control.value = preferences[name];
            } else {
                control.type = "checkbox"; control.checked = preferences[name];
            }
            control.addEventListener("change", () => {
                preferences[name] = choices ? control.value : control.checked;
                try { localStorage.setItem(key, JSON.stringify(preferences)); } catch {}
                apply(name);
            });
            row.append(control); parent.append(row);
        }
        const general = group("Général");
        setting(general, "transitions", "Transitions de page");
        setting(general, "touch", "Gestes tactiles");
        setting(general, "fullscreen", "Plein écran à l’ouverture");
        setting(group("Affichage"), "background", "Fond de lecture", [["black", "Noir"], ["module", "Gris du module"], ["paper", "Papier"]]);
        const pages = group("Pages");
        setting(pages, "scale", "Mise à l’échelle", [["screen", "Ajuster à l’écran"], ["width", "Ajuster à la largeur"]]);
        wrapper.append(style, panel); root.append(wrapper); toolbar.append(toggle);
        for (const name of ["background", "scale"]) apply(name);
        for (const name of ["transitions", "touch"]) if (typeof saved[name] === "boolean") apply(name);
        if (preferences.fullscreen) {
            if (navigator.userActivation?.isActive) enterFullscreen();
            else root.addEventListener("pointerup", enterFullscreen, {once: true});
        }
    }

    function mountKomgaPages() {
        const selector = '#comicsPlayer img[src^="data:,mm-komga-"]';
        const attached = new WeakMap();
        let session;
        const pendingImages = new WeakSet();
        let updateQueued = false;

        function discard(entry) {
            if (!entry.url) return;
            for (const [image, placeholder] of entry.elements) {
                if (image.src === entry.url) image.src = placeholder;
            }
            URL.revokeObjectURL(entry.url);
        }

        function stopSession(state) {
            state.controller.abort();
            for (const entry of state.pages.values()) discard(entry);
            state.pages.clear();
        }

        function loadPage(state, page, priority) {
            const existing = state.pages.get(page);
            if (existing) {
                state.pages.delete(page);
                state.pages.set(page, existing);
                return existing.promise;
            }
            const controller = new AbortController();
            const entry = {ready: false, elements: new Map(), controller};
            const signal = AbortSignal.any([state.controller.signal, controller.signal, AbortSignal.timeout(20000)]);
            entry.promise = loadComicPage(state.item, page, signal, false, {pageTicket: state.ticket}, priority)
                .then(response => {
                    if (!response.headers.get("Content-Type")?.startsWith("image/")) throw new Error();
                    return response.blob();
                })
                .then(blob => {
                    signal.throwIfAborted();
                    entry.url = makeObjectUrl(blob);
                    if (priority !== "high" && Math.abs(page - state.current) <= 2) {
                        const image = new Image();
                        image.src = entry.url;
                        image.decode().catch(() => {});
                    }
                    entry.ready = true;
                    for (const [number, cached] of state.pages) {
                        if (state.pages.size <= 18) break;
                        if (cached !== entry && cached.ready && Math.abs(number - state.current) > 4) {
                            state.pages.delete(number);
                            discard(cached);
                        }
                    }
                    return entry;
                })
                .catch(error => {
                    if (state.pages.get(page) === entry) state.pages.delete(page);
                    discard(entry);
                    throw error;
                });
            state.pages.set(page, entry);
            return entry.promise;
        }

        function prefetch(state) {
            if (state !== session || !state.total) return;
            for (const page of state.upcoming) {
                if (state.background >= 3) break;
                if (state.pages.has(page) || state.failed.has(page)) continue;
                state.background++;
                const load = loadPage(state, page, "auto");
                const entry = state.pages.get(page);
                load.catch(() => {
                    if (!entry.controller.signal.aborted && !state.controller.signal.aborted) state.failed.add(page);
                }).finally(() => {
                    state.background--;
                    prefetch(state);
                    if (session === state) schedule();
                });
            }
        }

        async function showPage(state, image, page) {
            const placeholder = image.getAttribute("src");
            if (!placeholder?.startsWith("data:,mm-komga-") || pendingImages.has(image)) return;
            pendingImages.add(image);
            let canceled = false;
            try {
                const entry = await loadPage(state, page, "high");
                if (!image.isConnected || image.getAttribute("src") !== placeholder || state.pages.get(page) !== entry) return;
                entry.elements.set(image, placeholder);
                image.src = entry.url;
            } catch (error) {
                canceled = error.name === "AbortError";
                if (!canceled && image.getAttribute("src") === placeholder) image.alt = "Page Komga indisponible";
            } finally {
                pendingImages.delete(image);
                if (canceled && session === state && !state.controller.signal.aborted && image.isConnected) {
                    schedule();
                }
            }
        }

        function updateSlides() {
            const root = document.getElementById("comicsPlayer");
            if (session && (root !== session.root || !root?.isConnected)) {
                const previous = session;
                session = undefined;
                stopSession(previous);
            }
            if (!root) return;
            const swiper = root.querySelector(".slideshowSwiperContainer")?.swiper;
            mountMangaReadingSettings(root, swiper);
            const slides = Array.from(root.querySelectorAll(".swiper-slide img"));
            for (const image of slides) {
                const src = image.getAttribute("src");
                const match = src?.startsWith("data:,") && marker.exec(src.slice(6));
                if (match) attached.set(image, {item: match[1], page: Number(match[2]), ticket: match[3]});
            }
            const active = root.querySelector(".swiper-slide-active img");
            const pageInfo = attached.get(active) ?? slides.map(image => attached.get(image)).find(Boolean);
            if (!pageInfo) return;
            const {item, ticket, page} = pageInfo;
            if (session?.ticket !== ticket || session?.item !== item) {
                if (session) stopSession(session);
                session = {root, item, ticket, current: page, direction: 1, background: 0, lastTurn: 0, ahead: 5, upcoming: [],
                    total: comicPageCounts.get(item), controller: new AbortController(), pages: new Map(), failed: new Set()};
            }
            const state = session;
            if (state.current !== page) {
                const now = performance.now();
                state.direction = Math.sign(page - state.current);
                state.ahead = now - state.lastTurn < 400 || Math.abs(page - state.current) > 1 ? 7 : 4;
                state.lastTurn = now;
                state.current = page;
            }
            const spread = Number(swiper?.params?.slidesPerView) === 2 ? 2 : 1;
            const visible = new Set(Array.from({length: spread}, (_, offset) => page + offset));
            const next = state.direction > 0 ? page + spread : page - 1;
            state.upcoming = Array.from({length: state.ahead}, (_, offset) => next + offset * state.direction)
                .filter(number => number >= 1 && number <= state.total);
            const wanted = new Set([...visible, ...state.upcoming, page - state.direction]);
            for (const [number, entry] of state.pages) {
                if (!entry.ready && !wanted.has(number)) {
                    state.pages.delete(number);
                    entry.controller.abort();
                }
            }
            for (const image of slides) {
                const info = attached.get(image);
                if (info?.ticket === ticket && image.matches(selector) &&
                    (visible.has(info.page) || state.pages.get(info.page)?.ready)) {
                    showPage(state, image, info.page);
                }
            }
            prefetch(state);
        }

        function schedule() {
            if (updateQueued) return;
            updateQueued = true;
            queueMicrotask(() => {
                updateQueued = false;
                updateSlides();
            });
        }
        new MutationObserver(records => {
            if (session && !session.root.isConnected) return schedule();
            for (const record of records) {
                if (record.target instanceof Element && record.target.closest("#comicsPlayer") &&
                    (record.type === "childList" || record.target.matches(".swiper-slide, img"))) return schedule();
                for (const node of record.addedNodes) {
                    if (node instanceof Element &&
                        (node.matches("#comicsPlayer") || node.querySelector("#comicsPlayer"))) return schedule();
                }
            }
        }).observe(document.body, {childList: true, subtree: true, attributes: true, attributeFilter: ["src", "class"]});
        schedule();
    }

    function openReader(shadow, url) {
        const dialog = document.createElement("dialog");
        dialog.setAttribute("aria-label", "Lecteur YomiNexus");
        Object.assign(dialog.style, {
            width: "min(96vw, 1100px)", maxWidth: "none", padding: "12px",
            border: "1px solid #566461", background: "#12171a", color: "white"
        });
        const close = document.createElement("button");
        close.textContent = "Fermer";
        close.addEventListener("click", () => dialog.close());
        const fallback = document.createElement("a");
        fallback.textContent = "Ouvrir dans un onglet";
        fallback.href = url;
        fallback.target = "_blank";
        fallback.rel = "noopener noreferrer";
        Object.assign(fallback.style, {color: "#a2e9c9", marginInlineStart: "16px"});
        const frame = document.createElement("iframe");
        frame.title = "Lecture du manga";
        frame.src = url;
        frame.referrerPolicy = "no-referrer";
        frame.setAttribute("sandbox", "allow-same-origin");
        Object.assign(frame.style, {width: "100%", height: "78vh", border: "0", marginTop: "10px"});
        dialog.append(close, fallback, frame);
        dialog.addEventListener("close", () => dialog.remove(), {once: true});
        shadow.append(dialog);
        dialog.showModal();
    }

    async function openWebtoon(response, controller, itemId) {
        if (document.getElementById("yominexus-webtoon")) {
            controller.abort();
            return;
        }
        const dialog = document.createElement("dialog");
        dialog.id = "yominexus-webtoon";
        dialog.setAttribute("aria-label", "Lecteur Webtoon");
        const css = document.createElement("style");
        css.textContent = `
            #yominexus-webtoon{position:fixed;inset:0;margin:0;padding:0;border:0;box-sizing:border-box;
                width:100vw;height:100dvh;max-width:none;max-height:none;overflow:hidden;
                color:#eeeeee;background:#181818;font:15px/1.5 "Segoe UI",Roboto,Arial,sans-serif}
            #yominexus-webtoon *{box-sizing:border-box}
            #yominexus-webtoon [hidden]{display:none!important}
            #yominexus-webtoon .mm-shell{height:100%;display:flex;flex-direction:column;background:#181818}
            #yominexus-webtoon .mm-header{flex:none;background:#202020;border-bottom:1px solid #404040;padding:12px 20px}
            #yominexus-webtoon .mm-top{display:flex;align-items:center;gap:16px;max-width:1500px;margin:auto}
            #yominexus-webtoon .mm-title{flex:1;min-width:0}
            #yominexus-webtoon .mm-kicker{font-size:10px;letter-spacing:.17em;font-weight:750;color:#aaaaaa}
            #yominexus-webtoon .mm-name{font-size:16px;font-weight:650;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
            #yominexus-webtoon button{font:inherit;font-size:13px;font-weight:650;color:#eeeeee;background:#292929;
                border:1px solid #444444;border-radius:4px;min-height:42px;padding:8px 14px;cursor:pointer;white-space:nowrap}
            #yominexus-webtoon button:hover:not(:disabled){background:#383838}
            #yominexus-webtoon button:disabled{opacity:.5;cursor:default}
            #yominexus-webtoon button.mm-primary{background:#00a4dc;color:#ffffff;border-color:#00a4dc}
            #yominexus-webtoon button.mm-primary:hover:not(:disabled){background:#0088b8}
            #yominexus-webtoon :focus-visible{outline:3px solid #8cd9f5;outline-offset:3px}
            #yominexus-webtoon .mm-viewport{flex:1;min-height:0;overflow:auto;overscroll-behavior:contain;scrollbar-gutter:stable}
            #yominexus-webtoon .mm-pages{width:100%;max-width:900px;margin-inline:auto;background:transparent;min-height:1px}
            #yominexus-webtoon .mm-pages img{display:block!important;width:100%!important;height:auto!important;max-height:none!important;margin:0!important}
            #yominexus-webtoon .mm-footer{flex:none;background:#202020;border-top:1px solid #404040;padding:10px 20px max(10px,env(safe-area-inset-bottom))}
            #yominexus-webtoon .mm-controls{display:flex;align-items:center;gap:12px;max-width:1100px;margin:auto}
            #yominexus-webtoon .mm-reading{flex:1;min-width:0;text-align:center}
            #yominexus-webtoon .mm-progress{display:block;color:#eeeeee;font-size:12px;font-variant-numeric:tabular-nums}
            #yominexus-webtoon input[type=range]{width:100%;accent-color:#00a4dc;min-height:24px;cursor:pointer}
            #yominexus-webtoon .mm-notice{color:#bbbbbb;font-size:12px;text-align:center;margin:6px 0 0;min-height:18px}
            #yominexus-webtoon .mm-settings{padding:12px 20px;background:#202020;border-bottom:1px solid #404040;display:flex;align-items:center;justify-content:center;gap:20px;flex-wrap:wrap}
            #yominexus-webtoon .mm-settings label{display:flex;align-items:center;gap:12px;font-size:13px}
            #yominexus-webtoon .mm-settings input{max-width:200px}
            #yominexus-webtoon .mm-end{max-width:700px;margin:48px auto;padding:28px 20px;text-align:center;border:1px solid #404040;border-radius:6px;background:#202020}
            #yominexus-webtoon .mm-end h2{margin:0 0 8px;font-size:22px;color:#eeeeee}
            #yominexus-webtoon .mm-end p{color:#bbbbbb;margin:8px 0 20px}
            #yominexus-webtoon .mm-chapter{font-size:12px;color:#bbbbbb;white-space:nowrap}
            @media(max-width:650px){
                #yominexus-webtoon .mm-header{padding:8px 10px}
                #yominexus-webtoon .mm-top{gap:8px;flex-wrap:wrap}
                #yominexus-webtoon .mm-title{flex-basis:calc(100% - 100px);order:-1}
                #yominexus-webtoon .mm-name{font-size:14px}
                #yominexus-webtoon button{min-height:44px;padding:8px 11px;font-size:12px}
                #yominexus-webtoon .mm-footer{padding:8px 10px max(8px,env(safe-area-inset-bottom))}
                #yominexus-webtoon .mm-controls{gap:8px}
                #yominexus-webtoon .mm-chapter{display:none}
                #yominexus-webtoon .mm-end{margin:24px 12px}
            }
        `;
        const shell = document.createElement("div");
        shell.className = "mm-shell";
        const header = document.createElement("header");
        header.className = "mm-header";
        const top = document.createElement("div");
        top.className = "mm-top";
        const heading = document.createElement("div");
        heading.className = "mm-title";
        const kicker = document.createElement("div");
        kicker.className = "mm-kicker";
        kicker.textContent = "YOMINEXUS / WEBTOON";
        const title = document.createElement("div");
        title.className = "mm-name";
        title.textContent = "Chargement du chapitre…";
        heading.append(kicker, title);
        top.append(heading);
        header.append(top);
        function command(parent, label, primary = false) {
            const button = document.createElement("button");
            button.type = "button";
            button.textContent = label;
            if (primary) button.className = "mm-primary";
            parent.append(button);
            return button;
        }
        const chapterPosition = document.createElement("span");
        chapterPosition.className = "mm-chapter";
        top.append(chapterPosition);
        const settingsButton = command(top, "Réglages");
        settingsButton.setAttribute("aria-expanded", "false");
        settingsButton.setAttribute("aria-controls", "mm-webtoon-settings");
        const fullscreen = command(top, "Plein écran");
        const close = command(top, "Fermer");
        close.onclick = () => dialog.close();

        const settings = document.createElement("section");
        settings.id = "mm-webtoon-settings";
        settings.className = "mm-settings";
        settings.setAttribute("aria-label", "Réglages de lecture");
        settings.hidden = true;
        const widthLabel = document.createElement("label");
        widthLabel.textContent = "Largeur de lecture";
        const width = document.createElement("input");
        width.type = "range"; width.min = "560"; width.max = "1400"; width.step = "20"; width.value = "900";
        width.setAttribute("aria-label", "Largeur de lecture");
        const widthValue = document.createElement("span");
        widthLabel.append(width, widthValue);
        settings.append(widthLabel);
        const wide = command(settings, "Pleine largeur");
        const viewport = document.createElement("div");
        viewport.className = "mm-viewport";
        viewport.tabIndex = 0;
        viewport.setAttribute("aria-label", "Pages du chapitre");
        const pages = document.createElement("main");
        pages.className = "mm-pages";
        const end = document.createElement("section");
        end.className = "mm-end";
        const endTitle = document.createElement("h2");
        endTitle.textContent = "La suite vous attend";
        const endText = document.createElement("p");
        endText.textContent = "Le chapitre se charge…";
        end.append(endTitle, endText);
        const endNext = command(end, "Chapitre suivant →", true);
        viewport.append(pages, end);
        const footer = document.createElement("footer");
        footer.className = "mm-footer";
        const controls = document.createElement("nav");
        controls.className = "mm-controls";
        controls.setAttribute("aria-label", "Navigation entre les chapitres");
        const previous = command(controls, "← Précédent");
        previous.setAttribute("aria-label", "Chapitre précédent");
        const reading = document.createElement("div");
        reading.className = "mm-reading";
        const progress = document.createElement("span");
        progress.className = "mm-progress";
        const seek = document.createElement("input");
        seek.type = "range"; seek.min = "1"; seek.max = "1"; seek.value = "1"; seek.disabled = true;
        seek.setAttribute("aria-label", "Aller à une page");
        reading.append(progress, seek);
        controls.append(reading);
        const next = command(controls, "Suivant →", true);
        next.setAttribute("aria-label", "Chapitre suivant");
        const notice = document.createElement("div");
        notice.className = "mm-notice";
        notice.setAttribute("role", "status");
        const retry = command(footer, "Réessayer la navigation");
        retry.hidden = true;
        footer.prepend(controls, notice);
        shell.append(header, settings, viewport, footer);
        dialog.append(css, shell);
        document.body.append(dialog);

        let wideMode = false;
        try {
            const saved = JSON.parse(localStorage.getItem("yominexus:webtoon:preferences") || localStorage.getItem("manga-manager:webtoon:preferences") || "{}");
            if (Number(saved.width) >= 560 && Number(saved.width) <= 1400) width.value = String(saved.width);
            wideMode = saved.wide === true;
        } catch { /* Reading remains available when storage is disabled. */ }
        const applyWidth = () => {
            pages.style.maxWidth = wideMode ? "none" : width.value + "px";
            widthValue.textContent = width.value + " px";
            wide.setAttribute("aria-pressed", String(wideMode));
            width.disabled = wideMode;
            try { localStorage.setItem("yominexus:webtoon:preferences", JSON.stringify({width: Number(width.value), wide: wideMode})); } catch {}
        };
        width.oninput = applyWidth;
        wide.onclick = () => { wideMode = !wideMode; applyWidth(); };
        applyWidth();
        settingsButton.onclick = () => {
            settings.hidden = !settings.hidden;
            settingsButton.setAttribute("aria-expanded", String(!settings.hidden));
        };
        fullscreen.hidden = !document.fullscreenEnabled || !shell.requestFullscreen;
        const syncFullscreen = () => {
            const active = document.fullscreenElement === shell;
            fullscreen.textContent = active ? "Quitter le plein écran" : "Plein écran";
            fullscreen.setAttribute("aria-pressed", String(active));
        };
        fullscreen.onclick = async () => {
            try {
                if (document.fullscreenElement === shell) await document.exitFullscreen();
                else await shell.requestFullscreen();
            } catch { notice.textContent = "Plein écran indisponible sur ce navigateur."; }
        };
        document.addEventListener("fullscreenchange", syncFullscreen);

        const images = [];
        const pageElements = [];
        let complete = false;
        let scrollFrame = null;
        let chapterController = controller;
        let navigationController;
        let incoming;
        let activeId = itemId;
        let navigation = null;
        let navigationError = false;
        let busy = false;
        let streamError = false;
        function syncNavigation() {
            previous.disabled = busy || !navigation?.previousId;
            next.disabled = endNext.disabled = busy || !navigation?.nextId;
            retry.hidden = !navigationError || busy;
            chapterPosition.textContent = navigation?.position ? "Chapitre " + navigation.position + " / " + navigation.total : "";
            if (busy) notice.textContent = "Ouverture du chapitre…";
            else if (navigationError) notice.textContent = "Navigation indisponible. Vous pouvez réessayer sans fermer le lecteur.";
            else if (!navigation) notice.textContent = "Recherche des chapitres voisins…";
            else if (!navigation.nextId) notice.textContent = "Dernier chapitre disponible.";
            else notice.textContent = complete ? "Défilement vertical · [ précédent / ] suivant" : "Chargement des pages…";
            endTitle.textContent = streamError ? "Chargement interrompu" : complete ? "Fin du chapitre" : "Lecture en cours";
            endText.textContent = streamError ? "Fermez puis rouvrez le chapitre pour recharger ses pages." :
                navigationError ? "La recherche du chapitre suivant a échoué. Réessayez avec le bouton ci-dessous." :
                !navigation ? "Recherche du chapitre suivant…" : navigation.nextId ? "Continuez votre lecture sans quitter Jellyfin." : "Vous avez atteint le dernier chapitre disponible.";
            endNext.textContent = navigationError ? "Réessayer la navigation" : !navigation ? "Recherche de la suite…" :
                navigation.nextId ? "Chapitre suivant →" : "Fin de la série";
            if (navigationError) endNext.disabled = busy;
        }
        function updateProgress() {
            scrollFrame = null;
            if (!pageElements.length) { progress.textContent = "Chargement…"; return; }
            const readingLine = viewport.getBoundingClientRect().top + viewport.clientHeight / 2;
            let low = 0, high = pageElements.length - 1;
            while (low < high) {
                const middle = Math.floor((low + high) / 2);
                if (pageElements[middle].getBoundingClientRect().bottom > readingLine) high = middle;
                else low = middle + 1;
            }
            progress.textContent = "Page " + (low + 1) + (complete ? " / " + pageElements.length : " · chargement");
            seek.max = String(pageElements.length);
            seek.value = String(low + 1);
            seek.disabled = false;
            seek.setAttribute("aria-valuetext", progress.textContent);
        }
        function scheduleProgress() {
            if (scrollFrame === null) scrollFrame = requestAnimationFrame(updateProgress);
        }
        seek.oninput = () => {
            const image = pageElements[Number(seek.value) - 1];
            if (image) viewport.scrollTo({top: viewport.scrollTop + image.getBoundingClientRect().top - viewport.getBoundingClientRect().top, behavior: "instant"});
        };
        viewport.addEventListener("scroll", scheduleProgress, {passive: true});
        const layout = new ResizeObserver(scheduleProgress);
        layout.observe(pages); layout.observe(viewport);
        async function discoverNavigation(chapterId) {
            navigationController?.abort();
            const lookup = new AbortController();
            navigationController = lookup;
            navigationError = false;
            syncNavigation();
            try {
                let result;
                for (let attempt = 0; attempt < 2; attempt++) {
                    try {
                        const metadata = await loadComicPage(chapterId, 0, lookup.signal, true, {chapterNavigation: true});
                        result = await metadata.json();
                        break;
                    } catch (error) {
                        if (lookup.signal.aborted || attempt === 1) throw error;
                    }
                }
                if (!dialog.open || activeId !== chapterId || lookup.signal.aborted) return;
                for (const field of ["previousId", "nextId"]) {
                    if (result[field] !== null && !/^[a-f0-9]{32}$/i.test(result[field] ?? "")) throw new Error("Navigation invalide");
                }
                navigation = result;
            } catch {
                if (lookup.signal.aborted || !dialog.open || activeId !== chapterId) return;
                navigationError = true;
            }
            syncNavigation();
        }
        retry.onclick = () => discoverNavigation(activeId);
        async function navigate(target) {
            if (!target || busy) return;
            busy = true; syncNavigation();
            const pending = new AbortController();
            incoming = pending;
            try {
                const following = await loadComicPage(target, 0, pending.signal, true);
                if (!dialog.open || pending.signal.aborted) return;
                chapterController.abort();
                chapterController = pending;
                incoming = undefined;
                activeId = target;
                navigation = null;
                navigationError = false;
                complete = false; streamError = false;
                pages.replaceChildren();
                for (const url of images) URL.revokeObjectURL(url);
                images.length = 0; pageElements.length = 0;
                seek.disabled = true; progress.textContent = "Chargement…";
                viewport.scrollTop = 0;
                busy = false;
                syncNavigation();
                void renderChapter(following, target, pending);
            } catch {
                if (dialog.open && !pending.signal.aborted) {
                    busy = false; syncNavigation();
                    notice.textContent = "Impossible d’ouvrir ce chapitre. Réessayez ; le chapitre actuel reste lisible.";
                }
            } finally {
                if (incoming === pending) incoming = undefined;
                busy = false;
            }
        }
        previous.onclick = () => navigate(navigation?.previousId);
        next.onclick = () => navigate(navigation?.nextId);
        endNext.onclick = () => navigationError ? discoverNavigation(activeId) : navigate(navigation?.nextId);
        const shortcuts = event => {
            if (event.ctrlKey || event.metaKey || event.altKey || event.target.matches("input,select,textarea,[contenteditable]")) return;
            if (event.key === "]" || event.key === "[") {
                event.preventDefault();
                void navigate(event.key === "]" ? navigation?.nextId : navigation?.previousId);
            }
        };
        dialog.addEventListener("keydown", shortcuts);
        const dismiss = () => dialog.close();
        addEventListener("hashchange", dismiss);
        dialog.addEventListener("close", () => {
            removeEventListener("hashchange", dismiss);
            layout.disconnect();
            document.removeEventListener("fullscreenchange", syncFullscreen);
            if (document.fullscreenElement === shell) document.exitFullscreen().catch(() => {});
            if (scrollFrame !== null) cancelAnimationFrame(scrollFrame);
            chapterController.abort(); navigationController?.abort(); incoming?.abort();
            for (const url of images) URL.revokeObjectURL(url);
            dialog.remove(); mountMenu();
        }, {once: true});
        dialog.showModal();
        mountMenu();
        syncNavigation();
        scheduleProgress();

        async function renderChapter(chapterResponse, chapterId, activeController) {
            title.textContent = "Chargement du chapitre…";
            void discoverNavigation(chapterId);
            try {
                const reader = chapterResponse.body.pipeThrough(new TextDecoderStream()).getReader();
                let buffer = "", pageNumber = 0;
                const consume = line => {
                    if (!line.trim()) return;
                    const page = JSON.parse(line);
                    if (page.title !== undefined) { title.textContent = page.title; title.title = page.title; return; }
                    if (page.done) { complete = true; syncNavigation(); scheduleProgress(); return; }
                    const image = document.createElement("img");
                    const bytes = typeof Uint8Array.fromBase64 === "function" ? Uint8Array.fromBase64(page.data) :
                        Uint8Array.from(atob(page.data), character => character.charCodeAt(0));
                    const url = URL.createObjectURL(new Blob([bytes], {type: page.type}));
                    images.push(url);
                    image.alt = "Page " + (++pageNumber);
                    image.decoding = "async";
                    if (pageNumber === 1) image.fetchPriority = "high";
                    image.onload = scheduleProgress;
                    image.src = url;
                    pageElements.push(image); pages.append(image); scheduleProgress();
                };
                try {
                    for (;;) {
                        const {value, done} = await reader.read();
                        if (!dialog.open || activeController.signal.aborted || chapterId !== activeId) return;
                        if (done) { if (buffer.trim()) consume(buffer); break; }
                        buffer += value;
                        const lines = buffer.split("\n");
                        buffer = lines.pop();
                        for (const line of lines) consume(line);
                    }
                } finally { await reader.cancel().catch(() => {}); }
                if (!complete) throw new Error("Flux Webtoon incomplet");
            } catch {
                if (dialog.open && activeId === chapterId && !activeController.signal.aborted) {
                    streamError = true;
                    syncNavigation();
                    notice.textContent = "Chargement des pages interrompu. Les pages reçues restent lisibles.";
                }
            }
        }
        await renderChapter(response, itemId, controller);
    }


    function jellyfinPlayIcon() {
        const icon = document.createElementNS("http://www.w3.org/2000/svg", "svg");
        icon.setAttribute("viewBox", "0 0 24 24");
        icon.setAttribute("aria-hidden", "true");
        icon.setAttribute("focusable", "false");
        const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
        path.setAttribute("d", "M8 5v14l11-7z");
        icon.append(path);
        return icon;
    }

    function isolateRequestEditing(event) {
        const path = event.composedPath();
        if (path[0]?.matches?.('input:not([type]), input[type="text"], input[type="search"], textarea') &&
            path.some(node => node.id === "yominexus-requests")) {
            // Block capture-phase shortcuts before Jellyfin's document handlers.
            // Browser editing and implicit form submission remain default actions.
            event.stopImmediatePropagation();
        }
    }

    function protectModuleKeyboard(host) {
        // Jellyfin sees the shadow host rather than the focused input. Keep its
        // global navigation/player shortcuts out of this dialog; retain native
        // editing, form submission, composition, Tab and Escape default actions.
        for (const type of ["keydown", "keypress", "keyup"]) {
            host.addEventListener(type, event => event.stopPropagation());
        }
    }

    function restoreRequestSearchFocus(content, query, selection) {
        const input = content.querySelector('input[type="search"]');
        if (!input || input.value.trim() !== query.trim()) return;
        input.focus();
        const [start, end] = selection || [input.value.length, input.value.length];
        input.setSelectionRange(Math.min(start, input.value.length), Math.min(end, input.value.length));
    }

    function openRequests(initial = {}) {
        if (document.getElementById("yominexus-requests")) return;
        const opener = document.activeElement;
        const host = document.createElement("div");
        host.id = "yominexus-requests";
        protectModuleKeyboard(host);
        const shadow = host.attachShadow({mode: "open"});
        const styles = document.createElement("style");
        styles.textContent = `
            *{box-sizing:border-box} [hidden]{display:none!important}
            dialog{width:min(1100px,96vw);max-height:92dvh;padding:0;border:1px solid #404040;border-radius:6px;
                background:#181818;color:#eeeeee;font:15px/1.5 "Segoe UI",Roboto,Arial,sans-serif;overflow:auto}
            dialog::backdrop{background:#050a0ed9} header{padding:22px 24px 14px;display:flex;align-items:center;gap:16px}
            h2{font-size:24px;margin:0} h3{margin:0 0 8px;font-size:19px} p{margin:8px 0;color:#aaaaaa}
            .kicker{color:#aaaaaa;font-size:10px;font-weight:750;letter-spacing:.15em}
            header>div{flex:1} nav{display:flex;gap:8px;padding:0 24px 16px;border-bottom:1px solid #333333;flex-wrap:wrap}
            button,input,select,textarea{font:inherit;color:inherit;background:#292929;border:1px solid #444444;border-radius:4px;padding:10px 12px;min-height:44px}
            button{cursor:pointer;font-size:13px;font-weight:650} button:hover:not(:disabled){background:#383838}
            button:disabled{opacity:.5;cursor:default} button.primary,button[aria-current=page]{background:#00a4dc;color:#ffffff;border-color:#00a4dc}
            :focus-visible{outline:3px solid #8cd9f5;outline-offset:3px}
            main{padding:22px 24px;min-height:240px} .status{padding:10px 24px;min-height:42px;background:#202020;font-size:13px;color:#bbbbbb}
            form,.actions,.filters{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:12px 0}
            label{display:flex;gap:8px;align-items:center;color:#c7d4d0;font-size:13px}
            input[type=search],input[type=text],textarea{flex:1;min-width:140px} input[type=checkbox]{accent-color:#00a4dc;min-height:20px;width:20px}
            .cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(170px,1fr));gap:16px}
            article{border:1px solid #383838;border-radius:4px;padding:16px;background:#202020;overflow-wrap:anywhere}
            article.card{padding:0;overflow:hidden;display:flex;flex-direction:column} .card .copy{padding:14px;flex:1}
            .poster{position:relative}.poster .direct-play{position:absolute;bottom:0;left:0;right:0;z-index:1;margin:8px;width:calc(100% - 16px);background:#00a4dc;color:#ffffff}.cover{aspect-ratio:3/4;background:#243338;display:grid;place-items:center;overflow:hidden;color:#a6bbb4;font-size:13px}
            .cover img{width:100%;height:100%;object-fit:cover}.card button{margin:0 14px 14px}
            strong{display:block} small{color:#aabeb6}.badge{display:inline-block;border-radius:20px;background:#303030;color:#dddddd;padding:4px 9px;font-size:12px;margin:5px 4px 5px 0}
            .download-row{grid-template-columns:76px minmax(0,1fr);column-gap:18px!important}.download-row>*{grid-column:2}.download-row .download-cover{grid-column:1;grid-row:1 / span 7}.download-cover{width:76px;height:108px;background:#26383d;border-radius:8px;overflow:hidden}.download-cover img{width:100%;height:100%;object-fit:cover}progress{width:100%;accent-color:#00a4dc}.list{display:grid;gap:12px}.list article{display:grid;gap:5px}.muted{color:#9bada8;font-size:12px}
            .chapters{max-height:340px;overflow:auto;border:1px solid #383838;border-radius:4px;padding:12px;display:grid;gap:8px}
            .chapters label{justify-content:flex-start;padding:7px;background:#252525;border-radius:7px}
            .chapters span{flex:1}.selection{color:#00a4dc;font-size:13px}.empty{padding:34px;text-align:center;border:1px dashed #444444;border-radius:12px}
            .settings{display:grid;gap:18px}.settings fieldset{border:1px solid #444444;border-radius:4px;padding:14px}
            .settings .choices{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:10px;max-height:220px;overflow:auto;margin-top:10px}
            .warning{border-left:3px solid #dbb67d;padding:10px 14px;background:#2b2821;color:#eadbc0}
            details{border-top:1px solid #383838;padding-top:10px} summary{cursor:pointer}
            @media(max-width:600px){dialog{width:100vw;max-width:100vw;max-height:100dvh;height:100dvh;border-radius:0}
                header{padding:16px} h2{font-size:21px} nav{padding:0 16px 12px;gap:6px} main{padding:16px}
                .cards{grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}.card .copy{padding:10px}
                button{white-space:normal}.filters>*{width:100%} input{min-width:0}.status{padding:10px 16px}
            }

            .kicker{font-weight:500;letter-spacing:.06em}h2{font-weight:400}h3{font-weight:500}
            nav{gap:0;padding-bottom:0}nav button{border:0;border-bottom:3px solid transparent;border-radius:0;background:transparent;padding:13px 16px;color:#bbb}
            nav button[aria-current=page]{background:transparent;color:#fff;border-bottom-color:#00a4dc}
            article.card{border:0;background:transparent}.card .copy{padding:12px 0}.card button{margin-inline:0}
            .cover{border-radius:4px}button.primary{background:#008dbd}button.primary:hover:not(:disabled){background:#00b5ed;border-color:#00b5ed;color:#fff}
            .status{background:transparent;border-top:1px solid #333;color:#aaa}.badge{font-weight:400}
            /* Poster grid and request details share the same visual hierarchy. */
            .cards{grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:28px 20px;align-items:stretch}
            article.card{min-width:0;overflow:visible}.card .cover{aspect-ratio:2/3;background:#262626;border:1px solid #ffffff12;box-shadow:0 3px 12px #0005}
            .card .poster{transition:transform .16s ease}.card .cover{transition:box-shadow .16s ease,border-color .16s ease}.card .poster:hover,.card:focus-within .poster{transform:translateY(-3px)}.card .poster:hover .cover,.card:focus-within .cover{border-color:#00a4dc80;box-shadow:0 7px 16px #0006}
            .card .copy{padding:12px 0 10px;display:flex;flex-direction:column;gap:5px}
            .card-title{font-size:15px;font-weight:600;line-height:1.4;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;min-height:2.8em;color:#f2f2f2}
            .card-source{display:block;font-size:12px;line-height:1.4;color:#aaa}
            .card .badge{align-self:flex-start;margin:2px 0;padding:3px 7px;font-size:11px;border:1px solid #ffffff16;border-radius:3px;max-width:100%}
            .card>button{width:100%;margin:0 0 8px;font-size:13px;min-height:40px;padding:9px 8px}
            .card>button:not(.primary){background:#183e58;border-color:#326988;color:#d5efff}
            .card>button:not(.primary):hover:not(:disabled){background:#245a7b;border-color:#53a6d2;color:#fff}
            .download-row{grid-template-columns:90px minmax(0,1fr);column-gap:20px!important;padding:20px;border-radius:4px;background:#1b1b1b}
            .download-row .download-cover{width:90px;height:135px;border-radius:4px;box-shadow:0 2px 8px #0005}
            .download-row>strong{font-size:18px;line-height:1.4;overflow-wrap:anywhere}
            .download-row>p{margin:4px 0;font-size:13px}.download-row>small{font-size:12px}
            .download-row .badge{border-radius:3px;font-size:11px;padding:3px 7px;margin-top:2px}
            .download-row progress{height:6px;border:0;border-radius:3px;overflow:hidden;margin:8px 0 3px}
            .download-row .actions{margin-bottom:0;gap:8px}.download-row .actions button{font-size:12px;min-height:38px}
            @media(max-width:600px){.cards{grid-template-columns:repeat(2,minmax(0,1fr));gap:22px 12px}.card .copy{padding:10px 0}.card-title{font-size:14px}.card>button{font-size:12px}.download-row{grid-template-columns:64px minmax(0,1fr);column-gap:12px!important;padding:14px}.download-row .download-cover{width:64px;height:96px}.download-row>strong{font-size:16px}.download-row .actions{grid-column:1/-1}}
            nav button:hover:not(:disabled){background:#263a44;color:#fff;border-bottom-color:#5cabc9}
            @media(prefers-reduced-motion:reduce){.card .poster,.card .cover{transition:none}.card .poster:hover,.card:focus-within .poster{transform:none}}
            /* Native Jellyfin reading treatment; requests use the sheet-caption reveal. */
            .card .poster,.card .poster:hover,.card:focus-within .poster{transform:none;transition:none}
            .poster-actions{position:absolute;inset:0;background:rgba(0,0,0,.5);opacity:0;pointer-events:none;transition:opacity .2s}
            .poster:is(:hover,:focus-within) .poster-actions{opacity:1;pointer-events:auto}
            .card .poster .poster-play{position:absolute;top:50%;left:50%;width:3em;height:3em;min-height:0;margin:-1.5em 0 0 -1.5em;padding:0;border:0;border-radius:50%;display:grid;place-items:center;background:rgba(0,0,0,.7);color:rgba(255,255,255,.76);font-size:130%;box-shadow:none;transition:.2s}
            .poster-play svg{display:block;width:1.6696em;height:1.6696em;fill:currentColor}
            .card .poster .poster-play:is(:hover,:focus-visible){transform:scale(1.4);background:rgba(0,164,220,.2);color:#00a4dc}
            .poster-play:focus-visible{outline:3px solid #61c7ed;outline-offset:3px}
            .card .poster .poster-request{position:absolute;bottom:0;left:0;right:0;width:100%;margin:0;padding:12px 6px;min-height:44px;border:0;border-radius:0;background:#101010e8;color:#fff;font-size:13px;font-weight:600;opacity:0;transform:translateY(6px);transition:opacity .18s ease,transform .18s ease}
            .poster:is(:hover,:focus-within) .poster-request{opacity:1;transform:none}
            .poster .cover img{transition:transform .18s ease,filter .18s ease}
            .poster:is(:hover,:focus-within) .cover img{transform:scale(1.035);filter:brightness(.85)}
            @media(hover:none),(pointer:coarse){.poster-actions,.card .poster .poster-request{opacity:1;pointer-events:auto;transform:none}}
            @media(prefers-reduced-motion:reduce){.poster-actions,.card .poster .poster-play,.card .poster .poster-request,.poster .cover img{transition:none;transform:none!important}}
            /* A quiet surface groups each cover, its information and download action. */
            article.card{background:#232323;border:0;border-radius:5px;overflow:hidden;padding:0}
            .card .cover{border:0;border-radius:0;box-shadow:none}
            .card .poster:hover .cover,.card:focus-within .cover{box-shadow:none}
            .card .copy{padding:13px 12px 12px}
            .card>button{width:calc(100% - 24px);margin:0 12px 12px}
            @media(max-width:600px){.card .copy{padding:11px 10px}.card>button{width:calc(100% - 20px);margin:0 10px 10px}}
            .selection-back{background:transparent;border:0;color:#bbb;padding:6px 0;margin-bottom:16px;min-height:36px}
            .selection-sheet{max-width:760px;margin:auto;background:#202020;border-radius:5px;padding:24px}
            .selection-heading{display:flex;gap:18px;align-items:center;padding-bottom:22px}
            .selection-art{flex:none;width:68px;height:102px;background:#292929;border-radius:3px;overflow:hidden}.selection-art img{width:100%;height:100%;object-fit:cover}
            .series-sheet{max-width:980px;margin:auto}
            .series-head{display:grid;grid-template-columns:104px minmax(0,1fr);gap:20px;align-items:start;padding:4px 0 18px}
            .series-poster{display:grid;justify-items:center;gap:4px}
            .series-poster .selection-art{width:100%;height:auto;aspect-ratio:2/3}
            .series-poster button.series-follow{background:transparent;color:#a8d7ed;border:0;text-decoration:underline;text-underline-offset:3px;box-shadow:none;padding:5px 0;min-height:34px;font-size:12px}
            .series-head h3{margin:0 0 9px;font-size:1.55rem}
            .series-downloads h4,.series-volumes h4{margin:0;font-size:1rem}
            .series-downloads p{margin:6px 0;color:#cbcbcb}
            .series-downloads progress{display:block;width:100%;max-width:560px;height:6px;margin:10px 0}
            .series-downloads .actions{margin:8px 0 0;gap:7px}
            .series-downloads .actions button,.series-list-tools button.series-queue{min-height:38px;padding:7px 12px}
            .series-volumes{border-top:1px solid #383838;padding-top:16px}
            .series-volumes-header{display:flex;flex-wrap:wrap;align-items:baseline;gap:6px 14px}
            .series-volumes-header small,.series-volumes .muted{color:#bdbdbd}
            .series-volumes .muted{margin:7px 0}
            .series-volume-grid{list-style:none;padding:0;margin:10px 0 0;display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,108px),1fr));gap:7px}
            .series-volume-grid li{display:grid;gap:3px;padding:8px 10px;background:#232323;border:1px solid #363636;border-radius:4px}
            .series-volume-grid strong{font-size:.88rem}
            .series-volume-grid span{font-size:.78rem;color:#c5c5c5}
            .series-volume-grid .done span{color:#a7d6b7}.series-volume-grid .error span{color:#f2b1a6}
            .series-list-tools{display:flex;align-items:end;justify-content:space-between;gap:8px 18px;flex-wrap:wrap;margin-bottom:14px}
            .series-list-tools form{flex:1 1 270px;margin:0}
            .card button.series-cover-link{position:relative;display:block;width:100%;padding:0;margin:0;border:0;border-radius:0;background:#222;overflow:hidden}
            .series-cover-link .cover img{transition:transform .18s ease,filter .18s ease}
            .series-cover-caption{position:absolute;inset:auto 0 0;padding:12px 6px;background:#101010e8;color:#fff;opacity:0;transform:translateY(6px);transition:opacity .18s ease,transform .18s ease}
            .series-cover-link:is(:hover,:focus-visible) .series-cover-caption{opacity:1;transform:none}
            .series-cover-link:is(:hover,:focus-visible) .cover img{transform:scale(1.035);filter:brightness(.85)}
            .card button.series-cover-link:focus-visible{outline:2px solid #61c7ed;outline-offset:-3px}
            @media(hover:none){.series-cover-caption{opacity:1;transform:none}}
            @media(prefers-reduced-motion:reduce){.series-cover-caption,.series-cover-link .cover img{transition:none;transform:none!important}}
            @media(max-width:480px){.series-head{grid-template-columns:76px minmax(0,1fr);gap:12px}.series-head h3{font-size:1.2rem}}
            .selection-identity{min-width:0}.selection-identity h3{font-size:22px;font-weight:500;margin:4px 0 6px}.selection-identity p{margin:0}
            .selection-section{border-top:1px solid #383838;padding:20px 0}.selection-section h4{font-size:15px;font-weight:600;margin:0 0 12px}
            .selection-section>label{display:flex;flex-direction:column;align-items:stretch;gap:7px;color:#bbb;font-size:12px}
            .selection-section select{width:100%;max-width:100%;font-size:14px}
            .selection-section .muted{margin:8px 0 12px;line-height:1.6}.selection-section details{border:0;margin:14px 0 0;padding:0}.selection-section summary{font-size:13px;color:#6ec9ed;padding:8px 0}
            .selection-section .chapters{border:0;border-radius:0;padding:0;gap:0;margin-top:10px}.selection-section .chapters label{border-radius:0;border-bottom:1px solid #333;background:transparent;padding:12px 4px;gap:12px}
            .selection-section .chapters small{font-size:11px;white-space:nowrap}.selection-section .chapters span{font-size:13px}
            .selection-footer{border-top:1px solid #383838;display:flex;align-items:center;justify-content:space-between;gap:24px;padding-top:20px}
            .selection-footer .selection{font-size:16px;font-weight:600;color:#eee;margin:0 0 5px}.selection-footer .muted{max-width:42ch;line-height:1.5;margin:0}
            .selection-footer>button{flex:none}.selection-note{font-size:12px;color:#999;line-height:1.6;margin:18px 0 0}.selection-empty{color:#ddd;font-size:14px}
            @media(max-width:600px){.selection-sheet{padding:16px}.selection-heading{gap:14px}.selection-identity h3{font-size:19px}.selection-footer{flex-direction:column;align-items:stretch;gap:16px}.selection-footer>button{width:100%}.selection-section .chapters label{flex-wrap:wrap}.selection-section .chapters small{margin-left:32px;width:100%}}
            .complement-sheet{max-width:820px;margin:auto}.complement-sheet>h3{font-size:22px;margin:5px 0 10px}.complement-sheet>.muted{font-size:14px;line-height:1.6}
            .complement-sheet>form{margin:22px 0 14px}.complement-guide{font-size:12px;color:#aaa;line-height:1.8;margin:20px 0;padding:14px 0;border-block:1px solid #333}
            article.complement-series{display:flex;align-items:center;justify-content:space-between;gap:20px;background:#232323;border:0;border-radius:4px;padding:18px 20px}.complement-series>div{min-width:0}.complement-series strong{font-size:16px;font-weight:500;overflow-wrap:anywhere}.complement-series small{display:block;margin-top:6px;font-size:12px}.complement-series>button{flex:none;font-size:12px}
            .complement-sources{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,320px),1fr));gap:16px;margin:20px 0}
            .mm-chapter-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(56px,1fr));gap:8px;margin:12px 0;max-height:320px;overflow:auto;padding:4px}.mm-chapter-grid .mm-cell{margin:0;padding:8px 4px;text-align:center;border:1px solid #649fea;border-radius:6px;background:#242832;color:#e7f0ff;font:inherit}.mm-cell[aria-pressed=true]{background:#2465ba;color:#fff}.mm-chapter-grid .present{background:#223b30;border-color:#567f68;color:#c3efd4}.mm-chapter-grid .ambiguous{background:#42351e;border-color:#a68344;color:#ffe1a3}
            article.complement-source{background:#232323;border:0;border-radius:4px;padding:20px;display:flex;flex-direction:column;gap:18px}
            .tome-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,280px),1fr));gap:12px;margin-top:16px}.tome-sheet article.complement-source{gap:10px;margin:12px 0;padding:16px}.tome-sheet article.complement-source p,.tome-sheet article.complement-source h4{margin:0;line-height:1.5}.tome-sheet .tome-grid article{margin:0}.tome-card .tome-missing{color:#ffd28c;background:#382c1c;border-radius:4px;padding:8px}.tome-card .tome-present{color:#b9e5cb}.tome-sheet small{line-height:1.5}
            .mm-chapter-grid button.mm-cell{cursor:pointer}.mm-chapter-grid button.mm-cell:hover,.mm-chapter-grid button.mm-cell:focus-visible{outline:2px solid #93c5ff;outline-offset:1px;background-color:#30486a}.mm-chapter-grid button.mm-cell[aria-pressed=true]:hover,.mm-chapter-grid button.mm-cell[aria-pressed=true]:focus-visible{background-color:#3076cb}
            .complement-source-heading{display:flex;align-items:center;gap:16px}.complement-source-heading>div:last-child{min-width:0}.complement-source-heading strong{font-size:17px;font-weight:500}.complement-source-heading p{margin:6px 0 0}.complement-source .download-cover{flex:none;width:58px;height:87px;border-radius:3px}
            .complement-source .complement-confirm{align-items:flex-start;font-size:13px;line-height:1.6;margin:0}.complement-confirm input{flex:none}.complement-source>button{margin-top:auto}
            @media(max-width:600px){article.complement-series{flex-direction:column;align-items:stretch;gap:14px;padding:16px}.complement-series>button{width:100%}.complement-sheet>form>button{width:100%}article.complement-source{padding:16px}}
            .list .download-row{background:#232323;border:0;border-radius:5px;padding:22px;gap:8px}
            .download-row>strong{font-size:19px;font-weight:500}.download-row>small{color:#999}.download-row>p{color:#ccc;line-height:1.6}
            .download-row progress{display:block;appearance:none;-webkit-appearance:none;height:8px;width:100%;background:#3b3b3b;border:0;border-radius:4px;overflow:hidden;accent-color:#00a4dc}
            .download-row progress::-webkit-progress-bar{background:#3b3b3b;border-radius:4px}
            .download-row progress::-webkit-progress-value{background:#00a4dc;border-radius:4px}
            .download-row progress::-moz-progress-bar{background:#00a4dc;border-radius:4px}
            .download-row .actions{border-top:1px solid #383838;padding-top:14px;margin-top:10px;align-items:center}
            .download-row .library-button{display:inline-flex;align-items:center;justify-content:center;min-height:38px;padding:8px 14px;background:#008dbd;color:#fff;text-decoration:none;border:1px solid #008dbd;border-radius:4px;font-size:13px;font-weight:500;box-sizing:border-box}
            .download-row .library-button:hover{background:#00b5ed;border-color:#00b5ed}.download-row .library-button:focus-visible{outline:3px solid #61c7ed;outline-offset:3px}
            .download-row .actions button{background:#303030;border-color:#444;font-weight:400}.download-row .actions button:hover:not(:disabled){background:#404040}.download-row .actions button.primary{background:#008dbd;border-color:#008dbd}
            @media(max-width:600px){.list .download-row{padding:16px}.download-row .actions>*{flex:1 1 auto}.download-row>strong{font-size:17px}}        `;
        const dialog = document.createElement("dialog");
        dialog.setAttribute("aria-label", "Fiches manga et demandes");
        const header = document.createElement("header");
        const brand = document.createElement("div");
        brand.append(el("div", "YOMINEXUS", "kicker"), el("h2", "Demandes"));
        header.append(brand, button("Fermer ×", () => dialog.close()));
        const nav = document.createElement("nav");
        nav.setAttribute("aria-label", "Sections des demandes");
        const content = document.createElement("main");
        const status = el("div", "", "status");
        status.setAttribute("role", "status");
        const lifetime = new AbortController();
        let focusRevision = 0;
        shadow.addEventListener("focusin", () => { focusRevision++; }, {signal: lifetime.signal});
        let activeCall, covers = new AbortController(), administrator = false;
        const progressTimer = setInterval(() => {
            if (content.contains(shadow.activeElement)) return;
            if (dialog.open && tab === "downloads" && !content.inert && !document.hidden) loadList();
        }, 30000);
        let tab = "search", lastSearch = null, searchText = typeof initial.query === "string" ? initial.query.slice(0, 100) : "", searchKind = "manga", offset = 0;
        let activeSeries = null, seriesQuery = "";
        let preference = {}, kindTouched = false;
        let queueFilters = {query: "", person: "", state: ""};
        const urls = new Set();
        const observer = new IntersectionObserver(entries => {
            entries.filter(e => e.isIntersecting).forEach(e => {observer.unobserve(e.target); void cover(e.target);});
        }, {root: dialog, rootMargin: "150px"});
        function el(tag, text = "", className = "") {
            const node = document.createElement(tag); node.textContent = text; node.className = className; return node;
        }
        function button(label, action, primary = false) {
            const node = el("button", label, primary ? "primary" : ""); node.type = "button"; node.onclick = action; return node;
        }
        function field(placeholder, type = "text", value = "") {
            const input = document.createElement("input"); input.type = type; input.placeholder = placeholder; input.value = value;
            input.setAttribute("aria-label", placeholder); return input;
        }
        function clearAssets() {
            covers.abort(); covers = new AbortController(); observer.disconnect();
            for (const url of urls) URL.revokeObjectURL(url); urls.clear();
        }
        async function api(operation, payload, signal) {
            const token = window.ApiClient?.accessToken?.();
            if (!token) throw new Error("Reconnecte-toi à Jellyfin.");
            const response = await fetch("/yominexus/requests/" + operation, {
                method: "POST", headers: {"Content-Type": "application/json", "X-Emby-Token": token, Authorization: 'MediaBrowser Token="' + token + '"'},
                body: JSON.stringify(payload), redirect: "error",
                signal: AbortSignal.any([lifetime.signal, signal || lifetime.signal, AbortSignal.timeout(60000)])
            });
            if (payload.cover) return response;
            let data;
            try { data = await response.json(); } catch { throw new Error("Le service Demandes est indisponible."); }
            if (!response.ok) throw new Error(data.error || "La demande a échoué.");
            return data;
        }
        async function cover(target) {
            const signal = covers.signal;
            try {
                const response = await api("search", {cover: Number(target.dataset.id)}, signal);
                if (!response.ok || !response.headers.get("content-type")?.startsWith("image/")) return;
                const blob = await response.blob();
                if (signal.aborted) return;
                const url = URL.createObjectURL(blob); urls.add(url);
                const image = document.createElement("img"); image.alt = ""; image.src = url; target.replaceChildren(image);
            } catch {}
        }
        async function run(operation, payload, display) {
            const focused = shadow.activeElement;
            const initialFocusRevision = focusRevision;
            const searchFocus = operation === "search" && typeof payload.query === "string" && content.contains(focused)
                ? {query: payload.query, selection: focused.matches('input[type="search"]') ? [focused.selectionStart, focused.selectionEnd] : null} : null;
            activeCall?.abort();
            const call = new AbortController(); activeCall = call;
            content.inert = true; status.textContent = "Chargement…";
            try {
                const data = await api(operation, payload, call.signal);
                if (call.signal.aborted || !dialog.open) return;
                clearAssets(); content.replaceChildren(); display(data);
            } catch (error) {
                if (!call.signal.aborted && dialog.open) {
                    status.replaceChildren(el("span", error.message + " "),
                        button("Réessayer", () => run(operation, payload, display)));
                }
            } finally {
                if (activeCall === call) {
                    content.inert = false;
                    if (searchFocus && focusRevision === initialFocusRevision && dialog.open && !call.signal.aborted) {
                        restoreRequestSearchFocus(content, searchFocus.query, searchFocus.selection);
                    }
                }
            }
        }
        const v2 = (payload = {}) => ({requestsV2: true, ...payload});
        function selectTab(nextTab) {
            tab = nextTab; offset = 0; activeSeries = null; renderNav();
            if (tab === "search") { activeCall?.abort(); content.inert = false; clearAssets(); content.replaceChildren(); showSearch(lastSearch); }
            else if (tab === "series") loadSeries();
            else loadList();
        }
        function renderNav() {
            nav.replaceChildren();
            for (const [id, label] of [["search", "Rechercher et demander"], ["series", "Fiches manga et demandes"]]) {
                const control = button(label, () => selectTab(id));
                if (tab === id || (id === "series" && tab === "downloads")) control.setAttribute("aria-current", "page");
                nav.append(control);
            }
        }
        function loadSeries() {
            run("list", v2({action:"seriesCards", query:seriesQuery}), data => {
                administrator = data.administrator;
                const form = document.createElement("form");
                const query = field("Rechercher une fiche", "search", seriesQuery);
                const submit = button("Filtrer"); submit.type = "submit";
                form.append(query, submit);
                form.onsubmit = event => {event.preventDefault(); seriesQuery = query.value.trim(); loadSeries();};
                const tools = el("div", "", "series-list-tools");
                const queue = button(data.administrator ? "File de téléchargement" : "Mes demandes", () => selectTab("downloads"));
                queue.classList.add("series-queue");
                tools.append(form, queue); content.append(tools);
                const cards = el("div", "", "cards");
                for (const item of data.items) {
                    const card = el("article", "", "card"), art = el("div", "Jaquette indisponible", "cover");
                    art.dataset.id = item.manga_id; observer.observe(art);
                    const open = button("", () => openSeries(item.id));
                    open.classList.add("series-cover-link");
                    open.setAttribute("aria-label", "Ouvrir la fiche de " + item.title);
                    open.append(art, el("span", "Ouvrir la fiche", "series-cover-caption"));
                    const copy = el("div", "", "copy");
                    copy.append(el("strong", item.title), el("p", item.status, "muted"));
                    card.append(open, copy);
                    cards.append(card);
                }
                content.append(cards);
                status.textContent = data.items.length ? data.items.length + " fiche(s)" : "Aucune fiche correspondante.";
            });
        }
        function openSeries(requestId, action = "seriesCard") {
            activeSeries = requestId; tab = "series"; renderNav();
            run("list", v2({action, requestId}), data => {
                const sheet = el("div", "", "series-sheet");
                const header = el("div", "", "series-head"), art = el("div", "", "selection-art");
                art.dataset.id = data.manga_id; observer.observe(art);
                const poster = el("div", "", "series-poster");
                poster.append(art);
                if (data.watch) {
                    const follow = button(data.watch.automatic ? "Arrêter le suivi" : "Suivre la série", () =>
                        run("list", v2({action:data.watch.automatic ? "watchStop" : "watchStart", requestId:data.watch.id}), () => openSeries(requestId)));
                    follow.classList.add("series-follow");
                    poster.append(follow);
                }
                const identity = el("div");
                identity.append(el("h3", data.title));
                header.append(poster, identity);
                const back = button("← Fiches manga et demandes", () => selectTab("series"));
                back.classList.add("selection-back");
                sheet.append(back, header); content.append(sheet);
                const downloads = el("section", "", "series-downloads");
                const progress = document.createElement("progress");
                progress.max = data.progress.total || 1; progress.value = data.progress.downloaded;
                progress.setAttribute("aria-label", "Chapitres téléchargés");
                downloads.append(el("h4", "Chapitres et téléchargements"),
                    el("p", data.progress.downloaded + " / " + data.progress.total + " chapitres · " + data.progress.status), progress);
                if (data.progress.reason) downloads.append(el("p", data.progress.reason, "muted"));
                const actions = el("div", "", "actions");
                actions.append(button("Actualiser", () => openSeries(requestId)),
                    button("Trouver les chapitres manquants", () => showSeriesMissing(data), true));
                if (data.administrator && (data.progress.active || data.progress.paused)) {
                    actions.append(button(data.progress.paused ? "Reprendre" : "Mettre en pause",
                        () => openSeries(requestId, data.progress.paused ? "seriesResume" : "seriesPause")),
                    button("Relancer les erreurs", () => openSeries(requestId, "seriesRetry")));
                }
                downloads.append(actions); identity.append(downloads);
                if (data.assembly) {
                    const tomes = el("section", "", "series-volumes");
                    const labels = {done:"Publié", native:"Importé tel quel", queued:"En attente", building:"Assemblage en cours", indexing:"Indexation", metadata:"Métadonnées", metadata_check:"Vérification", jellyfin:"Publication", error:"À vérifier"};
                    const volumes = [...data.assembly.volumes].sort((a,b) => String(a.volume).localeCompare(String(b.volume), "fr", {numeric:true}));
                    const published = volumes.filter(volume => volume.state === "done").length;
                    const title = el("div", "", "series-volumes-header");
                    title.append(el("h4", published ? "Tomes · " + published + (published === 1 ? " publié" : " publiés") : "Tomes"),
                        el("small", "Assemblage automatique " + (data.assembly.enabled ? "activé" : "désactivé")));
                    tomes.append(title);
                    if (data.assembly.detail && (!volumes.length || published < volumes.length)) tomes.append(el("p", data.assembly.detail, "muted"));
                    if (volumes.length) {
                        const grid = el("ul", "", "series-volume-grid");
                        for (const volume of volumes) {
                            const tile = el("li", "", volume.state);
                            tile.append(el("strong", "Tome " + volume.volume), el("span", labels[volume.state] || "En cours de traitement"));
                            grid.append(tile);
                        }
                        tomes.append(grid);
                    }
                    if (!data.assembly.volumes.length) tomes.append(el("p", "Aucun tome en cours ou publié.", "muted"));
                    sheet.append(tomes);
                }
                status.textContent = "";
            });
        }
        function showSeriesMissing(series) {
            const lookup = v2({action:"seriesMissing", requestId:series.id});
            run("list", lookup, data => {
                const count = data.selection.chapters.length;
                content.append(button("← " + series.title, () => openSeries(series.id)), el("h3", "Chapitres manquants"));
                if (data.unavailable) content.append(el("p", "Certains tomes sont temporairement impossibles à vérifier."));
                content.append(el("p", count ? count + " chapitre(s) disponibles sur la source de cette demande." : "Aucun chapitre manquant identifié sur cette source."));
                if (count) content.append(button("Choisir les chapitres à télécharger", () => run("list", lookup, current => {
                    if (!current.selection.chapters.length) {
                        content.append(button("← " + series.title, () => openSeries(series.id)));
                        status.textContent = current.unavailable ? "Vérification des tomes indisponible." : "Aucun chapitre manquant à télécharger.";
                        return;
                    }
                    showSelection(current.selection, current.kind === "complement" ? "manga" : current.kind, null, null, null);
                }), true));
                if (series.administrator && series.kind !== "webtoon") content.append(button("Comparer avec une autre source", () =>
                    run("search", {complementLookup:{query:series.title}}, showComplements)));
                status.textContent = "";
            });
        }
        function showSearch(data) {
            const form = document.createElement("form");
            const query = field("Titre à rechercher", "search", searchText);
            query.required = true; query.minLength = 2; query.maxLength = 100;
            const submit = button("Rechercher", null, true); submit.type = "submit";
            form.append(query, submit);
            form.onsubmit = event => {
                event.preventDefault(); searchText = query.value.trim();
                run("search", {query: searchText}, result => {lastSearch = result; showSearch(result);});
            };
            content.append(form);
            if (!data) {
                content.append(el("p", "Recherchez un titre, choisissez ses chapitres puis confirmez votre demande.", "empty"));
                status.textContent = "La recherche n’envoie aucun téléchargement."; return;
            }
            status.textContent = data.items.length + " résultat(s)" + (data.failedSources ? " · certaines sources n’ont pas répondu" : "");
            const cards = el("div", "", "cards");
            for (const item of [...data.items].sort((a,b) => Number(b.source === preference.source) - Number(a.source === preference.source))) {
                const card = el("article", "", "card"), art = el("div", "Pochette indisponible", "cover");
                art.dataset.id = item.id;
                const copy = el("div", "", "copy");
                const title = el("strong", item.title, "card-title"); title.title = item.title;
                copy.append(title, el("small", item.source, "card-source"));
                if (item.requestedLabel) copy.append(el("small", item.requestedLabel, "badge"));
                if (item.library) copy.append(el("small", "Dans votre bibliothèque", "badge"));
                const poster = el("div", "", "poster");
                const posterActions = el("div", "", "poster-actions");
                poster.append(art, posterActions);
                if (window.YomiNexusDirectReader?.open) {
                    const read = button("", () => window.YomiNexusDirectReader.open({mangaId: item.id, title: item.title, sourceName: item.source, kind: searchKind}));
                    read.className = "poster-play";
                    read.title = "Lire en direct";
                    read.setAttribute("aria-label", "Lire en direct " + item.title + " · sans téléchargement");
                    read.append(jellyfinPlayIcon());
                    posterActions.append(read);
                }
                const downloadAction = button("Télécharger", () => openSelection(item.id, ""));
                downloadAction.className = "poster-request";
                downloadAction.setAttribute("aria-label", "Télécharger " + item.title + " · " + item.source);
                posterActions.append(downloadAction);
                card.append(poster, copy);
                cards.append(card); observer.observe(art);
            }
            content.append(cards);
            if (!data.items.length) content.append(el("p", "Aucun résultat pour ce titre.", "empty"));
            if (data.nextGroup !== null && data.nextGroup !== undefined) content.append(button("Essayer les sources suivantes", () =>
                run("search", {query: searchText, group: data.nextGroup}, result => {lastSearch = result; showSearch(result);})));
        }
        async function savePreference(kind, source) {
            preference = {kind, source: source || ""};
            try {await api("list", v2({action: "savePreferences", preferences: preference}), lifetime.signal);} catch {}
        }
        function openSelection(id, kind, context = null, legacyRequestId = null, preset = null) {
            run("list", v2({action: "inspect", id}), info => {if (["manga", "webtoon"].includes(kind) && !preset) void savePreference(kind, info.source); showSelection(info, kind, context, legacyRequestId, preset);});
        }
        function showSelection(info, kind, context, legacyRequestId, preset) {
            const selected = new Set();
            const candidates = context ? new Set(context.ids) : null;
            const chapters = info.chapters.filter(c => (!candidates || candidates.has(c.id)) && (!preset || preset.has(c.id)));
            if (!context) for (const c of chapters.filter(c => !c.isDownloaded).slice(0, preset ? 250 : 50)) selected.add(c.id);
            const back = button("← Résultats", () => activeSeries ? openSeries(activeSeries) : selectTab("search"));
            back.className = "selection-back";
            const sheet = el("section", "", "selection-sheet"), heading = el("div", "", "selection-heading");
            const artwork = el("div", "", "selection-art"); artwork.dataset.id = info.id; observer.observe(artwork);
            const identity = el("div", "", "selection-identity");
            identity.append(el("small", "Téléchargement", "muted"), el("h3", info.title), el("p", info.source + " · " + info.language, "muted"));
            if (context) identity.append(el("p", context.present + " déjà présents dans Komga · " + chapters.length + " manquants", "muted"));
            heading.append(artwork, identity); sheet.append(heading); content.append(back, sheet);
            const destination = el("div", "", "selection-section"), chapterSection = el("div", "", "selection-section");
            destination.append(el("h4", "Destination")); chapterSection.append(el("h4", "Chapitres"));
            sheet.append(destination, chapterSection);
            let typeChoice;
            if (!["manga", "webtoon", "complement"].includes(kind)) {
                const label = document.createElement("label"); label.textContent = "Classer dans";
                typeChoice = document.createElement("select"); typeChoice.setAttribute("aria-label", label.textContent);
                typeChoice.add(new Option("Choisir Manga ou Webtoon…", ""));
                typeChoice.add(new Option("Manga", "manga")); typeChoice.add(new Option("Webtoon", "webtoon"));
                typeChoice.onchange = () => {kindTouched = true; searchKind = typeChoice.value;};
                label.append(typeChoice); destination.append(label, el("p", "Manga : pages classiques · Webtoon : défilement vertical.", "muted"));
            }
            if (!typeChoice) destination.append(el("p", kind === "webtoon" ? "Webtoon · défilement vertical" : kind === "complement" ? "Bibliothèque de la série existante" : "Manga · pages classiques"));
            const selection = el("p", "", "selection"), box = el("div", "", "chapters"), paging = el("div", "", "actions");
            let page = 0;
            const missing = chapters.filter(c => !c.isDownloaded);
            let missingOnly = false;
            const chooser = document.createElement("select"); chooser.setAttribute("aria-label", "Chapitres à télécharger");
            chooser.add(new Option("Les " + Math.min(50, missing.length) + " prochains chapitres manquants", "next"));
            chooser.add(new Option(missing.length <= 250 ? "Tous les chapitres manquants (" + missing.length + ")" : "Les 250 prochains chapitres manquants", "all"));
            chooser.add(new Option("Choisir certains chapitres…", "custom"));
            const details = document.createElement("details"), summary = el("summary", "Voir la liste des chapitres");
            details.append(summary, box, paging);
            chooser.onchange = () => {
                selected.clear();
                if (chooser.value !== "custom") for (const c of missing.slice(0, chooser.value === "all" ? 250 : 50)) selected.add(c.id);
                details.open = chooser.value === "custom"; renderChapters(); update();
            };
            const update = () => {selection.textContent = selected.size + (selected.size === 1 ? " chapitre sélectionné" : " chapitres sélectionnés"); confirm.disabled = !selected.size;};
            function renderChapters() {
                box.replaceChildren(); paging.replaceChildren();
                if (context) {
                    const entries = missingOnly ? [] : [
                        ...(context.numbers || []).map(number => ({number, state: "present"})),
                        ...(context.ambiguous || []).map(number => ({number, state: "ambiguous"}))
                    ];
                    entries.push(...chapters.filter(c => !missingOnly || !c.isDownloaded).map(c => ({number: context.byId.get(c.id), state: c.isDownloaded ? "downloaded" : "missing", id: c.id})));
                    entries.sort((a, b) => Number(a.number) - Number(b.number));
                    box.className = "mm-chapter-grid";
                    for (const {number, state, id} of entries) {
                        if (state !== "missing") {
                            const cell = el("span", (state === "ambiguous" ? "? " : state === "downloaded" ? "↓ " : "✓ ") + number, "mm-cell " + state);
                            cell.title = state === "ambiguous" ? "Numérotation à vérifier" : state === "downloaded" ? "Déjà téléchargé dans Suwayomi" : "Présent dans Komga";
                            box.append(cell); continue;
                        }
                        const cell = button((selected.has(id) ? "✓ " : "□ ") + number, () => {
                            if (selected.has(id)) selected.delete(id);
                            else if (selected.size < 250) selected.add(id);
                            else return;
                            cell.setAttribute("aria-pressed", String(selected.has(id)));
                            cell.textContent = (selected.has(id) ? "✓ " : "□ ") + number;
                            update();
                        });
                        cell.className = "mm-cell"; cell.setAttribute("aria-label", "Chapitre " + number); cell.setAttribute("aria-pressed", String(selected.has(id))); box.append(cell);
                    }
                    return;
                }
                for (const chapter of chapters.slice(page * 50, (page + 1) * 50)) {
                    const label = document.createElement("label"), check = field("", "checkbox");
                    check.checked = selected.has(chapter.id); check.disabled = chapter.isDownloaded;
                    check.setAttribute("aria-label", "Sélectionner " + chapter.name);
                    check.onchange = () => {
                        if (check.checked && selected.size >= 250) {check.checked = false; status.textContent = "Limite de 250 chapitres par demande."; return;}
                        if (check.checked) selected.add(chapter.id); else selected.delete(chapter.id);
                        chooser.value = "custom";
                        update();
                    };
                    label.append(check, el("span", chapter.name), el("small", chapter.isDownloaded ? "Déjà téléchargé" : "À télécharger"));
                    box.append(label);
                }
                if (page) paging.append(button("← Chapitres précédents", () => {page--; renderChapters();}));
                paging.append(el("span", "Page " + (page + 1) + " / " + Math.max(1, Math.ceil(chapters.length / 50))));
                if ((page + 1) * 50 < chapters.length) paging.append(button("Chapitres suivants →", () => {page++; renderChapters();}));
            }
            const confirm = button("Télécharger sur Jellyfin", () => {
                const chosenKind = typeChoice ? typeChoice.value : kind;
                if (!chosenKind) {status.textContent = "Choisissez Manga ou Webtoon avant de confirmer."; typeChoice.focus(); return;}
                if (!selected.size) {status.textContent = "Sélectionnez au moins un chapitre."; return;}
                if (["manga", "webtoon"].includes(chosenKind)) void savePreference(chosenKind, info.source);
                run("create", v2({id: info.id, kind: chosenKind, chapters: [...selected],
                    ...(legacyRequestId ? {requestId: legacyRequestId} : {}),
                    ...(context ? {series: context.series, confirmed: true} : {})}), result => {
                    if (activeSeries) openSeries(activeSeries);
                    else selectTab("series");
                    status.textContent = result.created ? "Demande enregistrée." : "Vous avez rejoint la demande existante.";
                });
            }, true);
            const chooserLabel = document.createElement("label"); chooserLabel.append(document.createTextNode("Chapitres à télécharger"), chooser);
            if (context) {
                const actions = el("div", "", "actions");
                const selectBatch = count => {
                    for (const chapter of missing.filter(c => !selected.has(c.id)).slice(0, Math.min(count, 250 - selected.size))) selected.add(chapter.id);
                    renderChapters(); update();
                };
                if (missing.length) actions.append(
                    button("+ 5", () => selectBatch(5)), button("+ 10", () => selectBatch(10)),
                    button("+ 50", () => selectBatch(50)), button("+ 100", () => selectBatch(100)),
                    button(missing.length > 250 ? "Cocher jusqu’à 250" : "Tout cocher", () => selectBatch(250)),
                    button("Tout décocher", () => {selected.clear(); renderChapters(); update();})
                );
                const filter = button("Manquants seulement", () => {missingOnly = !missingOnly; filter.setAttribute("aria-pressed", String(missingOnly)); renderChapters();});
                filter.setAttribute("aria-pressed", "false"); actions.prepend(filter);
                const legend = el("div", "", "actions");
                for (const [label, color] of [["Présent", "#567f68"], ["Sélectionné", "#2465ba"], ["À vérifier", "#a68344"]]) {
                    const item = el("span", "", "muted");
                    const dot = el("span", "●");
                    dot.style.color = color;
                    dot.setAttribute("aria-hidden", "true");
                    item.append(dot, document.createTextNode(" " + label));
                    legend.append(item);
                }
                chapterSection.append(legend, actions, box);
            } else {
                chapterSection.append(el("p", chapters.length + " chapitres · " + (chapters.length - missing.length) + " déjà téléchargés", "muted"), chooserLabel, details);
            }
            if (!missing.length) chapterSection.append(el("p", "Tous les chapitres disponibles sont déjà téléchargés.", "selection-empty"));
            const footer = el("div", "", "selection-footer"), recap = el("div");
            recap.append(selection, el("p", "Démarrage automatique si autorisé. Sinon, validation par un administrateur.", "muted"));
            footer.append(recap, confirm); sheet.append(footer);
            sheet.append(el("p", "Les fichiers sont téléchargés par Suwayomi. Leur disponibilité dans Jellyfin sera à vérifier dans le suivi.", "selection-note"));
            renderChapters(); update(); status.textContent = "Choisissez la destination et les chapitres avant de confirmer.";
        }
        function queueControl(action) {
            run('list',v2({action,workspace:true,offset,...queueFilters}),showList);
        }
        function loadList() {
            run("list", v2({action: tab === "downloads" ? "downloads" : tab === "queue" ? "queue" : "mine", offset,
                ...(administrator && tab === "downloads" ? queueFilters : {})}), showList);
        }
        function showList(data) {
            administrator = data.administrator; renderNav();
            status.textContent = data.total + " demande(s) · " + (tab === "queue" ? "file d’administration" : tab === "downloads" && administrator ? "suivi de tous les utilisateurs" : "vos participations");
            if (administrator && tab === "downloads") {
                const queue = data.nativeQueue;
                const panel = el('section','','status');
                panel.append(el('h3','Téléchargements en cours'));
                if (queue) {
                    panel.append(el('p',(queue.total ? queue.state === 'STARTED' ? 'En cours' : 'En pause' : 'File vide') + ' · ' + queue.total + ' chapitre(s) · ' + queue.errors + ' en échec'));
                    const actions = el('div','','actions');
                    actions.append(button('Actualiser',loadList),button('Mettre en pause',()=>queueControl('queuePause')),button('Reprendre',()=>queueControl('queueResume')),button('Relancer les erreurs',()=>queueControl('queueRetryErrors')));
                    panel.append(actions,el('p','Commandes pour toute la file Suwayomi. Les transferts liés sont affichés dans leurs demandes.','muted'));
                    if (queue.other.length) {
                        const details = el('details'); details.append(el('summary','Autres transferts Suwayomi'));
                        for (const q of queue.other.slice(0,250)) details.append(el('p',q.manga.title + ' · ' + q.chapter.name + ' · ' + q.state));
                        panel.append(details);
                    }
                } else panel.append(el('p',data.nativeQueueError || 'File Suwayomi indisponible. Les demandes restent accessibles.'));
                content.append(panel);
                const filters = document.createElement("form"); filters.className = "filters";
                const query = field("Filtrer par titre", "search", queueFilters.query);
                const person = field("Filtrer par demandeur", "search", queueFilters.person);
                const state = document.createElement("select"); state.setAttribute("aria-label", "État de la demande");
                for (const [value, label] of [["", "Tous les états"], ["pending", "En attente"], ["approved", "Validées"],
                    ["blocked", "À vérifier"], ["queued", "Transmises"], ["partial", "Partielles"], ["downloaded", "Téléchargées"], ["unconfirmed", "Envoi à confirmer"], ["rejected", "Refusées"]]) state.add(new Option(label, value));
                state.value = queueFilters.state;
                const submit = button("Filtrer", null); submit.type = "submit"; filters.append(query, person, state, submit);
                filters.onsubmit = event => {event.preventDefault(); queueFilters = {query: query.value, person: person.value, state: state.value}; offset = 0; loadList();};
                content.append(filters);
            }
            const list = el("div", "", "list");
            for (const item of data.items) {
                const row = el("article", "", "download-row");
                const artwork = el("div", "", "download-cover"); artwork.dataset.id = item.manga_id; observer.observe(artwork);
                row.append(artwork, el("strong", item.title));
                const badges = el("div"); badges.append(el("span", item.status, "badge"), el("span", {manga:"Manga",webtoon:"Webtoon",complement:"Complément"}[item.kind] || item.kind, "badge")); row.append(badges);
                if (item.transfer?.detail) row.append(el('p', item.transfer.detail, 'muted'));
                row.append(el("small", item.chapterCount + " chapitre(s) · " + item.created + " UTC"));
                row.append(el("p", "Demandé par " + (item.participants.map(p => p.name + (p.you ? " (vous)" : "")).join(", ") || "aucun participant") + " · " + item.count + " personne(s)"));
                if (item.progress) {
                    const progress = document.createElement("progress"); progress.max = item.progress.total || 1; progress.value = item.progress.downloaded;
                    progress.setAttribute("aria-label", "Chapitres téléchargés");
                    row.append(progress, el("p", item.progress.downloaded + " / " + item.progress.total + " chapitres téléchargés"), el("small", "Vérifié le " + item.progress.checked + " UTC"));
                } else row.append(el("p", "Progression pas encore disponible", "muted"));
                if (item.liveQueue?.length) {
                    const details = el('details');
                    details.append(el('summary',item.liveQueue.length + ' chapitre(s) dans Suwayomi · ' + item.liveQueue.filter(q=>q.state==='ERROR').length + ' en échec'));
                    for (const q of item.liveQueue) details.append(el('p',q.chapter.name + ' · ' + q.state));
                    row.append(details);
                }
                if (item.reason) row.append(el("p", item.reason, "muted"));
                const actions = el("div", "", "actions");
                if (item.library) {const link = el("a", "Voir dans Jellyfin", "library-button"); link.href = "#/details?id=" + encodeURIComponent(item.library.id); link.onclick = () => dialog.close(); actions.append(link);}
                if (administrator && ["error", "absent"].includes(item.transfer?.state) && ["queued", "partial", "unconfirmed"].includes(item.state)) actions.append(button("Réessayer", () => act("retry", item.id)));
                actions.append(button("Détail et historique", () => detail(item.id)));
                if (!item.chapterCount && item.state === "pending")
                    actions.append(button("Choisir les chapitres", () => openSelection(item.manga_id, item.kind, null, item.id), true));
                if (administrator && tab === "downloads" && item.chapterCount && ["pending", "rejected"].includes(item.state)) {
                    actions.append(button("Valider et télécharger", () => act("approveAndSubmit", item.id), true));
                    const reason = field("Motif du refus"); reason.maxLength = 500;
                    actions.append(reason, button("Refuser", () => {
                        if (!reason.value.trim()) {status.textContent = "Indiquez un motif de refus."; reason.focus(); return;}
                        act("reject", item.id, {reason: reason.value});
                    }));
                }
                if (administrator && tab === "downloads" && ["approved", "partial"].includes(item.state))
                    actions.append(button(item.state === "approved" ? "Lancer le téléchargement" : "Envoyer les chapitres restants", () => act("submit", item.id)));
                if (item.participants.some(p => p.you)) actions.append(button("Annuler ma demande", () => {
                    run("list", v2({action: "withdraw", requestId: item.id}), () => loadList());
                }));
                row.append(actions); list.append(row);
            }
            content.append(list);
            if (!data.items.length) content.append(el("p", "Aucune demande dans cette sélection.", "empty"));
            const pages = el("div", "", "actions");
            if (offset) pages.append(button("← Page précédente", () => {offset = Math.max(0, offset - 30); loadList();}));
            if (data.more) pages.append(button("Page suivante →", () => {offset += 30; loadList();}));
            content.append(pages);
            content.append(el("p", "Téléchargé dans Suwayomi ne signifie pas encore disponible dans Jellyfin. Annuler votre demande ne supprime aucun fichier, n’arrête pas un téléchargement déjà lancé et ne retire pas les demandes des autres utilisateurs.", "muted"));
        }
        function act(action, requestId, extra = {}) {
            run("list", v2({action, requestId, ...extra}), () => loadList());
        }
        function detail(requestId) {
            run("list", v2({action: "detail", requestId}), data => {
                content.append(button("← Retour", () => activeSeries ? openSeries(activeSeries) : loadList()), el("h3", data.item.title),
                    el("p", data.item.status, "badge"), el("p", data.item.reason));
                for (const batch of data.batches) content.append(el("p", "Lot " + batch.id + " · " + batch.chapters + " chapitres · " + batch.state));
                content.append(el("h3", "Historique"));
                const list = el("div", "", "list");
                const labels = {created: "Demande créée", joined: "Participation ajoutée", automatic: "Validation automatique",
                    approve: "Validation manuelle", reject: "Refus", sending: "Envoi du lot", queued: "Lot transmis", checked: "Vérification", withdrawn: "Demande annulée par cet utilisateur",
                    selected: "Périmètre confirmé", send_deferred: "Envoi différé"};
                for (const event of data.events) {
                    const row = el("article"); row.append(el("strong", labels[event.action] || event.action),
                        el("small", event.actor + " · " + event.created + " UTC"), el("p", event.detail)); list.append(row);
                }
                content.append(list); status.textContent = "Décisions et lots conservés pour cette demande.";
            });
        }
        function showComplements(data = null) {
            const sheet = el("section", "", "complement-sheet");
            sheet.append(el("h3", "Compléter la série"), el("p", "Comparez les chapitres de cette série avec une autre source.", "muted"));
            content.append(sheet);
            const form = document.createElement("form"), query = field("Titre dans votre bibliothèque Komga", "search");
            query.value = data?.query || "";
            const submit = button("Rechercher", null, true); submit.type = "submit";
            form.append(query, submit); form.onsubmit = event => {
                event.preventDefault(); run("search", {complementLookup: {query: query.value.trim()}}, showComplements);
            }; sheet.append(form);
            if (!data) {
                sheet.append(button("Parcourir ma bibliothèque", () => run("search", {complementLookup: {}}, showComplements)), el("p", "Choisir la série → Vérifier la source → Ajouter les chapitres", "complement-guide"));
                status.textContent = "Recherche dans le catalogue, sans téléchargement."; return;
            }
            const list = el("div", "", "list");
            for (const series of data.series) {
                const row = el("article", "", "complement-series"), identity = el("div");
                identity.append(el("strong", series.title), el("small", series.books + " livres dans la bibliothèque"));
                const actions = el("div", "", "actions");
                actions.append(button("Trouver les chapitres manquants", () => run("search", {complementLookup: {series: series.id}}, showComplementSources), true));
                row.append(identity, actions); list.append(row);
            }
            sheet.append(list); if (!data.series.length) sheet.append(el("p", "Aucune série trouvée. Essayez un autre titre.", "empty"));
            status.textContent = data.more ? "Premières séries affichées : précisez le titre pour affiner." : data.series.length + " série(s) trouvée(s).";
        }
        function showComplementSources(data) {
            const back = button("← Bibliothèque", () => {activeSeries ? openSeries(activeSeries) : selectTab("series");}); back.className = "selection-back";
            const sheet = el("section", "", "complement-sheet");
            sheet.append(el("small", "Vérifier la correspondance", "muted"), el("h3", data.title), el("p", "Comparez une source à la fois. Choisissez la même édition et la même numérotation.", "muted"));
            content.append(back, sheet);
            const sources = el("div", "", "complement-sources"); sheet.append(sources);
            for (const item of data.items) {
                const row = el("article", "", "complement-source"), art = el("div", "", "download-cover"); art.dataset.id = item.id; observer.observe(art);
                const heading = el("div", "", "complement-source-heading"), identity = el("div");
                identity.append(el("strong", item.title), el("p", item.source, "muted")); heading.append(art, identity); row.append(heading);
                const label = document.createElement("label"), same = field("Même édition et même numérotation", "checkbox");
                label.className = "complement-confirm"; label.append(same, document.createTextNode("Je confirme : même édition et même numérotation."));
                row.append(label, button("Comparer les chapitres", () => {
                    if (!same.checked) {status.textContent = "Confirmez l’édition et la numérotation avant la comparaison."; return;}
                    run("search", {complements: {series: data.series, manga: item.id, same: true}}, result => {
                        const context = {series: data.series, ids: result.items.map(i => i.id), present: result.count,
                            numbers: result.present, ambiguous: result.ambiguous, byId: new Map(result.items.map(i => [i.id, i.number]))};
                        if (context.ids.length || context.numbers?.length) {openSelection(item.id, "complement", context); return;}
                        const review = el("section", "", "complement-sheet");
                        review.append(el("h3", data.title), el("p", "Source comparée : " + item.source, "muted"));
                        const cards = el("div", "", "complement-sources");
                        const present = el("article", "", "complement-source");
                        present.append(el("strong", "✓ Déjà présents dans Komga"), el("p", String(result.count) + " chapitres dans la série"));
                        const missing = el("article", "", "complement-source");
                        missing.append(el("strong", "↓ Manquants dans Komga"), el("p", result.items.length ? "Chapitres " + result.items.map(i => i.number).join(", ") : "Aucun chapitre manquant pour cette source."));
                        cards.append(present, missing); review.append(cards);
                        if (result.ignored) review.append(el("p", result.ignored + " entrées ambiguës ou ignorées.", "muted"));
                        review.append(button("← Autres sources", () => {content.replaceChildren(); showComplementSources(data);}));
                        content.append(review);
                    });
                }, true)); sources.append(row);
            }
            if (!data.items.length) sources.append(el("p", "Aucune correspondance trouvée dans ces sources. Vous pouvez poursuivre la recherche.", "empty"));
            if (data.nextGroup !== null && data.nextGroup !== undefined) sheet.append(button("Essayer les sources suivantes", () => run("search", {complementLookup: {series: data.series, query: data.title, group: data.nextGroup}}, showComplementSources)));
            status.textContent = data.items.length + " correspondance(s) proposée(s)" + (data.failedSources ? " · certaines sources indisponibles" : "");
        }
        dialog.append(header, nav, content, status);
        dialog.addEventListener("close", () => {
            clearInterval(progressTimer); lifetime.abort(); activeCall?.abort(); clearAssets(); host.remove();
            if (opener?.isConnected) opener.focus();
        }, {once: true});
        shadow.append(styles, dialog); document.body.append(host); dialog.showModal();
        renderNav();
        if (Number.isInteger(initial.mangaId) && initial.mangaId > 0) openSelection(initial.mangaId, initial.kind || "", null, null, initial.chapterIds);
        else if (searchText.length >= 2) { tab = "search"; renderNav(); run("search", {query: searchText}, result => {lastSearch = result; showSearch(result);}); }
        else showSearch(null);
        // Discover management rights without replacing an in-progress search.
        void api("list", v2(), lifetime.signal).then(data => {
            if (!dialog.open) return;
            administrator = data.administrator;
            preference = data.preferences || {};
            if (!kindTouched && ["manga", "webtoon"].includes(preference.kind)) {
                searchKind = preference.kind; const choice = content.querySelector('select[aria-label="Type de demande"]'); if (choice) choice.value = searchKind;
            }
            renderNav();
        }).catch(() => {});
    }

    function requestSearchContext(hash, input, tabId) {
        const route = /^#\/?search(?:\.html)?(?:[/?]|$)/i.test(hash);
        const params = new URLSearchParams(hash.split("?")[1] || "");
        const query = String(input ?? params.get("query") ?? "").trim().slice(0, 100);
        const allowed = tabId ? ["smart-search-all", "smart-search-books", "smart-search-request"].includes(tabId) :
            ["all", "books", "book"].includes((params.get("type") || "all").toLowerCase());
        return {query, enabled: route && allowed && query.length >= 3};
    }

    class RequestSearchSession {
        constructor() { this.generation = 0; this.key = null; this.controller = null; }
        reset() { this.controller?.abort(); this.generation++; this.key = null; }
        begin(key) {
            this.reset(); this.key = key; this.controller = new AbortController();
            return {key, generation: this.generation, signal: this.controller.signal};
        }
        current(job) { return this.key === job.key && this.generation === job.generation && !job.signal.aborted; }
    }

    function installRequestSearch() {
        const session = new RequestSearchSession(), cache = new Map(), urls = new Set();
        let section, row, status, more, coverObserver, timer, frame, coverController = new AbortController();
        let lastToken, renderedKey = "";
        const css = document.createElement("style");
        css.textContent = `
            #yominexus-native-search{clear:both;box-sizing:border-box;min-width:0;margin:24px 0 32px;isolation:isolate}
            #yominexus-native-search[hidden]{display:none!important}
            #yominexus-native-search .mm-search-heading{display:flex;align-items:center;gap:16px;flex-wrap:wrap}
            #yominexus-native-search .mm-search-heading h2{flex:1;margin-block:0 8px}
            #yominexus-native-search .mm-search-more{background:#7c3aed!important;color:#fff!important;border:0;border-radius:5px;min-height:40px;padding:10px 16px;font-size:13px;font-weight:600;text-transform:none;box-shadow:none}
            #yominexus-native-search .mm-search-more:hover{background:#8b5cf6!important}
            #yominexus-native-search .mm-search-status{opacity:.75;font-size:13px;margin-block:8px 12px}
            #yominexus-native-search .mm-search-row{display:flex;gap:0;overflow-x:auto;overscroll-behavior-x:contain;
                scrollbar-width:thin;max-width:100%;padding-top:4px;padding-bottom:16px;scroll-snap-type:x proximity}
            #yominexus-native-search .mm-search-card{flex:0 0 var(--mm-search-card-width,200px);width:var(--mm-search-card-width,200px);scroll-snap-align:start}
            #yominexus-native-search .mm-search-poster{padding:0;border:0;position:absolute;inset:0;display:flex;
                align-items:center;justify-content:center;width:100%;height:100%;background:#20272b;color:inherit;cursor:pointer;border-radius:inherit}
            #yominexus-native-search .mm-search-poster img{display:block;width:100%;height:100%;object-fit:cover;border-radius:inherit}
            #yominexus-native-search .mm-search-title{background:transparent;border:0;color:inherit;font:inherit;cursor:pointer;
                max-width:100%;padding:0;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;white-space:normal}
            #yominexus-native-search .mm-search-source{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
            #yominexus-native-search .mm-search-actions{position:absolute;inset:0;z-index:2;padding:0;display:block;background:rgba(0,0,0,.5);opacity:0;pointer-events:none;transition:opacity .2s;border-radius:inherit}
            #yominexus-native-search .cardScalable:is(:hover,:focus-within) .mm-search-actions{opacity:1}
            #yominexus-native-search .mm-search-actions button{pointer-events:none}
            #yominexus-native-search .cardScalable:is(:hover,:focus-within) .mm-search-actions button{pointer-events:auto}
            #yominexus-native-search .mm-search-actions .mm-search-read{position:absolute;bottom:0;left:0;right:0;width:100%;margin:0;min-height:44px;padding:12px 6px;border:0;border-radius:0;background:#101010e8;color:#fff;font:600 13px system-ui;cursor:pointer;opacity:0;transform:translateY(6px);transition:opacity .18s ease,transform .18s ease}
            #yominexus-native-search .cardScalable:is(:hover,:focus-within) .mm-search-read{opacity:1;transform:none}
            #yominexus-native-search .mm-search-play svg{display:block;width:1.6696em;height:1.6696em;margin:auto;fill:currentColor}
            #yominexus-native-search .mm-search-play:focus-visible{transform:scale(1.4)}
            @media(hover:none),(pointer:coarse){#yominexus-native-search .mm-search-actions,#yominexus-native-search .mm-search-actions .mm-search-read{opacity:1;transform:none}#yominexus-native-search .mm-search-actions button{pointer-events:auto}#yominexus-native-search .mm-search-play{opacity:1}}
            #yominexus-native-search .cardText-first{height:2.6em;line-height:1.3;margin-top:8px}
            #yominexus-native-search .mm-search-title{width:100%;line-height:1.3}
            #yominexus-native-search .mm-search-source{font-size:12px;line-height:1.4;min-height:1.4em;opacity:.75}
            #yominexus-native-search .cardScalable{border-radius:5px;overflow:hidden}
            #yominexus-native-search .mm-search-poster img{transition:transform .18s ease,filter .18s ease}
            #yominexus-native-search .cardScalable:is(:hover,:focus-within) .mm-search-poster img{transform:scale(1.035);filter:brightness(.85)}
            @media(prefers-reduced-motion:reduce){#yominexus-native-search .mm-search-poster img,#yominexus-native-search .mm-search-actions,#yominexus-native-search .mm-search-actions button{transition:none;transform:none!important}}
            #yominexus-native-search :focus-visible{outline:3px solid var(--theme-primary-color,#8cd9f5);outline-offset:3px}
            @media(max-width:650px){
                #yominexus-native-search .mm-search-heading,
                #yominexus-native-search .mm-search-status,
                #yominexus-native-search .mm-search-row{padding-inline:16px!important}
                #yominexus-native-search .mm-search-heading h2{flex-basis:100%;font-size:20px}
                #yominexus-native-search .mm-search-card{flex-basis:145px;width:145px}
            }
        `;
        document.head.append(css);
        function cleanupCovers() {
            coverObserver?.disconnect(); coverController.abort(); coverController = new AbortController();
            for (const url of urls) URL.revokeObjectURL(url); urls.clear();
        }
        async function searchApi(payload, signal) {
            const token = window.ApiClient?.accessToken?.();
            if (!token) throw new Error("Reconnectez-vous à Jellyfin.");
            const response = await fetch("/yominexus/requests/search", {method: "POST", redirect: "error",
                headers: {"Content-Type": "application/json", "X-Emby-Token": token, Authorization: 'MediaBrowser Token="' + token + '"'}, body: JSON.stringify(payload),
                signal: AbortSignal.any([signal, AbortSignal.timeout(45000)])});
            if (payload.cover) {
                if (!response.ok) throw new Error("Couverture indisponible");
                return response.blob();
            }
            let data;
            try {data = await response.json();} catch {throw new Error("Le service de recherche est indisponible.");}
            if (!response.ok) throw new Error(data.error || "La recherche a échoué.");
            return data;
        }
        function context() {
            const page = document.querySelector("#searchPage:not(.hide)");
            const input = page?.querySelector("#searchTextInput");
            const active = page?.querySelector(".smart-search-btn.active, .smart-search-btn[aria-selected=true]");
            return {page, ...requestSearchContext(location.hash, input?.value, active?.id)};
        }
        function position(page) {
            const seerr = page.querySelector("[data-jellyseerr-section], .jellyseerr-section");
            const smart = page.querySelector("#smart-search-results");
            const visibleSeerr = seerr?.getClientRects().length ? seerr : null;
            const target = visibleSeerr || smart;
            if (target && section.nextElementSibling !== target) target.parentElement.insertBefore(section, target);
            else if (!target && section.parentElement !== page) page.append(section);
            const native = [...page.querySelectorAll(".verticalSection,.homePageSection,.itemsContainer")].find(element => !section.contains(element) && !element.contains(section) && element.querySelector(".card"));
            const reference = visibleSeerr || smart || native;
            const card = reference?.querySelector(".card");
            const heading = reference?.querySelector(".sectionTitle") || reference?.closest(".verticalSection,.homePageSection")?.querySelector(".sectionTitle") || section.querySelector(".sectionTitle");
            const measured = card?.getBoundingClientRect().width;
            if (measured > 80 && measured < 500 && section.style.getPropertyValue("--mm-search-card-width") !== measured + "px")
                section.style.setProperty("--mm-search-card-width", measured + "px");
            if (heading) {
                const padding = Math.max(0, heading.getBoundingClientRect().left - section.getBoundingClientRect().left);
                const cardBox = row.firstElementChild?.querySelector(".cardBox");
                const inset = cardBox ? parseFloat(getComputedStyle(cardBox).marginInlineStart) || 0 : 0;
                for (const element of section.querySelectorAll(".mm-search-heading,.mm-search-status,.mm-search-row")) {
                    const targetPadding = Math.max(0,padding - (element === row ? inset : 0)) + "px";
                    if (element.style.paddingInlineStart !== targetPadding) element.style.paddingInlineStart = targetPadding;
                }
                row.style.scrollPaddingInlineStart = getComputedStyle(row).paddingInlineStart;
            }
        }
        function build(page) {
            section = document.createElement("section"); section.id = "yominexus-native-search";
            section.setAttribute("aria-label", "Mangas et Webtoons à demander");
            const heading = document.createElement("div"); heading.className = "mm-search-heading sectionTitleContainer sectionTitleContainer-cards padded-left padded-right";
            const title = document.createElement("h2"); title.className = "sectionTitle sectionTitle-cards";
            title.textContent = "Mangas et Webtoons à demander";
            more = document.createElement("button"); more.type = "button"; more.className = "emby-button mm-search-more";
            more.textContent = "Voir tous les résultats";
            more.onclick = () => openRequests({query: context().query});
            heading.append(title, more);
            status = document.createElement("p"); status.className = "mm-search-status padded-left padded-right";
            status.setAttribute("role", "status");
            row = document.createElement("div"); row.className = "mm-search-row padded-left padded-right";
            row.setAttribute("aria-label", "Résultats Suwayomi");
            section.append(heading, status, row); page.append(section); renderedKey = "";
        }
        function render(data, query, key) {
            cleanupCovers(); row.replaceChildren(); renderedKey = key;
            status.replaceChildren(document.createTextNode(data.items.length ?
                "Résultats Suwayomi · sources françaises" : "Aucun résultat dans ce groupe de sources. Essayez toutes les sources."));
            if (data.failedSources) status.append(document.createTextNode(" Certaines sources n’ont pas répondu."));
            const currentCover = coverController;
            coverObserver = new IntersectionObserver(entries => {
                for (const {target, isIntersecting} of entries) {
                    if (!isIntersecting) continue;
                    coverObserver.unobserve(target);
                    void searchApi({cover: Number(target.dataset.coverId)}, currentCover.signal).then(blob => {
                        if (currentCover.signal.aborted || !target.isConnected || !blob.type.startsWith("image/")) return;
                        const url = URL.createObjectURL(blob); urls.add(url);
                        const image = document.createElement("img"); image.alt = ""; image.decoding = "async"; image.src = url;
                        target.replaceChildren(image);
                    }).catch(() => {});
                }
            }, {rootMargin: "200px"});
            for (const item of data.items.slice(0, 12)) {
                const card = document.createElement("article"); card.className = "card overflowPortraitCard card-hoverable mm-search-card";
                const box = document.createElement("div"); box.className = "cardBox cardBox-bottompadded";
                const scalable = document.createElement("div"); scalable.className = "cardScalable";
                const padder = document.createElement("div"); padder.className = "cardPadder cardPadder-overflowPortrait";
                const poster = document.createElement("button"); poster.type = "button";
                poster.className = "cardImageContainer coveredImage cardContent mm-search-poster";
                poster.dataset.coverId = String(item.id); poster.textContent = "Pochette indisponible";
                poster.setAttribute("aria-label", "Voir " + item.title + " · " + item.source);
                const open = () => openRequests({query, mangaId: item.id});
                poster.onclick = open;
                const titleBox = document.createElement("div"); titleBox.className = "cardText cardTextCentered cardText-first";
                const title = document.createElement("button"); title.type = "button"; title.className = "mm-search-title";
                title.textContent = item.title; title.onclick = open; titleBox.append(title);
                const sourceLabel = document.createElement("div"); sourceLabel.className = "cardText cardTextCentered cardText-secondary mm-search-source";
                sourceLabel.textContent = item.source + " · " + (item.language || "fr");
                if (item.requestedLabel) sourceLabel.textContent += " · " + item.requestedLabel;
                if (item.library) sourceLabel.textContent += " · Dans votre bibliothèque";
                const read = document.createElement("button"); read.type = "button";
                read.className = "mm-search-play cardOverlayButton cardOverlayButton-hover paper-icon-button-light cardOverlayFab-primary";
                read.title = "Lire en direct"; read.append(jellyfinPlayIcon());
                read.setAttribute("aria-label", "Lire en direct " + item.title + " · sans téléchargement");
                read.onclick = () => window.YomiNexusDirectReader?.open({mangaId: item.id, title: item.title, sourceName: item.source});
                const downloadButton = document.createElement("button"); downloadButton.type = "button"; downloadButton.className = "mm-search-read"; downloadButton.textContent = "Demander"; downloadButton.onclick = open;
                downloadButton.setAttribute("aria-label", "Demander " + item.title + " · " + item.source);
                const actions = document.createElement("div"); actions.className = "mm-search-actions cardOverlayContainer";
                if (window.YomiNexusDirectReader?.open) actions.append(read);
                actions.append(downloadButton);
                scalable.append(padder, poster, actions); box.append(scalable, titleBox, sourceLabel); card.append(box); row.append(card);
                coverObserver.observe(poster);
            }
            row.scrollLeft = 0;
        }
        async function load(query, key) {
            const job = session.begin(key);
            status.textContent = "Recherche dans les sources françaises…";
            try {
                const data = await searchApi({query}, job.signal);
                if (!session.current(job) || !section?.isConnected || !context().enabled || context().query.toLowerCase() !== key) return;
                cache.set(key, {data, time: Date.now()});
                while (cache.size > 6) cache.delete(cache.keys().next().value);
                render(data, query, key); position(context().page);
            } catch (error) {
                if (!session.current(job) || !section?.isConnected) return;
                status.replaceChildren(document.createTextNode(error.message + " "));
                const retry = document.createElement("button"); retry.type = "button"; retry.className = "emby-button";
                retry.textContent = "Réessayer"; retry.onclick = () => {cache.delete(key); void load(query, key);}; status.append(retry);
            }
        }
        function attach() {
            const token = window.ApiClient?.accessToken?.();
            if (token !== lastToken) {session.reset(); cache.clear(); renderedKey = ""; lastToken = token;}
            const current = context();
            if (!token || !current.enabled || !current.page) {
                if (section && !section.hidden) section.hidden = true;
                session.reset(); clearTimeout(timer); cleanupCovers(); renderedKey = ""; return;
            }
            if (!section?.isConnected || !current.page.contains(section)) {session.reset(); clearTimeout(timer); cleanupCovers(); build(current.page);}
            if (section.hidden) section.hidden = false;
            position(current.page);
            const key = current.query.toLowerCase();
            if (session.key === key || renderedKey === key) return;
            session.reset(); cleanupCovers(); clearTimeout(timer); row.replaceChildren(); renderedKey = "";
            const cached = cache.get(key);
            if (cached && Date.now() - cached.time < 60000) {render(cached.data, current.query, key); return;}
            // Reserve the key immediately so mutations cannot restart the debounce.
            session.key = key; status.textContent = "Recherche dans les sources françaises…";
            timer = setTimeout(() => void load(current.query, key), 900);
        }
        function schedule() { if (!frame) frame = requestAnimationFrame(() => {frame = null; attach();}); }
        new MutationObserver(schedule).observe(document.body, {childList: true, subtree: true, attributes: true,
            attributeFilter: ["class", "style", "aria-selected", "aria-pressed"]});
        document.addEventListener("input", event => {if (event.target.id === "searchTextInput") schedule();});
        document.addEventListener("click", event => {if (event.target.closest?.(".smart-search-btn")) schedule();}, true);
        addEventListener("hashchange", schedule); addEventListener("resize", schedule); schedule();
    }

    // Geometry is independent of Jellyfin's theme and of LTR/RTL ordering.
    function menuButtonFits(rect, header, obstacles, viewportWidth) {
        if (rect.width < 44 || rect.height < 44 || rect.left < 0 || rect.right > viewportWidth ||
            rect.top < header.top - 1 || rect.bottom > header.bottom + 1) return false;
        return !obstacles.some(other => Math.min(rect.right, other.right) - Math.max(rect.left, other.left) > 2 &&
            Math.min(rect.bottom, other.bottom) - Math.max(rect.top, other.top) > 2);
    }

    let menuFrame = null;
    let observedMenuHeader = null;
    let blockedMenuWidth = null;
    const compactSources = new Map();
    const menuResize = new ResizeObserver(() => { blockedMenuWidth = null; mountMenu(); });

    function restoreCompactActions() {
        for (const [original, saved] of compactSources) {
            if (saved.display) original.style.setProperty("display", saved.display, saved.priority);
            else original.style.removeProperty("display");
            saved.proxy.remove();
        }
        compactSources.clear();
        observedMenuHeader?.removeAttribute("data-yominexus-compact-header");
    }

    function compactHeaderActions(header, tray, compact) {
        if (!compact || !tray) { restoreCompactActions(); return; }
        if (!header.hasAttribute("data-yominexus-compact-header")) header.setAttribute("data-yominexus-compact-header", "true");
        if (!document.getElementById("yominexus-menu-style")) {
            const css = document.createElement("style"); css.id = "yominexus-menu-style";
            css.textContent = `@media(max-width:359px){
                [data-yominexus-compact-header]{padding-inline:0!important;column-gap:0!important}
                [data-yominexus-compact-header] .MuiIconButton-root,
                [data-yominexus-compact-header] #je-header-launcher{
                    box-sizing:border-box!important;width:44px!important;min-width:44px!important;max-width:44px!important;
                    height:44px!important;min-height:44px!important;padding:0!important;margin-inline:0!important;flex:0 0 44px!important}
            }`;
            document.head.append(css);
        }
        // Keep every native popup control in place: its geometry anchors its popup.
        // Only these two independent feature dialogs are proxied into JE's tray.
        for (const [original, saved] of compactSources) if (!original.isConnected) {
            saved.proxy.remove(); compactSources.delete(original);
        }
        const controls = [...header.querySelectorAll("button,a")].filter(element =>
            element.getClientRects().length && getComputedStyle(element).visibility === "visible" &&
            getComputedStyle(element).display !== "none");
        const rectangles = controls.map(element => element.getBoundingClientRect());
        const crowded = rectangles.some(a => a.left < 0 || a.right > document.documentElement.clientWidth) ||
            rectangles.some((a, index) => rectangles.slice(index + 1).some(b =>
            Math.min(a.right, b.right) - Math.max(a.left, b.left) > 2 &&
            Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 2));
        if (!crowded && !compactSources.size) return;
        for (const [selector, label] of [[".media-bar-settings-button", "Réglages du bandeau"],
            [".headerMoonfinButton", "Moonfin"]]) {
            const original = header.querySelector(selector);
            if (!original) continue;
            let saved = compactSources.get(original);
            if (!saved) {
                const proxy = document.createElement("button");
                proxy.type = "button"; proxy.className = "headerButton paper-icon-button-light";
                proxy.id = selector.includes("media-bar") ? "yominexus-mediabar-action" : "yominexus-moonfin-action";
                proxy.title = label; proxy.setAttribute("aria-label", label); proxy.dataset.headerLabel = label;
                Object.assign(proxy.style, {display: "inline-flex", alignItems: "center", justifyContent: "center",
                    alignSelf: "center", width: "44px", minWidth: "44px", height: "44px", padding: "0",
                    margin: "0", border: "0", background: "transparent", color: "inherit", cursor: "pointer", flex: "0 0 44px"});
                proxy.append(...[...original.childNodes].map(child => child.cloneNode(true)));
                proxy.querySelectorAll("[id]").forEach(element => element.removeAttribute("id"));
                proxy.querySelectorAll("svg,img").forEach(element => Object.assign(element.style, {width: "24px", height: "24px"}));
                proxy.onclick = event => {
                    event.preventDefault(); event.stopPropagation();
                    if (original.isConnected && !original.disabled) original.click();
                };
                saved = {proxy, display: original.style.getPropertyValue("display"), priority: original.style.getPropertyPriority("display")};
                compactSources.set(original, saved);
            }
            if (saved.proxy.parentElement !== tray) tray.append(saved.proxy);
            if (original.style.getPropertyValue("display") !== "none" || original.style.getPropertyPriority("display") !== "important")
                original.style.setProperty("display", "none", "important");
        }
    }

    let handledMissingLink = "";
    function mountMenu() {
        if (menuFrame !== null) return;
        menuFrame = requestAnimationFrame(() => {
            menuFrame = null; reconcileMenu();
            const hash = location.hash;
            if (!requestsEnabled || !window.ApiClient?.accessToken?.() || hash === handledMissingLink || !/^#\/?search\?/i.test(hash)) return;
            const params = new URLSearchParams(hash.split("?")[1]);
            const mangaId = Number(params.get("mmManga"));
            const raw = params.get("mmChapters") || "";
            if (!Number.isSafeInteger(mangaId) || mangaId < 1 || mangaId > 2147483647 || raw.length > 2750) return;
            const ids = raw.split(",").map(Number);
            if (ids.length > 250 || !ids.every(id => Number.isSafeInteger(id) && id > 0 && id <= 2147483647)) return;
            handledMissingLink = hash;
            openRequests({mangaId, kind: "manga", chapterIds: new Set(ids)});
        });
    }

    function menuEntry(id, label, icon = "book", trigger = false) {
        const link = document.createElement(requestsEnabled || trigger ? "button" : "a");
        link.id = id;
        link.dataset.yominexusEntry = "true";
        if (trigger) {
            link.type = "button";
        } else if (requestsEnabled) {
            link.type = "button";
            link.addEventListener("click", () => {
                const launcher = link.closest("#je-header-launcher-panel");
                launcher?.querySelector(".je-launcher-close")?.click();
                document.getElementById("yominexus-menu-popup")?.close();
                openRequests();
            });
        } else {
            link.href = new URL(".", source).href;
            link.target = "_blank";
            link.rel = "noopener noreferrer";
        }
        link.title = requestsEnabled ? "Fiches manga et demandes" : "Ouvrir YomiNexus";
        link.setAttribute("aria-label", link.title);
        const ns = "http://www.w3.org/2000/svg";
        const svg = document.createElementNS(ns, "svg");
        for (const [key, value] of Object.entries({viewBox: "0 0 24 24", width: "24", height: "24", "aria-hidden": "true"}))
            svg.setAttribute(key, value);
        if (icon === "more") {
            for (const cy of [5, 12, 19]) {
                const dot = document.createElementNS(ns, "circle");
                dot.setAttribute("cx", "12"); dot.setAttribute("cy", String(cy)); dot.setAttribute("r", "1.8");
                dot.setAttribute("fill", "currentColor"); svg.append(dot);
            }
        } else {
            const path = document.createElementNS(ns, "path");
            path.setAttribute("d", "M12 6c-3-2-6-2-9-1v14c3-1 6-1 9 1 3-2 6-2 9-1V5c-3-1-6-1-9 1Zm0 0v14");
            path.setAttribute("fill", "none"); path.setAttribute("stroke", "currentColor");
            path.setAttribute("stroke-width", "1.75"); svg.append(path);
        }
        link.append(svg);
        if (label) {
            const text = document.createElement("span"); text.textContent = link.title; link.append(text);
        }
        return link;
    }

    function openMenuPopup(trigger) {
        const existing = document.getElementById("yominexus-menu-popup");
        if (existing) { existing.close(); return; }
        const popup = document.createElement("dialog");
        popup.id = "yominexus-menu-popup";
        popup.setAttribute("aria-label", "YomiNexus");
        Object.assign(popup.style, {position: "fixed", inset: "auto", margin: "0", padding: "8px",
            width: "min(320px, calc(100vw - 24px))", maxWidth: "calc(100vw - 24px)",
            border: "1px solid #42565d", borderRadius: "12px", background: "#182327", color: "#edf3f0"});
        const item = menuEntry("yominexus-popup-entry", true);
        Object.assign(item.style, {display: "flex", alignItems: "center", gap: "12px", width: "100%",
            minHeight: "48px", border: "0", padding: "12px", borderRadius: "8px", background: "transparent",
            color: "inherit", font: "14px system-ui", cursor: "pointer", textDecoration: "none"});
        popup.append(item); document.body.append(popup);
        trigger.setAttribute("aria-expanded", "true");
        popup.addEventListener("close", () => {
            trigger.setAttribute("aria-expanded", "false"); popup.remove();
            if (trigger.isConnected) trigger.focus();
        }, {once: true});
        popup.addEventListener("click", event => {
            if (event.target !== popup) return;
            const r = popup.getBoundingClientRect();
            if (event.clientX < r.left || event.clientX > r.right || event.clientY < r.top || event.clientY > r.bottom) popup.close();
        });
        popup.showModal();
        const anchor = trigger.getBoundingClientRect(), size = popup.getBoundingClientRect();
        const width = document.documentElement.clientWidth;
        popup.style.left = Math.max(12, Math.min(anchor.right - size.width, width - size.width - 12)) + "px";
        popup.style.top = Math.max(12, Math.min(anchor.bottom + 6, innerHeight - size.height - 12)) + "px";
        item.focus();
    }

    function reconcileMenu() {
        document.body.querySelector(':scope > button[aria-label="Demandes YomiNexus"]')?.remove();
        const visible = element => element?.isConnected && element.getClientRects().length &&
            getComputedStyle(element).visibility === "visible" && getComputedStyle(element).display !== "none";
        const removeToolbar = () => document.getElementById("yominexus-toolbar")?.remove();
        const player = [...document.querySelectorAll(".videoOsdPage:not(.hide), .slideshowSwiperContainer, #yominexus-webtoon[open]")].some(visible);
        if (/^#\/?(?:video|playback|login|selectserver|startup)(?:\.html)?(?:[/?]|$)/i.test(location.hash) || player) {
            restoreCompactActions(); removeToolbar();
            document.getElementById("yominexus-menu-popup")?.close();
            return;
        }
        const header = [...document.querySelectorAll("header.MuiAppBar-root .MuiToolbar-root, .skinHeader .headerRight")].find(visible);
        if (header !== observedMenuHeader) {
            restoreCompactActions(); menuResize.disconnect(); observedMenuHeader = header; blockedMenuWidth = null;
            if (header) menuResize.observe(header);
        }
        if (!header) {
            removeToolbar(); document.getElementById("yominexus-menu-popup")?.close(); return;
        }
        const compact = document.documentElement.clientWidth < 900;
        let nativeTray = null;
        try { nativeTray = window.JellyfinEnhanced?.headerActions?.getTray?.(); } catch {}
        if (!nativeTray?.isConnected) nativeTray = header.querySelector(".je-header-buttons-tray");
        compactHeaderActions(header, nativeTray, compact);
        // JE owns collapse, mirroring, pagination, keyboard input and focus.
        // Register the real action in its tray, never a second competing menu.
        const mode = !nativeTray && compact ? "more" : "book";
        const container = nativeTray ?? (header.matches(".headerRight") ? header : header.querySelector(".headerRight")) ?? header;
        const headerWidth = header.getBoundingClientRect().width;
        if (!nativeTray && blockedMenuWidth === headerWidth) return;
        let link = document.getElementById("yominexus-toolbar");
        if (link?.parentElement !== container || link.dataset.mode !== mode) {
            link?.remove();
            link = menuEntry("yominexus-toolbar", false, mode, mode === "more");
            link.dataset.mode = mode;
            link.dataset.headerLabel = link.title;
            link.className = "headerButton paper-icon-button-light";
            Object.assign(link.style, {display: "inline-flex", position: "static", alignItems: "center",
                justifyContent: "center", alignSelf: "center", color: "inherit", flex: "0 0 44px",
                width: "44px", minWidth: "44px", height: "44px", margin: "0", padding: "0", border: "0",
                background: "transparent", cursor: "pointer", boxSizing: "border-box", lineHeight: "1"});
            if (mode === "more") {
                link.setAttribute("aria-label", "Plus — YomiNexus");
                link.setAttribute("aria-haspopup", "dialog"); link.setAttribute("aria-expanded", "false");
                link.onclick = () => openMenuPopup(link);
            }
            const anchor = container.querySelector("#je-header-launcher, .headerUserButton");
            if (anchor?.parentElement === container) container.insertBefore(link, anchor);
            else container.append(link);
        }
        if (nativeTray) return;
        const rect = link.getBoundingClientRect();
        const obstacles = [...header.querySelectorAll("button,a,[role=button]")]
            .filter(other => other !== link && !link.contains(other) && !other.contains(link) && visible(other))
            .map(other => other.getBoundingClientRect());
        if (!menuButtonFits(rect, header.getBoundingClientRect(), obstacles, document.documentElement.clientWidth)) {
            blockedMenuWidth = headerWidth; removeToolbar();
        } else blockedMenuWidth = null;
    }

    async function update() {
        mountMenu();
        document.getElementById(buttonId)?.remove();
        const route = location.hash;
        if (!mapped.size || !crypto.subtle || !/^#\/?(?:details|item)(?:[/?]|$)/.test(route)) return;
        const id = new URLSearchParams(route.split("?")[1] || "").get("id");
        if (!id) return;
        const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(id));
        const key = Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, "0")).join("");
        if (route !== location.hash || !mapped.has(key) || (komgaBooks.has(key) && !webtoonBooks.has(key))) return;
        const destination = new URL("jellyfin", source);
        destination.searchParams.set("id", id);
        const host = document.createElement("div");
        host.id = buttonId;
        const shadow = host.attachShadow({mode: "open"});
        const link = document.createElement("a");
        link.href = destination.href;
        link.textContent = "Lire avec YomiNexus";
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        Object.assign(link.style, {
            display: "inline-block", padding: "12px 16px", background: "#13392f",
            color: "white", borderRadius: "8px", font: "600 15px system-ui"
        });
        Object.assign(host.style, {position: "fixed", bottom: "20px", right: "20px", zIndex: "500"});
        shadow.append(link);
        if (frameOrigin === location.origin && destination.protocol === "https:") {
            link.addEventListener("click", event => {
                if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
                event.preventDefault();
                openReader(shadow, destination.href);
            });
        }
        if (!document.getElementById(buttonId)) document.body.append(host);
    }

    function bookVolumeCaption(series, title) {
        const name = title.trim(), prefix = series.trim();
        if (!prefix || !name.startsWith(prefix)) return null;
        const match = /^\s*[·–—-]\s*((?:Tome|Volume)\s+\d{1,4}(?:[.,]\d+)?(?:\s+\(partiel\))?)$/i.exec(name.slice(prefix.length));
        return match ? match[1] : null;
    }

    function installBookVolumeCaptions() {
        let frame = null;
        function schedule() {
            if (frame !== null) return;
            frame = requestAnimationFrame(() => {
                frame = null;
                for (const link of document.querySelectorAll('.card .cardText-secondary a[data-type="Book"]')) {
                    const series = link.closest('.card')?.querySelector('.cardText-first')?.textContent || '';
                    const caption = bookVolumeCaption(series, link.textContent);
                    // Change only a redundant generated caption. Keep the full
                    // metadata, tooltip, destination, custom titles and year rows.
                    if (caption && caption !== link.textContent) link.textContent = caption;
                }
            });
        }
        new MutationObserver(schedule).observe(document.body, {childList: true, subtree: true, characterData: true});
        schedule();
    }

    function start() {
        installBookVolumeCaptions();
        mountKomgaPages();
        if (requestsEnabled) installRequestSearch();
        const nativeActions = new WeakSet();
        const pending = new WeakSet();
        window.addEventListener("click", async event => {
            if (!webtoonBridge || event.defaultPrevented || event.button !== 0 || event.ctrlKey ||
                event.metaKey || event.shiftKey || event.altKey) return;
            const target = event.target;
            const action = target.closest?.('[data-action="play"], [data-action="resume"], .btnPlay, .btnResume');
            if (!action || nativeActions.has(action)) return;
            const card = action.closest('[data-id][data-type]');
            const route = location.hash;
            const detail = action.matches(".btnPlay, .btnResume") && /^#\/?(?:details|item)(?:[/?]|$)/.test(route);
            const id = card ? card.dataset.type === "Book" && card.dataset.id :
                detail && new URLSearchParams(route.split("?")[1] || "").get("id");
            if (!id || !/^[a-f0-9]{32}$/i.test(id)) return;
            event.preventDefault();
            event.stopImmediatePropagation();
            if (pending.has(action)) return;
            pending.add(action);
            const controller = new AbortController();
            try {
                const response = await loadComicPage(id, 0, controller.signal, true);
                if (route === location.hash && action.isConnected) openWebtoon(response, controller, id);
                else controller.abort();
            } catch {
                if (route === location.hash && action.isConnected) {
                    nativeActions.add(action);
                    try { action.click(); } finally { nativeActions.delete(action); }
                }
            } finally {
                pending.delete(action);
            }
        }, true);
        if (requestsEnabled) document.addEventListener("yominexus:open-requests", openRequests);
        new MutationObserver(mountMenu).observe(document.body, {childList: true, subtree: true, attributes: true, attributeFilter: ["class", "hidden"]});
        addEventListener("resize", () => {
            blockedMenuWidth = null;
            restoreCompactActions();
            document.getElementById("yominexus-menu-popup")?.close();
            mountMenu();
        });
        addEventListener("hashchange", () => {
            blockedMenuWidth = null;
            document.getElementById("yominexus-menu-popup")?.close();
            update();
        });
        update();
    }
    if (document.readyState === "loading") {
        addEventListener("DOMContentLoaded", start, {once: true});
    } else {
        start();
    }
})();

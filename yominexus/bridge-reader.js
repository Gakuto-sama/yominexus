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

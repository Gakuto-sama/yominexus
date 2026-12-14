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

    /* include reader */

    /* include webtoon */


    /* include requests */

    /* include search */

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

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

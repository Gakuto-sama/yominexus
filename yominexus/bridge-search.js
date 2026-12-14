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

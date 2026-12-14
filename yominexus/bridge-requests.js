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

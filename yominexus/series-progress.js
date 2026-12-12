/* Update only saved progress: keep chapter selections and validation forms intact. */
(() => {
    const root = document.querySelector('[data-series-progress]');
    if (!root) return;
    const requestId = Number(root.dataset.seriesProgress);
    const count = root.querySelector('[data-series-count]');
    const bar = root.querySelector('progress');
    const status = root.querySelector('[data-series-status]');
    const freshness = root.querySelector('[data-series-freshness]');
    const actions = document.querySelectorAll('[data-series-active-action]');
    let timer, controller, busy = false, stopped = false;
    async function update() {
        clearTimeout(timer);
        if (stopped || busy) return;
        if (document.hidden) { timer = setTimeout(update, 15000); return; }
        busy = true;
        controller = new AbortController();
        const deadline = setTimeout(() => controller.abort(), 8000);
        try {
            const response = await fetch('/admin/series-progress?request_id=' + requestId,
                {credentials: 'same-origin', cache: 'no-store', signal: controller.signal});
            if (!response.ok || !(response.headers.get('content-type') || '').includes('application/json')) {
                throw new Error('progress unavailable');
            }
            const data = await response.json();
            if (data.requestId !== requestId || !Number.isSafeInteger(data.downloaded) || !Number.isSafeInteger(data.total)
                || data.downloaded < 0 || data.total < data.downloaded || typeof data.status !== 'string') {
                throw new Error('invalid progress');
            }
            if (stopped) return;
            count.textContent = `${data.downloaded} / ${data.total} chapitres téléchargés dans les demandes`;
            bar.max = Math.max(1, data.total); bar.value = data.downloaded;
            status.textContent = data.status;
            freshness.textContent = data.checked ? `Vérifié le ${data.checked} UTC · actualisation automatique` : 'Progression en attente de vérification.';
            for (const form of actions) {
                const action = form.dataset.seriesActiveAction;
                form.hidden = action === 'seriesResume' ? !data.paused : !data.active || data.paused;
            }
        } catch (_) {
            if (!stopped) freshness.textContent = 'Actualisation indisponible · dernier état conservé. Réessayez ou reconnectez-vous.';
        } finally {
            clearTimeout(deadline);
            busy = false;
            if (!stopped) timer = setTimeout(update, 15000);
        }
    }
    document.addEventListener('visibilitychange', update);
    window.addEventListener('pagehide', () => { stopped = true; clearTimeout(timer); controller?.abort(); });
    update();
})();

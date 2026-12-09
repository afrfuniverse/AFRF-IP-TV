(() => {
    if (window.afrfLiveBridgeInstalled) return;
    window.afrfLiveBridgeInstalled = true;
    let port;
    let selected;
    let lastPlayed;
    let previousPlayed;
    let browserPlayback = false;

    const cardFor = id => Array.from(
        document.querySelectorAll('#channel-list .channel-card[data-channel-id]')
    ).find(card => card.dataset.channelId === String(id));

    function select(card) {
        const id = Number(card.dataset.channelId);
        if (!port || !Number.isSafeInteger(id) || id < 1) return false;
        selected = card.dataset.channelId;
        if (typeof window.destroyPlayer === 'function') window.destroyPlayer();
        port.postMessage(JSON.stringify({
            id,
            name: card.querySelector('strong')?.textContent?.trim() || 'Live TV',
            locale: document.documentElement.lang || 'en'
        }));
        return true;
    }

    document.addEventListener('click', event => {
        if (browserPlayback) return;
        const card = event.target.closest?.('#channel-list .channel-card[data-channel-id]');
        if (!card || !select(card)) return;
        event.preventDefault();
        event.stopImmediatePropagation();
    }, true);

    window.addEventListener('message', event => {
        if (event.data !== 'AFRF live TV' || event.ports.length !== 1 || port) return;
        port = event.ports[0];
        port.onmessage = ({ data }) => {
            if (data === 'played') {
                if (selected !== lastPlayed) {
                    previousPlayed = lastPlayed;
                    lastPlayed = selected;
                }
                return;
            }
            if (data === 'last') {
                const earlier = cardFor(previousPlayed);
                if (earlier && select(earlier)) earlier.focus();
                return;
            }
            const current = cardFor(selected);
            if (!current) return;
            if (data === 'previous' || data === 'next') {
                const neighbor = data === 'previous'
                    ? current.previousElementSibling : current.nextElementSibling;
                if (neighbor?.matches('.channel-card') && select(neighbor)) {
                    neighbor.focus({ preventScroll: true });
                    neighbor.scrollIntoView({ block: 'nearest' });
                }
                return;
            }
            if (data === 'focus' || data === 'browser') {
                current.focus({ preventScroll: true });
                if (data === 'browser') {
                    browserPlayback = true;
                    try { current.click(); }
                    finally { browserPlayback = false; }
                }
            }
        };
        port.postMessage('ready');
    });
})();

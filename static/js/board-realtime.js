(() => {
  'use strict';

  const container = document.getElementById('match-state');
  if (!container) {
    return;
  }

  const stateUrl = container.dataset.stateUrl;
  let socket = null;
  let reconnectTimer = null;
  let reconnectDelay = 1000;
  let pollTimer = null;
  let refreshing = false;
  let refreshQueued = false;

  function since() {
    const input = document.getElementById('state-since');
    return input ? input.value : '';
  }

  function stopPolling() {
    if (pollTimer !== null) {
      window.clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  function startPolling() {
    if (pollTimer !== null) {
      return;
    }
    pollTimer = window.setInterval(() => refresh('poll'), 3000);
  }

  async function refresh(reason) {
    if (document.hidden) {
      return;
    }
    if (refreshing) {
      refreshQueued = true;
      return;
    }
    refreshing = true;
    try {
      const params = new URLSearchParams();
      const current = since();
      if (current) {
        params.set('since', current);
      }
      const url = params.size
        ? `${stateUrl}?${params.toString()}`
        : stateUrl;
      const response = await fetch(url, {
        credentials: 'same-origin',
        headers: {'X-Requested-With': 'fetch'},
      });
      if (response.status === 204) {
        if (socket && socket.readyState === WebSocket.OPEN) {
          stopPolling();
        }
        return;
      }
      if (!response.ok) {
        throw new Error(`State request failed with ${response.status}`);
      }
      const html = await response.text();
      container.innerHTML = html;
      const state = container.querySelector('.match-state');
      if (state && state.dataset.version) {
        container.dataset.version = state.dataset.version;
      }
      if (socket && socket.readyState === WebSocket.OPEN) {
        stopPolling();
      }
      container.dispatchEvent(new CustomEvent('match:updated', {
        bubbles: true,
        detail: {target: container, reason: reason},
      }));
    } catch (error) {
      startPolling();
    } finally {
      refreshing = false;
      if (refreshQueued) {
        refreshQueued = false;
        refresh('queued');
      }
    }
  }

  function connect() {
    if (!window.WebSocket) {
      startPolling();
      return;
    }
    if (socket &&
        (socket.readyState === WebSocket.OPEN ||
         socket.readyState === WebSocket.CONNECTING)) {
      return;
    }
    const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws';
    try {
      socket = new WebSocket(
        `${scheme}://${window.location.host}/ws/g/` +
        `${container.dataset.guildId}/matches/${container.dataset.matchId}/`,
      );
    } catch (error) {
      startPolling();
      return;
    }

    socket.addEventListener('open', () => {
      reconnectDelay = 1000;
      stopPolling();
      refresh('socket-open');
    });

    socket.addEventListener('message', (event) => {
      try {
        const update = JSON.parse(event.data);
        if (update.type === 'match.changed') {
          refresh('socket');
        }
      } catch (error) {
        // Ignore malformed socket messages; the socket remains the transport.
      }
    });

    socket.addEventListener('close', () => {
      startPolling();
      if (reconnectTimer) {
        return;
      }
      reconnectTimer = window.setTimeout(() => {
        reconnectTimer = null;
        reconnectDelay = Math.min(reconnectDelay * 2, 30000);
        connect();
      }, reconnectDelay);
    });

    socket.addEventListener('error', () => {
      startPolling();
      if (socket.readyState === WebSocket.OPEN ||
          socket.readyState === WebSocket.CONNECTING) {
        socket.close();
      }
    });
  }

  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) {
      refresh('visibility');
    }
  });

  connect();
})();

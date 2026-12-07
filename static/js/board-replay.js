(() => {
  'use strict';

  const controls = document.getElementById('replay-controls');
  const container = document.getElementById('match-state');
  const stepsNode = document.getElementById('replay-steps');
  if (!controls || !container || !stepsNode) {
    return;
  }

  const stateUrl = controls.dataset.stateUrl;
  const steps = JSON.parse(stepsNode.textContent || '[]');
  const positions = steps.map((step) => Number(step.position));
  const previous = document.getElementById('replay-prev');
  const next = document.getElementById('replay-next');
  const select = document.getElementById('replay-select');
  const play = document.getElementById('replay-play');
  const current = document.getElementById('replay-current');
  const speed = document.getElementById('replay-speed');

  let position = Number(controls.dataset.position);
  let timer = null;
  let playing = false;
  let token = 0;

  function indexOfPosition(value) {
    return positions.indexOf(value);
  }

  function updateControls() {
    const index = indexOfPosition(position);
    const prior = index > 0 ? positions[index - 1] : null;
    const following = index >= 0 && index + 1 < positions.length
      ? positions[index + 1] : null;
    if (previous) {
      previous.classList.toggle('disabled', prior === null);
      previous.setAttribute('href', prior === null ? '#' : `?position=${prior}`);
    }
    if (next) {
      next.classList.toggle('disabled', following === null);
      next.setAttribute('href',
        following === null ? '#' : `?position=${following}`);
    }
    if (select) {
      select.value = String(position);
    }
    if (current) {
      current.textContent = String(position);
    }
    if (play) {
      play.textContent = playing ? 'Pause' : 'Play';
      play.setAttribute('aria-pressed', playing ? 'true' : 'false');
    }
  }

  function stop() {
    if (timer !== null) {
      window.clearInterval(timer);
      timer = null;
    }
    playing = false;
    updateControls();
  }

  function start() {
    if (playing || play === null) {
      return;
    }
    const index = indexOfPosition(position);
    if (index < 0 || index + 1 >= positions.length) {
      return;
    }
    playing = true;
    schedule();
    updateControls();
  }

  function schedule() {
    if (timer !== null) {
      window.clearInterval(timer);
    }
    const rate = Math.max(1, Number(speed ? speed.value : 1));
    timer = window.setInterval(() => {
      const index = indexOfPosition(position);
      if (index < 0 || index + 1 >= positions.length) {
        stop();
        return;
      }
      load(positions[index + 1], false);
    }, 1200 / rate);
  }

  function replaceState(html, target) {
    container.innerHTML = html;
    position = target;
    const state = container.querySelector('.match-state');
    if (state && state.dataset.version) {
      container.dataset.version = state.dataset.version;
    }
    updateControls();
    container.dispatchEvent(new CustomEvent('match:updated', {
      bubbles: true,
      detail: {target: container, reason: 'replay'},
    }));
  }

  async function load(target, pause = true) {
    if (pause) {
      stop();
    }
    const request = ++token;
    const url = `${stateUrl}?position=${target}`;
    try {
      const response = await fetch(url, {
        credentials: 'same-origin',
        headers: {'X-Requested-With': 'fetch'},
      });
      if (request !== token) {
        return;
      }
      if (!response.ok) {
        window.location.href = url;
        return;
      }
      const html = await response.text();
      if (request !== token) {
        return;
      }
      replaceState(html, target);
      window.history.replaceState(null, '', `?position=${target}`);
    } catch (error) {
      stop();
      window.location.href = url;
    }
  }

  function onStepClick(event) {
    event.preventDefault();
    const href = event.currentTarget.getAttribute('href') || '';
    const target = Number(href.replace(/[^0-9]/g, ''));
    if (Number.isFinite(target) && target !== position) {
      load(target);
    }
  }

  if (previous) {
    previous.addEventListener('click', onStepClick);
  }
  if (next) {
    next.addEventListener('click', onStepClick);
  }
  if (select) {
    select.addEventListener('change', () => {
      const target = Number(select.value);
      if (Number.isFinite(target) && target !== position) {
        load(target);
      }
    });
  }
  if (play) {
    play.addEventListener('click', () => {
      if (playing) {
        stop();
      } else {
        const index = indexOfPosition(position);
        if (index < 0 || index + 1 >= positions.length) {
          load(positions[0]).then(start);
        } else {
          start();
        }
      }
    });
  }
  if (speed) {
    speed.addEventListener('change', () => {
      if (playing) {
        schedule();
      }
    });
  }

  updateControls();
})();

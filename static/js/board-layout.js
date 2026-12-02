(() => {
  'use strict';

  const wide = window.matchMedia('(min-width: 992px)');
  let boardObserver = null;
  let frame = null;
  let resizeTimer = null;

  function blocksIn(root) {
    return Array.from(root.querySelectorAll('[data-block]'));
  }

  function layout() {
    const root = document.querySelector('[data-board-layout]');
    if (!root) {
      return;
    }
    const board = root.querySelector('[data-board-column]');
    const side = root.querySelector('[data-side-column]');
    const flow = root.querySelector('[data-flow-column]');
    if (!side || !flow) {
      return;
    }

    // Reset every block into the flow, preserving the server order.
    const blocks = blocksIn(root);
    blocks.forEach((block) => flow.appendChild(block));

    if (!board || !wide.matches) {
      return;
    }
    const boardHeight = board.getBoundingClientRect().height;
    if (boardHeight <= 0) {
      return;
    }

    for (const block of blocks) {
      side.appendChild(block);
      if (side.getBoundingClientRect().height > boardHeight) {
        flow.insertBefore(block, flow.firstChild);
        break;
      }
    }
  }

  function schedule() {
    if (frame !== null) {
      return;
    }
    frame = window.requestAnimationFrame(() => {
      frame = null;
      layout();
    });
  }

  function onResize() {
    if (resizeTimer !== null) {
      window.clearTimeout(resizeTimer);
    }
    resizeTimer = window.setTimeout(schedule, 150);
  }

  function observeBoard() {
    if (!window.ResizeObserver) {
      return;
    }
    if (!boardObserver) {
      boardObserver = new ResizeObserver(schedule);
    }
    boardObserver.disconnect();
    const board = document.querySelector('[data-board-column]');
    if (board) {
      boardObserver.observe(board);
    }
  }

  document.addEventListener('match:updated', () => {
    observeBoard();
    schedule();
  });

  window.addEventListener('resize', onResize);

  function init() {
    observeBoard();
    schedule();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
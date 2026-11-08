(() => {
  'use strict';

  const MIN_ZOOM = 1;
  const MAX_ZOOM = 4;
  const ZOOM_STEP = 0.25;
  // Page zoom shrinks the CSS viewport, so track it through the device pixel ratio.
  const initialDevicePixelRatio = window.devicePixelRatio || 1;
  let browserZoom = 1;
  let selectedCellId = null;

  function matchState() {
    return document.getElementById('match-state');
  }

  function elementFor(target) {
    return target instanceof Element ? target : null;
  }

  function cellFor(target) {
    const element = elementFor(target);
    return element ? element.closest('.board-grid-cell') : null;
  }

  function canHover() {
    return window.matchMedia('(hover: hover)').matches;
  }

  function currentZoom() {
    const root = matchState();
    const raw = root
      ? Number.parseFloat(root.style.getPropertyValue('--board-zoom'))
      : Number.NaN;
    return Number.isFinite(raw) ? raw : MIN_ZOOM;
  }

  function clampZoom(value) {
    const stepped = Math.round(value / ZOOM_STEP) * ZOOM_STEP;
    return Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, Number(stepped.toFixed(2))));
  }

  function applyBoardScale() {
    const root = matchState();
    if (!root) {
      return;
    }
    const scale = currentZoom() * browserZoom;
    root.style.setProperty('--board-scale', String(Number(scale.toFixed(4))));
  }

  function syncBrowserZoom() {
    const ratio = (window.devicePixelRatio || 1) / initialDevicePixelRatio;
    browserZoom = Math.max(1, Number(ratio.toFixed(3)));
    applyBoardScale();
  }

  function refreshToolbar() {
    const zoom = currentZoom();
    document.querySelectorAll('[data-board-zoom-output]').forEach((output) => {
      output.textContent = `${Math.round(zoom * 100)}%`;
    });
    document.querySelectorAll('[data-board-zoom-out]').forEach((button) => {
      button.disabled = zoom <= MIN_ZOOM;
    });
    document.querySelectorAll('[data-board-zoom-in]').forEach((button) => {
      button.disabled = zoom >= MAX_ZOOM;
    });
  }

  function setZoom(value) {
    const root = matchState();
    if (!root) {
      return;
    }
    const zoom = clampZoom(value);
    root.style.setProperty('--board-zoom', String(zoom));
    root.dataset.boardZoom = String(zoom);
    refreshToolbar();
    applyBoardScale();
  }

  function findCell(cellId) {
    return Array.from(document.querySelectorAll('.board-grid-cell'))
      .find((cell) => cell.dataset.cellId === cellId) || null;
  }

  function detailText(cell) {
    const parts = [];
    if (cell.dataset.cellPosition) {
      parts.push(cell.dataset.cellPosition);
    }
    if (cell.dataset.cellKind) {
      parts.push(cell.dataset.cellKind.replace(/_/g, ' '));
    }
    if (cell.dataset.cellTokens) {
      parts.push(cell.dataset.cellTokens);
    }
    return parts.join(' | ');
  }

  function showDetail(cell) {
    const detail = document.querySelector('[data-board-detail]');
    if (!detail) {
      return;
    }
    const title = detail.querySelector('[data-board-detail-title]');
    const meta = detail.querySelector('[data-board-detail-meta]');
    if (title) {
      title.textContent = cell.dataset.cellLabel || '';
    }
    if (meta) {
      meta.textContent = detailText(cell);
      meta.hidden = !meta.textContent;
    }
    detail.hidden = false;
  }

  function hideDetail() {
    const detail = document.querySelector('[data-board-detail]');
    if (detail) {
      detail.hidden = true;
    }
  }

  function selectCell(cell) {
    selectedCellId = cell.dataset.cellId || null;
    document.querySelectorAll('.board-grid-cell.is-selected')
      .forEach((other) => {
        other.classList.remove('is-selected');
        other.setAttribute('aria-pressed', 'false');
      });
    cell.classList.add('is-selected');
    cell.setAttribute('aria-pressed', 'true');
    showDetail(cell);
  }

  function clearSelection() {
    selectedCellId = null;
    document.querySelectorAll('.board-grid-cell.is-selected')
      .forEach((cell) => {
        cell.classList.remove('is-selected');
        cell.setAttribute('aria-pressed', 'false');
      });
    hideDetail();
  }

  function prepareBoard() {
    document.querySelectorAll('[data-board-toolbar]').forEach((toolbar) => {
      toolbar.hidden = false;
    });
    refreshToolbar();
    applyBoardScale();
  }

  function restoreSelection() {
    if (!selectedCellId) {
      return;
    }
    const cell = findCell(selectedCellId);
    if (cell) {
      selectCell(cell);
    } else {
      clearSelection();
    }
  }

  document.addEventListener('click', (event) => {
    const target = elementFor(event.target);
    if (!target) {
      return;
    }
    if (target.closest('[data-board-zoom-in]')) {
      setZoom(currentZoom() + ZOOM_STEP);
      return;
    }
    if (target.closest('[data-board-zoom-out]')) {
      setZoom(currentZoom() - ZOOM_STEP);
      return;
    }
    if (target.closest('[data-board-zoom-reset]')) {
      setZoom(MIN_ZOOM);
      return;
    }
    const cell = cellFor(target);
    if (cell) {
      selectCell(cell);
    }
  });

  document.addEventListener('focusin', (event) => {
    const cell = cellFor(event.target);
    if (cell) {
      selectCell(cell);
    }
  });

  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      clearSelection();
      return;
    }
    if (event.key !== 'Enter' && event.key !== ' ') {
      return;
    }
    const cell = cellFor(event.target);
    if (cell) {
      event.preventDefault();
      selectCell(cell);
    }
  });

  document.addEventListener('pointerover', (event) => {
    if (!canHover() || selectedCellId) {
      return;
    }
    const cell = cellFor(event.target);
    const related = elementFor(event.relatedTarget);
    if (!cell || (related && related.closest('.board-grid-cell') === cell)) {
      return;
    }
    showDetail(cell);
  });

  document.addEventListener('pointerout', (event) => {
    if (!canHover() || selectedCellId) {
      return;
    }
    const cell = cellFor(event.target);
    const related = elementFor(event.relatedTarget);
    if (!cell || (related && related.closest('.board-grid-cell') === cell)) {
      return;
    }
    hideDetail();
  });

  document.addEventListener('htmx:afterSwap', (event) => {
    const target = event.detail ? event.detail.target : null;
    if (!target || target.id !== 'match-state') {
      return;
    }
    prepareBoard();
    restoreSelection();
  });

  window.addEventListener('resize', syncBrowserZoom);

  function init() {
    prepareBoard();
    syncBrowserZoom();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();

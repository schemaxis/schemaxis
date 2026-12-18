// Copyright (C) 2026 David L. F. Gaden.
// The Input divider keeps a separate editor share for each split direction.
import {h} from '../../lib/dom.mjs';

export const INPUT_LAYOUTS = {'editor': 'Editor only', 'side-by-side': 'Side by side', 'stacked': 'Stacked'};

const MIN_SHARE = 25;
const MAX_SHARE = 75;

/** Resize existing panes without changing what is displayed in either pane. */
export function createViewerSplit(panels, dock, onResize) {
  const shares = {'side-by-side': 50, stacked: 50};
  let layout;
  let drag = null;
  const divider = h('div', {class: 'wb-split-divider', role: 'separator', tabindex: '0',
    'aria-label': 'Resize editor and viewer', 'aria-valuemin': MIN_SHARE, 'aria-valuemax': MAX_SHARE,
    onPointerdown: startDrag, onPointermove: moveDrag, onLostpointercapture: endDrag, onKeydown: resizeFromKey});
  const element = h('div', {class: 'wb-content'}, panels, divider, dock);

  function setShare(share) {
    const value = Math.max(MIN_SHARE, Math.min(MAX_SHARE, share));
    shares[layout] = value;
    element.style.setProperty('--wb-editor-share', `${value / 100}fr`);
    element.style.setProperty('--wb-viewer-share', `${1 - value / 100}fr`);
    divider.setAttribute('aria-valuenow', Math.round(value));
    divider.setAttribute('aria-valuetext', `Editor ${Math.round(value)}%`);
    onResize();
  }

  function coordinate(event) {
    return layout === 'side-by-side' ? event.clientX : event.clientY;
  }

  function startDrag(event) {
    if (event.button !== 0) return;
    const size = layout === 'side-by-side' ? element.clientWidth : element.clientHeight;
    if (!size) return;
    divider.focus();
    divider.setPointerCapture(event.pointerId);
    drag = {id: event.pointerId, start: coordinate(event), share: shares[layout], size};
  }

  function moveDrag(event) {
    if (drag?.id === event.pointerId) setShare(drag.share + 100 * (coordinate(event) - drag.start) / drag.size);
  }

  function endDrag() {
    drag = null;
  }

  function resizeFromKey(event) {
    const [decrease, increase] = layout === 'side-by-side' ? ['ArrowLeft', 'ArrowRight'] : ['ArrowUp', 'ArrowDown'];
    const value = {[decrease]: shares[layout] - 5, [increase]: shares[layout] + 5, Home: MIN_SHARE, End: MAX_SHARE}[event.key];
    if (value === undefined) return;
    event.preventDefault();
    setShare(value);
  }

  function show(next) {
    if (next === layout) return;
    if (drag) {
      if (divider.hasPointerCapture(drag.id)) divider.releasePointerCapture(drag.id);
      endDrag();
    }
    layout = next;
    const split = layout !== 'editor';
    element.dataset.inputLayout = layout;
    divider.hidden = dock.hidden = !split;
    if (split) {
      divider.setAttribute('aria-orientation', layout === 'side-by-side' ? 'vertical' : 'horizontal');
      setShare(shares[layout]);
    }
  }

  return {element, show};
}

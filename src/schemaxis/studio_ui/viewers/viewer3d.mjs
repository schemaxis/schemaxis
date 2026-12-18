// Copyright (C) 2026 David L F Gaden
// 3D Viewer: native faces, edges and vertices with orbit / walk navigation,
// section plane, wireframe overlay, hover highlight and truthful picking.
//
//   const viewer = createViewer3d(container, {label});
//   viewer.load(geometryPayload | Promise);  viewer.on('pick', (ref) => ...);
//
// Pick payload: {type: 'face'|'edge'|'vertex', object, subelement, point: [x, y, z] (world),
//   revision, document?, label, objectLabel, source: 'pointer'|'keyboard'}
// spatial-selection payload: {kind: 'box', id: authored overlay ID}.

import {h} from '../lib/dom.mjs';
import {createEmitter, createFrame, readTokens, watchTheme} from './common.mjs';
import {blendCameras, createCamera, fitCamera, reframeCamera, rollCamera, setNavigation, viewCamera, viewParameters} from './camera.mjs';
import {elementPoint, ensureBvh, prepareGeometry} from './geometry.mjs';
import {
  describeElement, drawParameters, nextSection, objectBounds, PALETTE_TOKENS, paletteFromTokens, pickAt, PICK_RADIUS_PX, projectWorld, referenceFor,
  sectionPosition, toolbarState,
} from './viewer3d-scene.mjs';
import {createRenderer} from './viewer3d-gl.mjs';
import {buildToolbar, createGizmo} from './viewer3d-controls.mjs';
import {attachNavigation} from './viewer3d-input.mjs';
import {overlayBounds, pickOverlayBox, prepareOverlays, setBoxOpacity} from './spatial-overlay.mjs';

export function createViewer3d(container, options = {}) {
  const events = createEmitter();
  const frame = createFrame(container, {kind: 'viewer3d', label: options.label || '3D Viewer',
    emptyMessage: options.emptyMessage || 'No geometry loaded'});
  const canvas = h('canvas', {class: 'vw-canvas', tabindex: '0', 'aria-label': '3D view. Drag or arrow keys '
    + 'rotate, Alt-drag or comma/period rolls, Shift pans, wheel or plus/minus zooms, F fits, 0–6 snap views, P toggles perspective, '
    + '[ and ] step through elements, Enter references the selected element.'});
  const gizmo = createGizmo((name) => setView(name));
  const hint = h('div', {class: 'vw-hint'});
  frame.body.append(canvas, gizmo.element, hint);
  const statusLeft = h('span', {class: 'vw-status-main', role: 'status'}, 'No element selected');
  const statusRight = h('span', {class: 'vw-status-meta'});
  frame.status.append(statusLeft, statusRight);

  let renderer = null;
  let mesh = null;
  let overlayItems = [];
  let overlays = prepareOverlays([]);
  let overlaySelected = -1;
  const opacities = new Map();
  let pickMode = null;
  const selectedBox = () => overlays.boxes.get(overlays.ids[overlaySelected]);
  const coordinateFrame = () => mesh?.elements.length ? mesh : overlays.frame;
  const fitBounds = () => overlayBounds(mesh?.elements.length ? mesh : null, overlays);
  const hasContent = () => Boolean(mesh?.elements.length || overlays.lines.length || overlays.dots.length);
  let camera = createCamera();
  let section = {axis: -1, cut: 0, side: 1};
  let wireframe = false;
  let selected = -1;
  let selectedObject = null;
  let hovered = -1;
  let colours = null;
  let frameRequest = 0;
  let animation = null;
  let hoverPoint = null;
  let hoverRequest = 0;
  let loadToken = 0;
  let needsFit = true;

  const toolbar = buildToolbar({
    fit: () => fit(),
    action: viewAction,
    chooseBox: chooseBox,
    opacity: changeOpacity,
    view: (name) => setView(name),
    projection: (mode) => setProjection(mode),
    navigation: (mode) => setNavigationMode(mode),
    speed: (value) => {
      camera = {...camera, speed: value};
    },
    wireframe: (on) => setWireframe(on),
    sectionAxis: (axis) => setSection({axis}),
    sectionPosition: (cut) => setSection({cut}),
    flip: () => setSection({side: -section.side}),
  });
  frame.toolbar.append(...toolbar.element);

  try {
    renderer = createRenderer(canvas);
  } catch (error) {
    frame.setState('error', error.message);
  }

  // ---- rendering -------------------------------------------------------

  const aspect = () => canvas.clientWidth / Math.max(1, canvas.clientHeight);

  function readColours() {
    colours = paletteFromTokens(readTokens(frame.root, PALETTE_TOKENS));
  }

  function invalidate() {
    if (!frameRequest) {
      frameRequest = requestAnimationFrame(render);
    }
  }

  function render() {
    frameRequest = 0;
    if (animation) {
      const t = Math.min(1, (performance.now() - animation.start) / animation.duration);
      const eased = 1 - (1 - t) ** 3;
      camera = t >= 1 ? animation.to : blendCameras(animation.from, animation.to, eased);
      if (t >= 1) {
        animation = null;
      } else {
        invalidate();
      }
    }
    const view = drawParameters(camera, aspect());
    gizmo.update(view);
    if (!renderer || !colours) {
      return;
    }
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    renderer.draw({
      ...view,
      pointSize: 7 * dpr,
      axis: section.axis,
      cut: section.cut,
      side: section.side,
      selected,
      selectedObject: mesh?.objectRanges.get(selectedObject),
      hovered,
      wireframe,
      colours,
      overlaySelected,
    }, dpr);
  }

  function updateToolbar() {
    toolbar.update({...toolbarState(camera, section, hasContent() ? {...coordinateFrame(), bounds: fitBounds()} : null,
      wireframe, Boolean(renderer?.derivatives)), boxes: overlays.boxes, selectedBox: selectedBox(),
      hasSelection: Boolean(selectedBox() || selectedObject !== null || selected >= 0),
      hasContent: hasContent(), hasFaces: Boolean(mesh?.triangleCount)});
    hint.textContent = camera.navigation === 'walk'
      ? 'WASD move · Q/E down/up · Drag look · Shift-drag pan'
      : 'Drag rotate · Shift/right-drag pan · Wheel zoom · F fit';
    if (pickMode) hint.textContent = pickMode === 'pivot'
      ? 'Click a visible surface for the orbit centre · Esc cancels' : 'Click a Spatial box outline · Esc cancels';
    else if (mesh?.elements.length) hint.textContent += ' · Alt-drag roll · Click reference';
  }

  function animateTo(next) {
    const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (reduced || !mesh) {
      camera = next;
      animation = null;
    } else {
      animation = {from: camera, to: next, start: performance.now(), duration: 220};
    }
    invalidate();
  }

  // ---- picking ---------------------------------------------------------

  function viewAt(clientX, clientY) {
    const rect = canvas.getBoundingClientRect();
    const nx = (2 * (clientX - rect.left)) / rect.width - 1;
    const ny = 1 - (2 * (clientY - rect.top)) / rect.height;
    return {rect, nx, ny};
  }

  function hitAt(clientX, clientY, surfaceOnly = false) {
    if (!mesh || renderer?.lost) {
      return null;
    }
    const {rect, nx, ny} = viewAt(clientX, clientY);
    return pickAt(mesh, camera, section, nx, ny, rect.width / rect.height, rect.height, surfaceOnly);
  }

  const reference = (element, point, source) => referenceFor(mesh, element, point, source);
  const describe = describeElement;

  function emitPick(element, point, source) {
    selected = element.index;
    selectedObject = element.object;
    overlaySelected = -1;
    updateToolbar();
    statusLeft.textContent = describe(element);
    invalidate();
    events.emit('pick', reference(element, point, source));
  }

  function hoverAt(clientX, clientY) {
    if (pickMode) return;
    hoverPoint = [clientX, clientY];
    if (hoverRequest) {
      return;
    }
    hoverRequest = requestAnimationFrame(() => {
      hoverRequest = 0;
      if (pickMode) return;
      const [x, y] = hoverPoint;
      const hit = hitAt(x, y);
      const index = hit ? hit.element.index : -1;
      canvas.classList.toggle('vw-can-pick', index >= 0);
      if (index !== hovered) {
        hovered = index;
        statusLeft.textContent = hit ? describe(hit.element) : selectionLabel();
        events.emit('hover', hit ? reference(hit.element, hit.point, 'pointer') : null);
        invalidate();
      }
    });
  }

  // ---- input -----------------------------------------------------------

  const navigation = attachNavigation(canvas, {
    getCamera: () => camera,
    setCamera: (next) => {
      animation = null;
      camera = next;
    },
    invalidate,
    render,
    aspect,
    ndcAt: (x, y) => viewAt(x, y),
    click: clickAt,
    hover: hoverAt,
    leave: () => {
      if (hovered >= 0) {
        hovered = -1;
        statusLeft.textContent = selectionLabel();
        events.emit('hover', null);
        invalidate();
      }
    },
    fit: () => fit(),
    view: (name) => setView(name),
    toggleProjection: () => setProjection(camera.projection === 'perspective' ? 'orthographic' : 'perspective'),
    step: (direction) => stepSelection(direction),
    referenceSelected: () => referenceSelected(),
    clearSelection: () => {
      if (pickMode) {
        pickMode = null;
        statusLeft.textContent = 'Pick cancelled';
        updateToolbar();
        return;
      }
      select(null);
      events.emit('selection', null);
    },
  });

  function clickAt(x, y) {
    if (pickMode === 'box') {
      const {nx, ny, rect} = viewAt(x, y);
      const hit = pickOverlayBox(overlays, viewParameters(camera, rect.width / rect.height, nx, ny),
        section, rect.height, PICK_RADIUS_PX);
      if (hit) chooseBox(hit.id);
      else statusLeft.textContent = 'No Spatial box outline here. Pick again or press Escape.';
      return;
    }
    const hit = hitAt(x, y, pickMode === 'pivot');
    if (pickMode === 'pivot') {
      if (hit) {
        pickMode = null;
        animation = null;
        camera = {...camera, target: hit.localPoint};
        statusLeft.textContent = 'Orbit centre set on ' + describe(hit.element);
        updateToolbar();
        invalidate();
      } else statusLeft.textContent = 'No visible surface here. Pick again or press Escape.';
    } else if (hit) emitPick(hit.element, hit.point, 'pointer');
    else statusLeft.textContent = 'No native element at this point';
  }

  function chooseBox(id) {
    const box = overlays.boxes.get(id);
    if (!box) return;
    pickMode = null;
    overlaySelected = box.index;
    selected = -1;
    selectedObject = null;
    statusLeft.textContent = 'Spatial box: ' + box.label;
    updateToolbar();
    invalidate();
    events.emit('spatial-selection', {kind: 'box', id: box.id});
  }

  function changeOpacity(value) {
    const box = selectedBox();
    if (!box || !setBoxOpacity(overlays, box, value)) return;
    opacities.set(box.id, value);
    renderer?.updateBox(box);
    updateToolbar();
    invalidate();
  }

  function viewAction(action) {
    pickMode = null;
    if (action === 'box' || action === 'pivot') {
      pickMode = action;
      hovered = -1;
      statusLeft.textContent = action === 'pivot' ? 'Choose orbit centre on a visible surface' : 'Choose a Spatial box outline';
    } else if (action === 'fitSelected') {
      const bounds = selectedBox()?.bounds || objectBounds(mesh, selectedObject ?? mesh?.elements[selected]?.object);
      if (bounds) animateTo(fitCamera(camera, aspect(), bounds));
    } else if (action === 'resetPivot') {
      const bounds = fitBounds();
      if (bounds) {
        animation = null;
        camera = {...camera, target: bounds.minimum.map((v, i) => (v + bounds.maximum[i]) / 2)};
        statusLeft.textContent = 'Orbit centre reset to data centre';
      }
    } else if (action === 'rollLeft' || action === 'rollRight') {
      animation = null;
      camera = rollCamera(camera, (action === 'rollLeft' ? -1 : 1) * Math.PI / 12);
    }
    updateToolbar();
    invalidate();
    canvas.focus({preventScroll: true});
  }

  function stepSelection(direction) {
    if (!mesh?.elements.length) {
      return;
    }
    if (pickMode) return;
    overlaySelected = -1;
    selectedObject = null;
    const count = mesh.elements.length;
    selected = selected < 0 ? (direction > 0 ? 0 : count - 1) : (selected + direction + count) % count;
    statusLeft.textContent = `${describe(mesh.elements[selected])} — Enter to reference`;
    updateToolbar();
    events.emit('selection', reference(mesh.elements[selected], null, 'keyboard'));
    invalidate();
  }

  function referenceSelected() {
    if (pickMode) return;
    const element = mesh?.elements[selected];
    if (!element) {
      return;
    }
    const point = elementPoint(mesh, element, section.axis, section.cut, section.side);
    if (!point) {
      statusLeft.textContent = 'This element is fully clipped. Move or turn off the section plane.';
      return;
    }
    emitPick(element, point, 'keyboard');
  }

  canvas.addEventListener('webglcontextlost', (event) => {
    event.preventDefault();
    renderer?.contextLost();
    frame.setState('loading', 'Graphics context lost; waiting for recovery…');
  });
  canvas.addEventListener('webglcontextrestored', () => {
    renderer?.contextRestored();
    frame.setState(hasContent() ? 'ready' : 'empty');
    invalidate();
  });

  const resizeObserver = new ResizeObserver(() => resize());
  resizeObserver.observe(frame.body);
  const stopTheme = watchTheme(() => setTheme());

  // ---- public API ------------------------------------------------------

  function resize() {
    // A viewer may be assembled in a detached dialog before its theme is inherited.
    if (frame.root.isConnected) readColours();
    if (needsFit && hasContent() && canvas.clientWidth > 0 && canvas.clientHeight > 0) {
      needsFit = false;
      camera = fitCamera(camera, aspect(), fitBounds());
    }
    invalidate();
  }

  function fit() {
    if (hasContent()) animateTo(fitCamera(camera, aspect(), fitBounds()));
  }

  function setView(name) {
    animateTo(fitCamera(viewCamera(camera, name), aspect(), fitBounds()));
    canvas.focus({preventScroll: true});
  }

  function setProjection(mode) {
    camera = {...camera, projection: mode === 'perspective' ? 'perspective' : 'orthographic'};
    updateToolbar();
    invalidate();
  }

  function setNavigationMode(mode) {
    pickMode = null;
    navigation.clearKeys();
    camera = setNavigation(camera, mode === 'walk' ? 'walk' : 'orbit');
    updateToolbar();
    invalidate();
    canvas.focus({preventScroll: true});
  }

  function setWireframe(on) {
    wireframe = Boolean(on) && Boolean(renderer?.derivatives);
    updateToolbar();
    invalidate();
  }

  /** See nextSection() in viewer3d-scene.mjs for the accepted change fields. */
  function setSection(change) {
    section = nextSection(section, change, hasContent() ? {...coordinateFrame(), bounds: fitBounds()} : null);
    updateToolbar();
    invalidate();
  }

  function select(ref) {
    const element = ref && mesh?.elements.find((item) => item.object === ref.object && item.id === ref.subelement);
    selected = element ? element.index : -1;
    selectedObject = element?.object ?? null;
    overlaySelected = -1;
    updateToolbar();
    statusLeft.textContent = selectionLabel();
    invalidate();
    return Boolean(element);
  }

  function selectionLabel() {
    if (selectedBox()) return 'Spatial box: ' + selectedBox().label;
    const element = mesh?.elements[selected];
    if (element) return describe(element);
    return mesh?.objects.find(item => item.id === selectedObject)?.label || selectedObject || describe(null);
  }

  /** Highlight a named object without manufacturing a subelement pick. */
  function selectObject(id, {keepElement = false} = {}) {
    overlaySelected = -1;
    selectedObject = mesh?.objectRanges.has(id) ? id : null;
    if (!keepElement) {
      selected = -1;
      statusLeft.textContent = selectionLabel();
    }
    invalidate();
    updateToolbar();
    return Boolean(selectedObject);
  }

  function setTheme() {
    readColours();
    invalidate();
  }

  async function load(input, {keepFrame = false, preserveView, current = () => true} = {}) {
    const token = ++loadToken;
    if (!keepFrame) frame.setState('loading', 'Preparing geometry…');
    let prepared, preparedOverlays;
    try {
      const data = await input;
      // Let the loading state paint before a potentially long synchronous preparation.
      await new Promise((resolve) => requestAnimationFrame(() => setTimeout(resolve)));
      if (token !== loadToken || !current()) {
        return null;
      }
      prepared = prepareGeometry(data);
      preparedOverlays = prepareOverlays(overlayItems, prepared.elements.length ? prepared : null, opacities);
    } catch (error) {
      if (token === loadToken && current() && !keepFrame) {
        showError(error?.message || String(error));
      }
      if (token === loadToken && current() && keepFrame) throw error;
      return null;
    }
    if (token !== loadToken || !current()) {
      return null;
    }
    const sameDocument = mesh && mesh.document === prepared.document && mesh.objects.length > 0;
    const resetView = preserveView === undefined ? !sameDocument : !preserveView;
    if (mesh && preserveView) {
      camera = reframeCamera(camera, mesh, prepared);
      if (animation) animation = {...animation, from: reframeCamera(animation.from, mesh, prepared),
        to: reframeCamera(animation.to, mesh, prepared)};
      if (section.axis >= 0) section = nextSection(section, {position: sectionPosition(mesh, section)}, prepared);
    }
    pickMode = null;
    mesh = prepared;
    selected = -1;
    selectedObject = null;
    hovered = -1;
    renderer?.upload(mesh);
    overlays = preparedOverlays;
    renderer?.uploadOverlays(overlays);
    if (resetView) {
      needsFit = true;
      animation = null;
      camera = {...camera, yaw: createCamera().yaw, pitch: createCamera().pitch, roll: 0};
      section = {...section, axis: -1};
    }
    if (renderer) {
      frame.setState(hasContent() ? 'ready' : 'empty', hasContent() ? '' : 'Geometry has no elements');
    }
    statusLeft.textContent = 'No element selected';
    statusRight.textContent = `${mesh.triangleCount.toLocaleString('en-CA')} triangles · `
      + `${mesh.edges.length.toLocaleString('en-CA')} edges · ${mesh.vertices.length.toLocaleString('en-CA')} vertices`
      + ` · rev ${mesh.revision}`;
    readColours();
    resize();
    updateToolbar();
    setTimeout(() => token === loadToken && ensureBvh(mesh), 50);
    const summary = {revision: mesh.revision, triangles: mesh.triangleCount, edges: mesh.edges.length,
      vertices: mesh.vertices.length, objects: mesh.objects.length};
    events.emit('load', summary);
    return summary;
  }

  function clear() {
    loadToken++;
    mesh = null;
    pickMode = null;
    animation = null;
    opacities.clear();
    selected = -1;
    selectedObject = null;
    hovered = -1;
    renderer?.upload(null);
    overlayItems = [];
    overlays = prepareOverlays([]);
    overlaySelected = -1;
    renderer?.uploadOverlays(null);
    statusLeft.textContent = 'No element selected';
    statusRight.textContent = '';
    updateToolbar();
    frame.setState(renderer ? 'empty' : 'error', renderer ? '' : 'WebGL is unavailable in this browser.');
    invalidate();
  }

  /** Replace display-only primitives in model coordinates, without native references. */
  function setOverlays(items, {selected: identity = overlays.ids[overlaySelected], fit: refit = false} = {}) {
    const hadContent = hasContent();
    const prepared = prepareOverlays(items, mesh?.elements.length ? mesh : null, opacities);
    for (const id of opacities.keys()) if (!prepared.boxes.has(id)) opacities.delete(id);
    const changedFrame = prepared.frame.radius !== overlays.frame.radius
      || prepared.frame.centre.some((n, i) => n !== overlays.frame.centre[i]);
    overlayItems = structuredClone(items);
    overlays = prepared;
    overlaySelected = overlays.ids.indexOf(identity);
    if (pickMode === 'box' && !overlays.boxes.size) pickMode = null;
    renderer?.uploadOverlays(overlays);
    if (!mesh?.elements.length) {
      if (changedFrame || !hadContent) { section = {...section, axis: -1}; needsFit = true; animation = null; }
      statusLeft.textContent = identity ? `Spatial selection: ${identity}` : 'Select a spatial entry in the list';
      statusRight.textContent = `${overlays.ids.length} overlays`;
    }
    if (refit) needsFit = true;
    if (renderer && !renderer.lost) frame.setState(hasContent() ? 'ready' : 'empty');
    resize(); updateToolbar(); invalidate();
  }

  function showError(message) {
    frame.setState('error', message);
    events.emit('error', {message});
  }

  function destroy() {
    loadToken++;
    cancelAnimationFrame(frameRequest);
    cancelAnimationFrame(hoverRequest);
    navigation.detach();
    resizeObserver.disconnect();
    stopTheme();
    renderer?.destroy();
    frame.root.remove();
    events.clear();
  }

  /** Client (CSS pixel) position of a world point, or null when off-view. */
  function projectToClient(worldPoint) {
    const rect = canvas.getBoundingClientRect();
    const projected = hasContent() && projectWorld(coordinateFrame(), camera, worldPoint, rect.width / rect.height);
    if (!projected) {
      return null;
    }
    return {
      x: rect.left + ((projected.nx + 1) / 2) * rect.width,
      y: rect.top + ((1 - projected.ny) / 2) * rect.height,
    };
  }

  readColours();
  updateToolbar();
  invalidate();

  return {
    element: frame.root,
    canvas,
    load,
    clear,
    resize,
    destroy,
    showError,
    setLoading: (message) => frame.setState('loading', message),
    on: events.on,
    fit,
    setView,
    setProjection,
    setNavigation: setNavigationMode,
    setWireframe,
    setSection,
    setOverlays,
    getSection: () => ({...section, position: sectionPosition(hasContent() ? {...coordinateFrame(), bounds: fitBounds()} : null, section)}),
    select,
    selectObject,
    getSelection: () => (mesh?.elements[selected] ? reference(mesh.elements[selected], null, 'selection') : null),
    setTheme,
    getCamera: () => ({...camera}),
    setCamera: (next) => {
      camera = {...camera, ...next};
      updateToolbar();
      invalidate();
    },
    pickAt: (clientX, clientY) => {
      const hit = hitAt(clientX, clientY);
      return hit ? reference(hit.element, hit.point, 'pointer') : null;
    },
    projectToClient,
    /** Render synchronously and count drawn pixels (diagnostics / tests). */
    coveredPixels: () => {
      render();
      return renderer ? renderer.coveredPixels() : 0;
    },
    get mesh() {
      return mesh;
    },
  };
}

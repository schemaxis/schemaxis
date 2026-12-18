// Copyright (C) 2026 David L. F. Gaden.
// Dependency-free browser harness for Studio on the core: starts the real Studio
// server, launches headless Chromium and drives it over the DevTools protocol.

import {spawn} from 'node:child_process';
import {existsSync} from 'node:fs';
import {mkdir, mkdtemp, rm, writeFile} from 'node:fs/promises';
import {homedir, tmpdir} from 'node:os';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';

export const REPOSITORY = fileURLToPath(new URL('../..', import.meta.url));
export const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const SCALE = Math.max(1, Number(process.env.STUDIO_TEST_TIMEOUT_SCALE) || 1);
const CDP_TIMEOUT = 60000 * SCALE;

function waitForLine(stream, pattern, timeout = 30000 * SCALE) {
  let output = '';
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(`Timed out waiting for ${pattern}: ${output}`)), timeout);
    stream.on('data', (data) => {
      output += data;
      const match = output.match(pattern);
      if (match) {
        clearTimeout(timer);
        resolve(match[1]);
      }
    });
    stream.on('end', () => {
      clearTimeout(timer);
      reject(new Error(`Stream ended before ${pattern}: ${output}`));
    });
  });
}

async function createBrowserProfile(prefix) {
  // Snap Chromium has a private /tmp and cannot read arbitrary hidden home
  // directories. Its common directory is accessible to other browsers too.
  const snapCommon = join(homedir(), 'snap', 'chromium', 'common');
  const root = existsSync(snapCommon) ? join(snapCommon, 'schemaxis-test-profiles') : tmpdir();
  await mkdir(root, {recursive: true});
  return mkdtemp(join(root, prefix));
}

function ended(child) {
  return !child || child.exitCode !== null || child.signalCode !== null;
}

/** Ask a child to end and wait for it, at most `timeout` milliseconds. */
export async function stopChild(child, timeout = 5000) {
  if (ended(child)) return;
  await new Promise((resolve) => {
    const timer = setTimeout(done, timeout);
    function done() {
      clearTimeout(timer);
      child.removeListener('exit', done);
      resolve();
    }
    child.once('exit', done);
    try { child.kill('SIGTERM'); } catch { done(); }
  });
}

/** The interpreter and environment Studio is started with, from the source tree. */
export const PYTHON = process.env.STUDIO_PYTHON || 'python3';
export const ENVIRONMENT = {...process.env, PYTHONPATH: [join(REPOSITORY, 'src'), join(REPOSITORY, 'core', 'src')].join(':')};

/** Start Studio from the source interpreter, or from the supplied installed entry point. */
export async function startStudio({executable, cwd = REPOSITORY, env = ENVIRONMENT} = {}) {
  const options = ['--preview', '--no-browser'];
  const args = executable ? options : ['-B', '-m', 'schemaxis_studio', ...options];
  const server = spawn(executable || PYTHON, args, {
    cwd,
    env,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  const errors = [];
  server.stderr.on('data', (data) => errors.push(String(data)));
  try {
    const url = await waitForLine(server.stdout, /Schemaxis Studio: (http:\/\/127\.0\.0\.1:\d+\/\S+\/)/);
    return {server, url, errors};
  } catch (error) {
    await stopChild(server);
    throw error;
  }
}

/** Launch headless Chromium. Returns a session with evaluate/wait/click/type/key/navigate/close. */
export async function launchBrowser({width = 1440, height = 960} = {}) {
  const handles = {};
  try {
    return await launchSession(width, height, handles);
  } catch (error) {
    await stopChild(handles.browser);
    if (handles.profile) await rm(handles.profile, {recursive: true, force: true});
    throw error;
  }
}

async function launchSession(width, height, handles) {
  const profile = handles.profile = await createBrowserProfile('schemaxis-studio-core-');
  const browser = handles.browser = spawn(process.env.CHROMIUM || 'chromium', ['--headless', '--no-sandbox',
    '--disable-dev-shm-usage', '--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--remote-debugging-port=0',
    '--remote-allow-origins=*', `--user-data-dir=${profile}`, `--window-size=${width},${height}`, '--no-first-run',
    '--no-default-browser-check', 'about:blank'], {stdio: ['ignore', 'ignore', 'pipe']});
  const endpoint = await waitForLine(browser.stderr, /DevTools listening on (ws:\/\/\S+)/);
  const origin = endpoint.replace(/^ws:/, 'http:').split('/devtools/')[0];
  const target = await (await fetch(`${origin}/json/new?about:blank`, {method: 'PUT'})).json();
  const socket = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    socket.onopen = resolve;
    socket.onerror = reject;
  });
  const exceptions = [];
  const pending = new Map();
  let sequence = 0;
  socket.onmessage = (event) => {
    const message = JSON.parse(event.data);
    if (message.id && pending.has(message.id)) {
      const task = pending.get(message.id);
      pending.delete(message.id);
      clearTimeout(task.timer);
      if (message.error) {
        task.reject(new Error(JSON.stringify(message.error)));
      } else {
        task.resolve(message.result);
      }
    } else if (message.method === 'Runtime.exceptionThrown') {
      exceptions.push(message.params.exceptionDetails);
    }
  };
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++sequence;
    const timer = setTimeout(() => {
      pending.delete(id);
      reject(new Error(`CDP timeout: ${method}`));
    }, CDP_TIMEOUT);
    pending.set(id, {resolve, reject, timer});
    socket.send(JSON.stringify({id, method, params}));
  });
  await send('Runtime.enable');
  await send('Page.enable');

  const session = {
    exceptions, send,
    async navigate(url) {
      await send('Page.navigate', {url});
      await session.wait('document.readyState === "complete"', `page ${url}`);
    },
    async evaluate(expression) {
      const result = await send('Runtime.evaluate', {expression, awaitPromise: true, returnByValue: true});
      if (result.exceptionDetails) {
        throw new Error(JSON.stringify(result.exceptionDetails));
      }
      return result.result.value;
    },
    async wait(expression, description, timeout = 20000) {
      const deadline = Date.now() + timeout * SCALE;
      while (Date.now() < deadline) {
        try {
          if (await session.evaluate(expression)) {
            return;
          }
        } catch (error) {
          let protocol;
          try { protocol = JSON.parse(error.message); } catch { throw error; }
          if (protocol?.code !== -32000) {
            throw error;
          }
        }
        await delay(80);
      }
      throw new Error(`Timed out: ${description}`);
    },
    async click(x, y, {clickCount = 1} = {}) {
      await send('Input.dispatchMouseEvent', {type: 'mouseMoved', x, y});
      for (let count = 1; count <= clickCount; count += 1) {
        await send('Input.dispatchMouseEvent', {type: 'mousePressed', x, y, button: 'left', clickCount: count});
        await send('Input.dispatchMouseEvent', {type: 'mouseReleased', x, y, button: 'left', clickCount: count});
      }
    },
    /** Click the centre of the first element an expression gives. */
    async clickElement(expression, description, options) {
      const box = await session.evaluate(`(() => { const e = ${expression};
        if (!e) return null; e.scrollIntoView({block: 'nearest'}); const r = e.getBoundingClientRect();
        const x = r.x + r.width / 2, y = r.y + r.height / 2, top = document.elementFromPoint(x, y);
        return [x, y, !top || e.contains(top) || e.ownerDocument !== document ? '' : top.outerHTML.slice(0, 120)]; })()`);
      if (!box) {
        throw new Error(`Nothing to click: ${description}`);
      }
      if (box[2]) {
        throw new Error(`Covered: ${description} lies under ${box[2]}`);
      }
      await session.click(box[0], box[1], options);
    },
    /** Click the first visible button whose text is `label`, inside `scope` (a selector). */
    async clickButton(label, scope = 'body') {
      await session.clickElement(`[...document.querySelector(${JSON.stringify(scope)}).querySelectorAll('button')]
        .find((b) => b.textContent.trim() === ${JSON.stringify(label)} && b.offsetParent !== null && !b.disabled)`,
      `button ${label} in ${scope}`);
    },
    async type(text) {
      await send('Input.insertText', {text});
    },
    async key(key, {modifiers = 0} = {}) {
      const codes = {Enter: 13, Escape: 27, Backspace: 8, Tab: 9, ArrowDown: 40, ArrowUp: 38, Delete: 46};
      const params = {key, code: key, modifiers, windowsVirtualKeyCode: codes[key] || key.toUpperCase().charCodeAt(0)};
      await send('Input.dispatchKeyEvent', {type: 'keyDown', ...params});
      await send('Input.dispatchKeyEvent', {type: 'keyUp', ...params});
    },
    async screenshot(path) {
      const shot = await send('Page.captureScreenshot', {format: 'png'});
      await writeFile(path, Buffer.from(shot.data, 'base64'));
    },
    async close() {
      try {
        await send('Browser.close');
      } catch {
        // The debugging connection may close before Chromium acknowledges it.
      }
      try {
        socket.close();
      } catch {
        // Already closed.
      }
      for (const task of pending.values()) {
        clearTimeout(task.timer);
        task.reject(new Error('Browser session closed'));
      }
      pending.clear();
      await delay(300);
      await stopChild(browser);
      await rm(profile, {recursive: true, force: true, maxRetries: 10, retryDelay: 100});
    },
  };
  return session;
}

// 用无头 Chromium（CDP，无 npm 依赖，Node 18+ 自带 WebSocket）从 mp4 均匀抽帧为 PNG。
// 用法:
//   node tools/extract_frames.mjs <video.mp4> <out_dir> [fps=24] [maxFrames=96] [size=720]
// 可用环境变量 CHROME_PATH 指定 Chrome/Chromium/Edge 可执行文件。
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';

const [, , videoPath, outDir, fpsArg, maxFramesArg, sizeArg] = process.argv;
if (!videoPath || !outDir) {
  console.error('usage: node extract_frames.mjs <video.mp4> <out_dir> [fps] [maxFrames] [size]');
  process.exit(2);
}
const fps = Number(fpsArg || 24);
const maxFrames = Number(maxFramesArg || 96);
const size = Number(sizeArg || 720);

function findChrome() {
  const candidates = [
    process.env.CHROME_PATH,
    'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
    'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
  ].filter(Boolean);
  for (const p of candidates) {
    if (fs.existsSync(p)) return p;
  }
  // 最后尝试 Playwright 缓存里的 Chromium
  const cache = path.join(os.homedir(), 'AppData', 'Local', 'ms-playwright');
  if (fs.existsSync(cache)) {
    for (const dir of fs.readdirSync(cache)) {
      if (!dir.startsWith('chromium-')) continue;
      for (const rel of ['chrome-win64\\chrome.exe', 'chrome-win\\chrome.exe', 'chrome-win\\headless_shell.exe']) {
        const p = path.join(cache, dir, rel);
        if (fs.existsSync(p)) return p;
      }
    }
  }
  throw new Error('找不到 Chrome/Chromium，请设置 CHROME_PATH');
}

const chrome = findChrome();
const port = 9333 + Math.floor(Math.random() * 200);
const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'xb-extract-'));
fs.mkdirSync(outDir, { recursive: true });

const proc = spawn(
  chrome,
  [
    '--headless=new',
    `--remote-debugging-port=${port}`,
    `--user-data-dir=${profile}`,
    '--no-first-run',
    '--no-default-browser-check',
    '--allow-file-access-from-files',
    '--autoplay-policy=no-user-gesture-required',
    '--mute-audio',
    'about:blank',
  ],
  { stdio: 'ignore' },
);

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function waitVersion() {
  for (let i = 0; i < 100; i++) {
    try {
      const r = await fetch(`http://127.0.0.1:${port}/json/version`);
      if (r.ok) return r.json();
    } catch {}
    await sleep(200);
  }
  throw new Error('chrome did not start');
}
await waitVersion();
const target = await (
  await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: 'PUT' })
).json();
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((res, rej) => {
  ws.onopen = res;
  ws.onerror = rej;
});
let id = 0;
const pending = new Map();
ws.onmessage = (ev) => {
  const msg = JSON.parse(ev.data);
  if (msg.id && pending.has(msg.id)) {
    pending.get(msg.id)(msg);
    pending.delete(msg.id);
  }
};
function send(method, params = {}) {
  return new Promise((res) => {
    const i = ++id;
    pending.set(i, res);
    ws.send(JSON.stringify({ id: i, method, params }));
  });
}
async function evalIn(expression) {
  const r = await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
  if (r.result?.exceptionDetails) throw new Error(JSON.stringify(r.result.exceptionDetails));
  return r.result?.result?.value;
}
const fileUrl = 'file:///' + path.resolve(videoPath).replace(/\\/g, '/');
await send('Page.navigate', { url: 'file:///C:/' });
await sleep(300);
const ready = await evalIn(`(async () => {
  const v = document.createElement('video');
  v.muted = true; v.playsInline = true; v.preload = 'auto';
  v.src = ${JSON.stringify(fileUrl)};
  document.body.appendChild(v);
  await new Promise((res, rej) => { v.onloadedmetadata = res; v.onerror = () => rej(new Error('video error ' + (v.error && v.error.code))); });
  return { duration: v.duration, w: v.videoWidth, h: v.videoHeight };
})()`);
console.log('video', JSON.stringify(ready));
const frames = Math.min(maxFrames, Math.round(ready.duration * fps));
for (let i = 0; i < frames; i++) {
  const t = i / fps;
  const dataUrl = await evalIn(`(async () => {
    const v = document.querySelector('video');
    await new Promise((res) => { v.onseeked = res; v.currentTime = ${t.toFixed(5)}; });
    await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
    const c = document.createElement('canvas'); c.width = ${size}; c.height = ${size};
    c.getContext('2d').drawImage(v, 0, 0, ${size}, ${size});
    return c.toDataURL('image/png');
  })()`);
  const b64 = dataUrl.split(',')[1];
  const name = 'frame_' + String(i).padStart(4, '0') + '.png';
  fs.writeFileSync(path.join(outDir, name), Buffer.from(b64, 'base64'));
}
console.log('wrote', frames, 'frames to', outDir);
ws.close();
proc.kill();

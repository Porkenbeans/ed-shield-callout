import { ShipScene } from './scene.js';
import { resolveShipProfile, SHIP_PROFILES } from './ship-models.js';
import { baseShipAsset, describeShipModel } from './ship-assets.js';
import { describeTravel, travelMode } from './travel-effects.js';
import { createActionQueue } from './action-queue.js';

const $ = id => document.getElementById(id);
let state = null;
let viewer = null;
let failed = false;
let eventSignature = null;
let toastTimer;
const format = (value, places = 1) => Number.isFinite(value)
  ? value.toLocaleString(undefined, { minimumFractionDigits: places, maximumFractionDigits: places }) : '—';
const compact = value => Number.isFinite(value) ? value.toLocaleString(undefined, { maximumFractionDigits: 0 }) : '—';
const eventClock = new Intl.DateTimeFormat(undefined, {
  hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
});

function toast(text, error = false) {
  clearTimeout(toastTimer);
  $('toast').textContent = text; $('toast').classList.toggle('error', error); $('toast').hidden = false;
  toastTimer = setTimeout(() => { $('toast').hidden = true; }, error ? 6500 : 3500);
}

const action = createActionQueue(async (name, value) => {
  try {
    const response = await fetch('api/action', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: name, value }), signal: AbortSignal.timeout(5000) });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || 'Action failed');
    await pollOnce();
  } catch (error) {
    toast(error.message || 'Could not reach the monitor.', true);
  }
});

function setText(id, value) { $(id).textContent = value; }
function setPressed(id, value) { $(id).setAttribute('aria-pressed', String(value)); }
function setSwitch(id, value) { $(id).setAttribute('aria-checked', String(value)); }

function renderRecharge(next, shield, offline) {
  const seconds = next.shield_eta_s;
  const full = shield >= 99.95;
  const timing = shield !== null && !offline && !full && Number.isFinite(seconds) && seconds > 0;
  const eta = $('recharge-eta');
  eta.classList.toggle('timing', timing);
  let text = '—';
  if (timing) {
    const hours = Math.floor(seconds / 3600);
    const pair = n => String(n).padStart(2, '0');
    text = `≈ ${hours ? hours + ':' : ''}${pair(Math.floor(seconds / 60) % 60)}:${pair(seconds % 60)}`;
  } else if (shield !== null) {
    text = offline ? 'Offline' : full ? 'Full' : next.shield_recharging ? 'Measuring…' : 'Paused';
  }
  if (eta.textContent !== text) eta.textContent = text;
}

function renderModelDetails(next) {
  const profile = resolveShipProfile(next.ship.code);
  const description = describeShipModel(profile, viewer?.modelStatus);
  setText('model-label', description.label);
  $('model-label').title = description.title;
  const kind = viewer?.modelStatus.source === 'blender-base-hull' ? 'base-hull prototype' : 'stylized hologram';
  $('ship-stage').setAttribute('aria-label', profile.matched
    ? `Interactive ${profile.name} ${kind}` : 'Interactive generic spacecraft hologram');
}

for (let i = 0; i < 25; i++) $('shield-meter').append(document.createElement('span'));
for (const kind of ['sys', 'eng', 'wep']) {
  for (let i = 0; i < 4; i++) $(`pips-${kind}`).append(document.createElement('i'));
}
for (const [code, profile] of Object.entries(SHIP_PROFILES).sort((a, b) => a[1].name.localeCompare(b[1].name))) {
  $('demo-ship').append(new Option(`${profile.name}${baseShipAsset(code) ? ' · base hull' : ''}`, code));
}

function renderTrace(samples, key, line, area) {
  // Missing readings and telemetry outages should leave a gap in the graph.
  const runs = [];
  let previous = null;
  for (const sample of samples) {
    if (!Number.isFinite(sample[key])) { previous = null; continue; }
    if (!previous || sample.time - previous.time >= 1.5) runs.push([]);
    runs.at(-1).push([sample.x, (54 - sample[key] * 0.5).toFixed(1)]);
    previous = sample;
  }
  const paths = runs.map(points => `M${points.join(' L')}${points.length === 1 ? 'h-1' : ''}`);
  line.setAttribute('d', paths.join(' '));
  if (area) {
    area.setAttribute('d', runs.map((points, i) =>
      `${paths[i]} L${points.at(-1)[0]},56 L${points[0][0]},56 Z`).join(' '));
  }
}

function renderHistory(history) {
  const end = history.at(-1)?.time;
  const samples = history.filter(sample => end - sample.time <= 60)
    .map(sample => ({ ...sample, x: (300 - (end - sample.time) * 5).toFixed(1) }));
  renderTrace(samples, 'shield', $('history-line'), $('history-area'));
  renderTrace(samples, 'hull', $('history-hull'));
  setText('history-caption', samples.length ? `${Math.round(end - samples[0].time)}s of samples` : 'Waiting for samples');
}

function eventElement(event) {
  const row = document.createElement('div'); row.className = `event-item ${['warning', 'recovery'].includes(event.kind) ? event.kind : 'info'}`;
  const dot = document.createElement('span'); dot.className = 'event-dot';
  const time = document.createElement('time');
  const date = new Date(event.time * 1000); time.dateTime = date.toISOString();
  time.textContent = eventClock.format(date);
  const text = document.createElement('p'); text.textContent = event.text;
  row.append(dot, time, text); return row;
}

function renderEvents(events) {
  const signature = events.map(event => event.id).join(',');
  if (signature === eventSignature) return;
  eventSignature = signature;
  setText('event-count', events.length);
  for (const [id, count] of [['recent-events', 2], ['full-event-list', 60]]) {
    const items = events.slice(0, count).map(eventElement);
    if (!items.length) {
      const empty = document.createElement('p'); empty.className = 'empty-state';
      empty.textContent = "Your ship's system events will appear here."; items.push(empty);
    }
    $(id).replaceChildren(...items);
  }
}

function render(next) {
  state = next;
  const valid = ['live', 'demo'].includes(next.mode) && Number.isFinite(next.shield_pct);
  const shield = valid ? next.shield_pct : null;
  const hull = valid ? next.hull_pct : null;
  const isDemo = next.requested_mode === 'demo';
  const offline = valid && (next.shield_online === false || shield <= 0.05);
  const critical = valid && (offline || shield <= 25);
  const demoBadge = next.mode === 'demo' ? 'DEMO FLIGHT' : next.mode === 'live' ? 'LIVE TELEMETRY'
    : next.mode === 'stale' ? 'SIGNAL LOST' : next.mode === 'unsupported' ? 'UNSUPPORTED BUILD'
    : next.mode === 'error' ? 'READER UNAVAILABLE' : 'STANDING BY';
  $('connection').className = `connection ${next.mode}`; setText('connection-text', demoBadge);
  $('demo-banner').hidden = !isDemo;
  $('live-button').classList.toggle('selected', !isDemo); setPressed('live-button', !isDemo);
  $('demo-button').classList.toggle('selected', isDemo); setPressed('demo-button', isDemo);

  setText('ship-name', next.ship.name); setText('ship-type', next.ship.type); setText('ship-ident', next.ship.ident);
  viewer?.update(next);
  renderModelDetails(next);
  if (next.demo_ship && $('demo-ship').value !== next.demo_ship) $('demo-ship').value = next.demo_ship;
  if (next.demo_travel && $('demo-travel').value !== next.demo_travel) $('demo-travel').value = next.demo_travel;
  const travel = travelMode(next);
  const travelLabel = describeTravel(travel);
  $('travel-indicator').hidden = !travelLabel;
  $('travel-indicator').dataset.mode = travel;
  if ($('travel-label').textContent !== travelLabel) setText('travel-label', travelLabel);
  const travelSource = next.travel?.source === 'demo' ? 'SIMULATED FLIGHT' : 'OFFICIAL FLIGHT STATE';
  if ($('travel-source').textContent !== travelSource) setText('travel-source', travelSource);
  const flags = valid ? next.flags : null;
  $('overheating-alert').toggleAttribute('hidden', flags?.overheating !== true);
  $('danger-alert').toggleAttribute('hidden', flags?.danger !== true);
  const vesselStatus = !valid ? 'STANDING BY' : offline ? 'SHIELDS OFFLINE' : flags?.docked ? 'DOCKED'
    : flags?.landed ? 'LANDED' : critical ? 'SHIELD WARNING' : travelLabel || 'SYSTEMS MONITORING';
  setText('vessel-status', vesselStatus); $('vessel-status').classList.toggle('danger', critical);
  setText('shield-pct', format(shield)); setText('hull-pct', format(hull));
  $('model-shield').replaceChildren(document.createTextNode(format(shield)), Object.assign(document.createElement('small'), { textContent: '%' }));
  $('model-hull').replaceChildren(document.createTextNode(format(hull)), Object.assign(document.createElement('small'), { textContent: '%' }));
  setText('shield-mj', compact(valid ? next.shield_mj : null)); setText('shield-max', compact(valid ? next.shield_max_mj : null));
  renderRecharge(next, shield, offline);
  setText('shield-status', !Number.isFinite(shield) ? 'WAITING' : offline ? 'OFFLINE' : critical ? 'CRITICAL' : 'ONLINE');
  $('shield-status').classList.toggle('warning', critical);
  document.querySelector('.shield-card').classList.toggle('critical', critical);
  [...$('shield-meter').children].forEach((segment, i) => {
    segment.classList.toggle('filled', Number.isFinite(shield) && shield > i * 4);
    segment.classList.toggle('partial', Number.isFinite(shield) && shield > i * 4 && shield < (i + 1) * 4);
  });
  if (Number.isFinite(shield)) $('shield-meter').setAttribute('aria-valuenow', shield.toFixed(1));
  else $('shield-meter').removeAttribute('aria-valuenow');
  const note = !Number.isFinite(shield) ? 'Awaiting a valid reading' : offline ? 'Shields offline · hull exposed'
    : critical ? 'Low shields · take evasive action' : shield >= 99.95 ? 'Shields fully restored' : 'Shield envelope active';
  $('shield-note').lastElementChild.textContent = note;
  setText('hull-status', !Number.isFinite(hull) ? 'WAITING' : hull <= 50 ? 'CRITICAL' : hull < 100 ? 'MONITORING' : 'NOMINAL');
  setText('hull-description', !Number.isFinite(hull) ? 'NO READING' : hull <= 25 ? 'SEVERE DAMAGE' : hull <= 50 ? 'DAMAGED' : hull < 100 ? 'STRUCTURE STABLE' : 'FULL INTEGRITY');
  document.querySelector('.hull-card').classList.toggle('critical', Number.isFinite(hull) && hull <= 50);
  $('hull-meter').firstElementChild.style.width = `${hull ?? 0}%`;
  if (Number.isFinite(hull)) $('hull-meter').setAttribute('aria-valuenow', hull.toFixed(1));
  else $('hull-meter').removeAttribute('aria-valuenow');
  $('stage-notice').hidden = valid;
  setText('stage-message', next.message);
  setText('fuel-main', format(valid ? next.fuel_main : null, 2));
  setText('fuel-reservoir', format(valid ? next.fuel_reservoir : null, 2));
  setText('fuel-capacity', compact(next.ship.fuel_capacity));
  const fuelPercent = valid && Number.isFinite(next.fuel_main) && next.ship.fuel_capacity > 0
    ? Math.min(100, next.fuel_main / next.ship.fuel_capacity * 100) : null;
  setText('fuel-percent', fuelPercent === null ? '—' : `${Math.round(fuelPercent)}%`);
  $('fuel-bar').style.width = `${fuelPercent ?? 0}%`;
  ['sys', 'eng', 'wep'].forEach((kind, index) => {
    const value = valid && next.pips ? next.pips[index] : null;
    setText(`pips-${kind}-value`, value === null ? '—' : format(value, Number.isInteger(value) ? 0 : 1));
    [...$(`pips-${kind}`).children].forEach((pip, i) => {
      pip.classList.toggle('filled', value !== null && value >= i + 1);
      pip.classList.toggle('half', value !== null && value > i && value < i + 1);
    });
  });
  for (const [id, flag] of [['flag-gear', 'gear'], ['flag-hardpoints', 'hardpoints'], ['flag-scoop', 'cargo_scoop']]) {
    setText(id, !flags ? '—' : flags[flag] ? 'DEPLOYED' : 'RETRACTED');
    $(id).classList.toggle('deployed', Boolean(flags?.[flag]));
  }
  setText('system-name', next.ship.system); setText('location-name', next.ship.location);
  setText('sample-info', valid ? `${isDemo ? 'SIMULATED' : 'LIVE'} · ${next.telemetry_hz} HZ` : demoBadge);
  renderHistory(next.history); renderEvents(next.events);
  setPressed('pin-button', next.always_on_top); setSwitch('topmost-toggle', next.always_on_top);
  $('pin-button').disabled = !next.native_window; $('topmost-toggle').disabled = !next.native_window;
  if (!next.native_window) $('pin-button').title = 'Available in the desktop window';
  setSwitch('voice-toggle', next.speech.enabled);
  setSwitch('travel-toggle', next.travel_effects !== false);
  setSwitch('ripple-toggle', next.shield_ripples !== false);
  setSwitch('transition-toggle', next.shield_transitions !== false);
  $('voice-toggle').disabled = !next.speech.available;
  const voiceStatus = !next.speech.available ? 'Voice assets not found; see README.' : next.speech.error
    || (next.speech.status === 'starting' ? 'Loading voice…' : next.speech.enabled ? `Voice ready${isDemo ? ' · automatic speech muted in demo' : ''}` : 'Voice is off · enable it here for live shield and hull callouts');
  setText('voice-status', voiceStatus); $('test-voice').disabled = next.speech.status !== 'ready';
  setText('app-version', next.version);
}

async function pollOnce() {
  const response = await fetch('api/state', { cache: 'no-store', signal: AbortSignal.timeout(3000) });
  if (!response.ok) throw new Error('Telemetry connection unavailable');
  const next = await response.json();
  failed = false; render(next);
}

function showDisconnected() {
  if (!failed) {
    failed = true;
    // Never keep a frozen percentage labelled LIVE when the backend is gone.
    if (state) render({ ...state, mode: 'stale', travel: { mode: 'unknown', source: 'unavailable' },
      message: 'Connection lost. Reconnecting…', shield_pct: null, hull_pct: null });
    $('connection').className = 'connection stale'; setText('connection-text', 'DISCONNECTED');
  }
}

async function poll() {
  try { await pollOnce(); } catch { showDisconnected(); }
  setTimeout(poll, document.hidden ? 1000 : 150);
}

function setPage(page) {
  const overview = page === 'overview';
  $('overview-page').hidden = !overview; $('events-page').hidden = overview;
  $('overview-tab').classList.toggle('active', overview); $('overview-tab').setAttribute('aria-selected', String(overview));
  $('events-tab').classList.toggle('active', !overview); $('events-tab').setAttribute('aria-selected', String(!overview));
  $('page-title').replaceChildren(document.createTextNode(overview ? 'Ship overview' : 'Flight events'), Object.assign(document.createElement('span'), { textContent: '.' }));
  setText('page-subtitle', overview ? 'A clear view of the systems keeping you in the stars.' : 'Shield warnings, recovery milestones, and connection changes.');
}

$('overview-tab').addEventListener('click', () => setPage('overview'));
$('events-tab').addEventListener('click', () => setPage('events'));
$('all-events').addEventListener('click', () => setPage('events'));
$('live-button').addEventListener('click', () => action('mode', 'live'));
$('demo-button').addEventListener('click', () => action('mode', 'demo'));
$('exit-demo').addEventListener('click', () => action('mode', 'live'));
$('demo-ship').addEventListener('change', event => action('demo_ship', event.target.value));
$('demo-travel').addEventListener('change', event => action('demo_travel', event.target.value));
$('pin-button').addEventListener('click', () => action('topmost', !state?.always_on_top));
$('topmost-toggle').addEventListener('click', () => action('topmost', !state?.always_on_top));
$('voice-toggle').addEventListener('click', () => action('voice', !state?.speech.enabled));
$('travel-toggle').addEventListener('click', () => action('travel_effects', state?.travel_effects === false));
$('ripple-toggle').addEventListener('click', () => action('shield_ripples', state?.shield_ripples === false));
$('transition-toggle').addEventListener('click', () => action('shield_transitions', state?.shield_transitions === false));
$('test-voice').addEventListener('click', () => action('test_voice'));
$('settings-button').addEventListener('click', () => $('settings-dialog').showModal());
$('close-settings').addEventListener('click', () => $('settings-dialog').close());
$('settings-dialog').addEventListener('click', event => {
  if (event.target === $('settings-dialog')) {
    const rect = event.target.getBoundingClientRect();
    if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) event.target.close();
  }
});
$('ship-stage').addEventListener('rotationchange', event => {
  $('rotate-button').classList.toggle('active', event.detail); setPressed('rotate-button', event.detail);
});
$('ship-stage').addEventListener('modelchange', () => { if (state) renderModelDetails(state); });
$('rotate-button').addEventListener('click', () => viewer?.setAutoRotate(!viewer.autoRotate));
$('wire-button').addEventListener('click', () => {
  if (!viewer) return;
  viewer.setWireframe(!viewer.wireframe); $('wire-button').classList.toggle('active', viewer.wireframe); setPressed('wire-button', viewer.wireframe);
});
$('reset-button').addEventListener('click', () => { viewer?.reset(); toast('Camera reset'); });

try {
  viewer = new ShipScene($('ship-stage'));
  viewer.update({ mode: 'waiting', shield_pct: null });
  viewer.setAutoRotate(viewer.autoRotate);
  window.shipMonitorView = { diagnostics: () => viewer.diagnostics() };
} catch (error) {
  console.error('3D renderer unavailable', error); $('scene-error').hidden = false;
  for (const id of ['rotate-button', 'wire-button', 'reset-button']) $(id).disabled = true;
}
window.addEventListener('beforeunload', () => viewer?.dispose());
poll();

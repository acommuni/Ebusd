/* Advanced event-driven hunt. Loaded after the main viewer script. */
/* global api, huntList, huntUnique, huntSave, huntSelectionStatus, huntRenderChips,
   huntChartReload, huntAddButton, huntAddFromView, xOpts, attachTimeZoom, Chart */

const haState = {
  active: false, busy: false, sessions: [], session: null, candidates: [],
  runs: [], params: null, lastAnalysis: null, chart: null, logRun: 0,
  compareSessions: [], compareCycles: [], compareCycleCache: new Map(),
  compareSelected: new Set(), compareMode: 'table', compareRelations: [],
  compareTableFormat: 'auto', compareResult: null, compareOffset: 0,
};

const HA_KINDS = {
  tap_open: 'Open tap',
  tap_open_second: 'Open second tap',
  tap_close: 'Close tap',
  heating_on: 'Heating on',
  heating_off: 'Heating off',
  setpoint: 'Temperature setpoint changed',
  note: 'Note / other event',
};

function haEsc(value) {
  return String(value ?? '').replace(/[&<>"']/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  })[c]);
}

function haNowValue() {
  const d = new Date(), p = n => String(n).padStart(2, '0');
  return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate()) +
    'T' + p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds());
}

function haMsg(text, error) {
  const el = document.getElementById('haMessage');
  if (!el) return;
  el.textContent = text || '';
  el.style.color = error ? '#c1121f' : '#16324f';
}

function haSessionId() {
  const el = document.getElementById('haSessions');
  return el && el.value ? parseInt(el.value) : 0;
}

function haTemplate() {
  return `
    <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
      <h3 style="margin:0;flex:1">🧪 Advanced event hunt</h3>
      <button type="button" onclick="haToggle(false)">✕ Close</button>
    </div>
    <p class="haHelp">Describe real actions at their actual time, note values seen on the boiler or Expert HD, dump measurements, then rank registers by temporal and value concordance. Scores are clues to validate, not automatic identification.</p>
    <div class="haGrid">
      <section class="haCard">
        <h4>1. Session</h4>
        <select id="haSessions" onchange="haLoadSession(haSessionId())"></select>
        <button type="button" onclick="haRefreshSessions()">↻</button>
        <div class="haRow"><input id="haNewSession" placeholder="New session name" maxlength="200">
        <button type="button" onclick="haCreateSession()">+ Create</button></div>
        <div id="haSessionInfo" class="haMuted"></div>
      </section>
      <section class="haCard">
        <h4>2. Real event</h4>
        <div class="haRow"><select id="haEventKind">${Object.entries(HA_KINDS).map(([k, v]) => `<option value="${k}">${v}</option>`).join('')}</select>
        <button type="button" onclick="document.getElementById('haEventTime').value=haNowValue()">Now</button></div>
        <input type="datetime-local" step="1" id="haEventTime">
        <input id="haEventDesc" placeholder="Description: kitchen tap, second bathroom tap..." maxlength="2000">
        <button type="button" onclick="haAddEvent()">+ Add event</button>
      </section>
      <section class="haCard">
        <h4>3. Observed value</h4>
        <div class="haRow"><input type="datetime-local" step="1" id="haObsTime">
        <button type="button" onclick="document.getElementById('haObsTime').value=haNowValue()">Now</button></div>
        <div class="haRow"><input id="haObsLabel" placeholder="Label: DHW temperature" maxlength="200">
        <input id="haObsSource" list="haSources" placeholder="Boiler display / Expert HD" maxlength="100"></div>
        <datalist id="haSources"><option value="Boiler display"><option value="Expert HD"><option value="Other"></datalist>
        <div class="haRow"><input id="haObsValue" placeholder="Value: 45 or on" maxlength="100">
        <input id="haObsUnit" placeholder="Unit" maxlength="30" size="6">
        <input id="haObsTol" type="number" min="0" step="any" placeholder="± tolerance" title="Numeric tolerance; empty = automatic (0.1% or 0.05)" size="9"></div>
        <button type="button" onclick="haAddObservation()">+ Add observation</button>
      </section>
      <section class="haCard">
        <h4>4. Dump</h4>
        <div class="haRow"><select id="haDumpScope" title="Registers read by the dump">
          <option value="hunt">Current Hunt list</option>
          <option value="csv">CSV registers</option>
          <option value="live">Live registers in audit ranges</option>
        </select>
        <input id="haDumpMinutes" type="number" min="1" max="1440" step="1" value="30" size="5" title="Duration in minutes"> min</div>
        <button type="button" id="haDumpStart" onclick="haStartDump()">▶ Start dump</button>
        <span class="haMuted">Reads the bus and writes new measurements after confirmation. Script dumps get their date and session link automatically.</span>
        <div class="haRow"><input type="datetime-local" step="1" id="haDumpDate" title="Manual dump date">
        <button type="button" onclick="document.getElementById('haDumpDate').value=haNowValue()">Now</button>
        <button type="button" id="haDumpDateAdd" onclick="haAddDumpDate()">+ Manual dump date</button></div>
        <div id="haRuns"></div><pre id="haDumpLog" class="haLog" style="display:none"></pre>
      </section>
      <section class="haCard haWide">
        <h4>5. Find concordant registers</h4>
        <div class="haRow haWrap">
          <label>Before <input id="haBefore" type="number" min="1" max="86400" value="60" size="5"> s</label>
          <label>After <input id="haAfter" type="number" min="1" max="86400" value="120" size="5"> s</label>
          <label>Observation ± <input id="haObsWindow" type="number" min="0" max="86400" value="120" size="5"> s</label>
          <label>Scope <select id="haScope"><option value="all">All registers</option><option value="hunt">Hunt list</option><option value="csv">CSV registers</option></select></label>
          <label>Min score <input id="haMinScore" type="number" min="0" max="100" value="20" size="4"></label>
          <button type="button" id="haAnalyzeBtn" onclick="haAnalyze()">🔎 Analyze</button>
        </div>
        <div class="haMuted">For each decoding, robust before/after medians are compared around every event. Repeated changes, opposite open/close directions and manual observations increase the score. Each candidate then states a potential measurement and an existing or draft CSV configuration; drafts are copied manually and never saved automatically.</div>
      </section>
      <section class="haCard haWide">
        <h4>6. Comparer les cycles de dumps</h4>
        <div class="haRow haWrap">
          <button type="button" id="haCompareReload" onclick="haRefreshCompareSessions()">↻ Charger les cycles</button>
          <label>Type <select id="haCompareType" onchange="haRefreshCompareSessions()">
            <option value="">Tous les types</option>
            <option value="full">full</option><option value="csv">csv</option>
            <option value="hunt">hunt</option><option value="alive">alive</option>
            <option value="errors">errors</option><option value="list">list</option>
            <option value="least">least</option><option value="reimport">reimport</option>
            <option value="get">get</option><option value="hunt_poll">hunt_poll</option>
            <option value="hunt_once">hunt_once</option>
          </select></label>
          <label>Mode <select id="haCompareMode" onchange="haCompareModeChange()">
            <option value="table">Tableau comparatif</option>
            <option value="relations">Relations entre paires (= / &lt;&gt;)</option>
          </select></label>
          <label>Portée <select id="haCompareScope"><option value="all">Tous les registres</option><option value="hunt">Liste Hunt</option><option value="csv">Registres CSV</option></select></label>
          <label>Décodage <select id="haCompareFormat">
            <option value="auto">Auto (1 ligne / registre)</option>
            <option value="all">Tous les décodages</option>
            <option value="dec">Valeur CSV principale</option>
            <option value="reply">Réponse brute</option>
            <option value="uch">uch</option><option value="uch_signed">uch signé</option><option value="bcd">bcd</option>
            <option value="uin_le">uin_le</option><option value="uin_le_div10">uin_le /10</option>
            <option value="sin_le">sin_le</option><option value="sin_le_div10">sin_le /10</option>
            <option value="uin_be">uin_be</option><option value="uin_be_div10">uin_be /10</option>
            <option value="uin3_le">uin3_le</option><option value="uin3_le_div10">uin3_le /10</option>
          </select></label>
          <label>Registre <input id="haCompareReg" placeholder="6847, 4b*" size="12"></label>
          <label><input type="checkbox" id="haCompareChanges" checked> Variations seulement</label>
          <button type="button" id="haCompareBtn" onclick="haCompareDumps(0)">Comparer</button>
        </div>
        <div class="haRow haWrap"><input id="haCompareFilter" placeholder="Filtrer les cycles par date, session, cycle ou type" size="35" oninput="haRenderCompareSessions()">
          <span id="haCompareSelected" class="haMuted"></span></div>
        <div id="haCompareSessions" class="haCompareSessions"></div>
        <div id="haRelationBuilder" style="display:none; margin:6px 0; padding:6px; border:1px solid #d8e0e8; background:#f7fafc">
          <div class="haRow haWrap">
            <select id="haRelationLeft" title="Premier cycle"></select>
            <select id="haRelationOp" title="Relation attendue"><option value="=">=</option><option value="&lt;&gt;">&lt;&gt;</option></select>
            <select id="haRelationRight" title="Second cycle"></select>
            <button type="button" onclick="haRelationAdd()">+ Ajouter la relation</button>
            <label><input type="checkbox" id="haRelationPassedOnly" checked> Toutes les relations vraies</label>
          </div>
          <div id="haRelationList" class="haRelationList"></div>
          <div class="haMuted">Exemple : A = B et A &lt;&gt; C. Le résultat est calculé registre par registre sur la dernière valeur du reply brut. Une valeur absente donne « non déterminé ». Par défaut, seules les lignes dont toutes les relations sont vraies sont affichées.</div>
        </div>
        <div class="haMuted">Tous les types de dumps sont acceptés. Choisissez 2 à 8 cycles, y compris plusieurs cycles d’une même session. Les cycles en cours ou incomplets sont signalés et restent sélectionnables ; une comparaison d’un cycle en cours peut évoluer. Une colonne est ajoutée par cycle, dans l’ordre chronologique. La dernière lecture est comparée ; les lectures multiples et les valeurs absentes sont signalées. Les anciens CSV doivent d’abord être liés avec reimport_sessions.py.</div>
        <div id="haCompareWarnings" class="haWarnings"></div>
        <div id="haCompareResults" class="haCompareResults"></div>
      </section>
    </div>
    <div id="haMessage" role="status"></div>
    <div id="haWarnings" class="haWarnings"></div>
    <div id="haTimeline"></div>
    <div id="haResults"></div>
    <div id="haChartWrap" class="haChartWrap" style="display:none">
      <div><b id="haChartTitle"></b><button type="button" onclick="haCloseChart()" style="float:right">✕</button></div>
      <div class="haChartCanvas"><canvas id="haChart"></canvas></div>
    </div>`;
}

function haToggle(force) {
  const box = document.getElementById('haBox');
  if (!box) return;
  haState.active = typeof force === 'boolean' ? force : !haState.active;
  if (haState.active && typeof vsToggle === 'function') vsToggle(false);
  box.style.display = haState.active ? 'block' : 'none';
  for (const id of ['chartBox', 'hsplit', 'detail']) {
    const el = document.getElementById(id);
    if (el) el.style.display = haState.active ? 'none' : '';
  }
  if (haState.active) {
    haRefreshSessions().catch(e => haMsg(e.message, true));
    haRefreshCompareSessions().catch(e => haMsg(e.message, true));
  } else {
    haCloseChart();
  }
}

function haViewChanged(v) {
  if (v !== 'hunt' && haState.active) haToggle(false);
}

async function haRefreshSessions(selected) {
  const r = await api({ view: 'ha_sessions' });
  haState.sessions = r.sessions || [];
  const el = document.getElementById('haSessions');
  if (!el) return;
  const wanted = selected || haSessionId() || (haState.sessions[0] && haState.sessions[0].id);
  el.innerHTML = haState.sessions.length ? haState.sessions.map(s =>
    `<option value="${s.id}">${haEsc(s.name)} (#${s.id}, ${s.n_events} events, ${s.n_observations} obs.)</option>`).join('')
    : '<option value="">No session</option>';
  if (wanted && haState.sessions.some(s => s.id === wanted)) el.value = String(wanted);
  await haLoadSession(haSessionId());
}

async function haCreateSession() {
  const input = document.getElementById('haNewSession');
  const name = input.value.trim();
  if (!name) return haMsg('Enter a session name.', true);
  if (haState.busy) return;
  haState.busy = true;
  try {
    const r = await api({ view: 'ha_session_new', name });
    input.value = '';
    await haRefreshSessions(r.session_id);
    haMsg('Session created.');
  } catch (e) { haMsg(e.message, true); }
  finally { haState.busy = false; }
}

async function haLoadSession(id) {
  if (!id) {
    haState.session = null; haState.candidates = []; haState.runs = [];
    for (const element of ['haSessionInfo', 'haTimeline', 'haResults', 'haRuns']) {
      const el = document.getElementById(element); if (el) el.innerHTML = '';
    }
    return;
  }
  try {
    const data = await api({ view: 'ha_session', session_id: id });
    haState.session = data.session;
    haState.candidates = data.candidates || [];
    haRenderSession(data);
    haRenderCandidates();
    await haRefreshRuns(false);
  } catch (e) { haMsg(e.message, true); }
}

function haRenderSession(data) {
  const s = data.session;
  document.getElementById('haSessionInfo').textContent =
    `#${s.id} · started ${s.started} · ${data.events.length} events · ${data.observations.length} observations`;
  const events = (data.events || []).map(e => `<tr><td>${haEsc(e.timestamp)}</td><td>${haEsc(HA_KINDS[e.kind] || e.kind)}</td><td class="haWrapCell">${haEsc(e.description)}</td><td><button type="button" onclick="haDeleteEvent(${e.id})">✕</button></td></tr>`).join('');
  const observations = (data.observations || []).map(o => `<tr><td>${haEsc(o.timestamp)}</td><td>${haEsc(o.label)}</td><td><b>${haEsc(o.value)} ${haEsc(o.unit)}</b></td><td>${haEsc(o.source)}</td><td>${haEsc(o.tolerance || 'auto')}</td><td><button type="button" onclick="haDeleteObservation(${o.id})">✕</button></td></tr>`).join('');
  document.getElementById('haTimeline').innerHTML = `
    <details open><summary><b>Timeline (${data.events.length + data.observations.length} entries)</b></summary>
    <div class="haGrid">
      <section class="haCard"><h4>Events</h4><table><thead><tr><th>Time</th><th>Type</th><th>Description</th><th></th></tr></thead><tbody>${events || '<tr><td colspan="4">No event</td></tr>'}</tbody></table></section>
      <section class="haCard"><h4>Manual observations</h4><table><thead><tr><th>Time</th><th>Label</th><th>Value</th><th>Source</th><th>±</th><th></th></tr></thead><tbody>${observations || '<tr><td colspan="6">No observation</td></tr>'}</tbody></table></section>
    </div></details>`;
}

async function haAddEvent() {
  const session_id = haSessionId();
  if (!session_id) return haMsg('Create or select a session first.', true);
  if (haState.busy) return;
  haState.busy = true;
  try {
    await api({ view: 'ha_event_add', session_id,
      kind: document.getElementById('haEventKind').value,
      timestamp: document.getElementById('haEventTime').value,
      description: document.getElementById('haEventDesc').value });
    document.getElementById('haEventDesc').value = '';
    await haLoadSession(session_id);
    haMsg('Event added.');
  } catch (e) { haMsg(e.message, true); }
  finally { haState.busy = false; }
}

async function haDeleteEvent(id) {
  if (!confirm('Delete this event? Measurements are kept.')) return;
  try {
    await api({ view: 'ha_event_delete', session_id: haSessionId(), id });
    await haLoadSession(haSessionId());
  } catch (e) { haMsg(e.message, true); }
}

async function haAddObservation() {
  const session_id = haSessionId();
  if (!session_id) return haMsg('Create or select a session first.', true);
  if (haState.busy) return;
  haState.busy = true;
  try {
    await api({ view: 'ha_observation_add', session_id,
      timestamp: document.getElementById('haObsTime').value,
      label: document.getElementById('haObsLabel').value,
      value: document.getElementById('haObsValue').value,
      unit: document.getElementById('haObsUnit').value,
      tolerance: document.getElementById('haObsTol').value || '0',
      source: document.getElementById('haObsSource').value });
    for (const id of ['haObsLabel', 'haObsValue', 'haObsUnit', 'haObsTol']) {
      document.getElementById(id).value = '';
    }
    await haLoadSession(session_id);
    haMsg('Observation added.');
  } catch (e) { haMsg(e.message, true); }
  finally { haState.busy = false; }
}

async function haDeleteObservation(id) {
  if (!confirm('Delete this observation? Measurements are kept.')) return;
  try {
    await api({ view: 'ha_observation_delete', session_id: haSessionId(), id });
    await haLoadSession(haSessionId());
  } catch (e) { haMsg(e.message, true); }
}

async function haStartDump() {
  const session_id = haSessionId();
  if (!session_id) return haMsg('Create or select a session first.', true);
  const scope = document.getElementById('haDumpScope').value;
  const minutes = document.getElementById('haDumpMinutes').value;
  const labels = { hunt: 'current Hunt list', csv: 'CSV registers', live: 'live registers in audit ranges' };
  if (!confirm(`Start a ${minutes}-minute dump of the ${labels[scope]}?\n\nThis reads the eBUS bus and inserts new measurements into the database.`)) return;
  const button = document.getElementById('haDumpStart');
  button.disabled = true;
  try {
    const r = await api({ view: 'ha_dump_start', session_id, scope, minutes, confirm: '1' });
    haMsg(`Dump #${r.run_id} started (PID ${r.pid}). Add events while it runs.`);
    await haRefreshRuns(true);
  } catch (e) { haMsg(e.message, true); }
  finally { button.disabled = false; }
}

async function haAddDumpDate() {
  const session_id = haSessionId();
  if (!session_id) return haMsg('Create or select a session first.', true);
  const dump_date = document.getElementById('haDumpDate').value;
  if (!dump_date) return haMsg('Enter the dump date first.', true);
  const button = document.getElementById('haDumpDateAdd');
  button.disabled = true;
  try {
    const r = await api({ view: 'ha_dump_date_manual', session_id, dump_date });
    haMsg(`Manual dump date added: ${r.dump_date}.`);
    await haRefreshRuns(false);
  } catch (e) { haMsg(e.message, true); }
  finally { button.disabled = false; }
}

async function haRefreshRuns(showLog) {
  const session_id = haSessionId();
  if (!session_id) return;
  try {
    const r = await api({ view: 'ha_dump_status', session_id });
    haState.runs = r.runs || [];
    haRenderRuns();
    const current = haState.runs.find(x => x.id === haState.logRun) || haState.runs[0];
    if (current && (showLog || haState.logRun)) await haShowLog(current.id, false);
  } catch (e) { haMsg(e.message, true); }
}

function haRenderRuns() {
  const el = document.getElementById('haRuns');
  if (!el) return;
  const rows = haState.runs.map(r => {
    const manual = r.scope === 'manual' || r.status === 'manual';
    const logButton = r.logfile ? `<button type="button" onclick="haShowLog(${r.id})">Log</button>` : '';
    const stopButton = r.controllable ? ` <button type="button" onclick="haStopDump(${r.id})">⏹ Stop</button>` : '';
    return `<tr><td>#${r.id}${r.dump_session_id ? `<br><span class="haMuted">${haEsc(r.dump_session_id)}</span>` : ''}</td>` +
      `<td>${haEsc(r.status)}${r.controllable ? ' ●' : ''}</td>` +
      `<td>${haEsc(r.scope)}${manual ? '' : ` / ${r.minutes} min`}</td>` +
      `<td>${haEsc(r.dump_date || (manual ? '' : r.started))}</td>` +
      `<td>${haEsc(r.date_source || (manual ? 'manual' : 'script'))}</td>` +
      `<td>${haEsc(manual ? '' : r.started)}</td><td>${logButton}${stopButton}</td></tr>`;
  }).join('');
  el.innerHTML = rows ? '<table><thead><tr><th>Run</th><th>Status</th><th>Scope</th><th>Dump date</th><th>Source</th><th>Started</th><th></th></tr></thead><tbody>' + rows + '</tbody></table>' : '';
}

async function haShowLog(id, render = true) {
  try {
    const r = await api({ view: 'ha_dump_log', run_id: id });
    haState.logRun = id;
    const el = document.getElementById('haDumpLog');
    el.style.display = 'block';
    el.textContent = r.log || '(empty log)';
    el.scrollTop = el.scrollHeight;
    if (render) haRenderRuns();
  } catch (e) { haMsg(e.message, true); }
}

async function haStopDump(id) {
  if (!confirm(`Stop dump #${id}? The current batch may be flushed by the dump's Ctrl+C handler.`)) return;
  try {
    await api({ view: 'ha_dump_stop', run_id: id, confirm: '1' });
    haMsg(`Dump #${id} stopped.`);
    await haRefreshRuns(true);
  } catch (e) { haMsg(e.message, true); }
}

function haParams() {
  return {
    before: document.getElementById('haBefore').value || '60',
    after: document.getElementById('haAfter').value || '120',
    obs_window: document.getElementById('haObsWindow').value || '120',
    scope: document.getElementById('haScope').value,
    min_score: document.getElementById('haMinScore').value || '20',
    limit: '50',
  };
}

async function haAnalyze() {
  const session_id = haSessionId();
  if (!session_id) return haMsg('Create or select a session first.', true);
  const button = document.getElementById('haAnalyzeBtn');
  button.disabled = true;
  haMsg('Scanning registers and decodings...');
  try {
    const params = haParams();
    const r = await api({ view: 'ha_analyze', session_id, ...params });
    haState.params = params;
    haState.lastAnalysis = r;
    haState.candidates = r.candidates || [];
    haRenderCandidates();
    document.getElementById('haWarnings').innerHTML = (r.warnings || []).map(w => `<div>⚠ ${haEsc(w)}</div>`).join('');
    haMsg(`${r.row_count} measurements, ${r.channel_count} channels, ${r.register_count} candidate register(s).`);
  } catch (e) { haMsg(e.message, true); }
  finally { button.disabled = false; }
}

function haIdentification(c) {
  const d = c.identification || {}, m = d.measurement || {}, cfg = d.configuration || {};
  const configText = cfg.csv_line || cfg.csv_field || '';
  const copyLabel = cfg.status === 'existing' ? '📋 Copy existing CSV row' :
    (cfg.csv_line ? '📋 Copy draft CSV' : '📋 Copy field');
  return `<div class="haIdentification">
    <section class="haIdCard"><h5>Register candidate</h5>
      <b>${haEsc(d.register || c.register)}</b> · ${haEsc(d.channel || c.col)}<br>
      <span class="haMuted">${haEsc(d.csv_id || c.csv_id || 'Undocumented register')}</span><br>
      <span class="haMuted">${haEsc(d.confidence || 'Heuristic candidate')}</span></section>
    <section class="haIdCard"><h5>Potential measurement</h5>
      <b>${haEsc(m.label || 'Unidentified measurement')}</b>${m.unit ? ' · ' + haEsc(m.unit) : ''}<br>
      <span>${haEsc(m.behavior || '')}</span><br>
      <span class="haMuted">${haEsc(m.basis || '')}</span><br>
      <span class="haMuted">${haEsc(m.confidence || '')}</span></section>
    <section class="haIdCard"><h5>CSV configuration</h5>
      <span class="haStatus ha-${haEsc(cfg.status || 'manual')}">${haEsc(cfg.status || 'manual')}</span>
      <b>${haEsc(cfg.summary || 'Manual determination required')}</b>
      ${configText ? `<pre class="haConfig">${haEsc(configText)}</pre><button type="button" onclick="haCopyCandidate('${c.register}','${c.col}')">${copyLabel}</button>` : ''}
      ${cfg.csv_line && cfg.csv_field ? `<div class="haMuted">Field block: <code>${haEsc(cfg.csv_field)}</code></div>` : ''}
      ${cfg.sample_reply ? `<div class="haMuted">Sample reply: <code>${haEsc(cfg.sample_reply)}</code></div>` : ''}
      <div class="haConfigWarning">${haEsc(cfg.warning || '')}</div>
      <div class="haMuted">${haEsc(cfg.confidence || '')}</div></section>
  </div>`;
}

function haEvidence(c) {
  const events = (c.evidence || []).map(e =>
    `<li><b>${haEsc(e.timestamp)} ${haEsc(HA_KINDS[e.kind] || e.kind)}</b>: ${haEsc(e.before)} → ${haEsc(e.after)} (Δ ${haEsc(e.delta)}), change at ${haEsc(e.post_ts)}${e.description ? '<br>' + haEsc(e.description) : ''}</li>`).join('');
  const observations = (c.observations || []).map(o =>
    `<li><b>${haEsc(o.timestamp)} ${haEsc(o.label)}</b>: observed ${haEsc(o.observed)} ${haEsc(o.unit)}, decoded ${haEsc(o.actual)} at ${haEsc(o.measurement_ts)}</li>`).join('');
  const alternatives = (c.alternatives || []).filter(a => a.col !== c.col).map(a =>
    `<span class="tag">${haEsc(a.col)}${a.field ? ' · ' + haEsc(a.field) : ''}: ${a.score}</span>`).join(' ');
  return `<details class="haEvidence"><summary>Evidence and equivalent decodings</summary>
    ${events ? '<b>Event changes</b><ul>' + events + '</ul>' : ''}
    ${observations ? '<b>Observation matches</b><ul>' + observations + '</ul>' : ''}
    ${alternatives ? '<b>Other channels for this register</b><br>' + alternatives : ''}
    </details>`;
}

function haRenderCandidates() {
  const el = document.getElementById('haResults');
  if (!el) return;
  if (!haState.candidates.length) {
    el.innerHTML = '<p class="haMuted">No saved candidate. Add events/observations and run the analysis.</p>';
    return;
  }
  el.innerHTML = '<h4>Candidate registers, measurements and configurations</h4><table class="haCandidates"><thead><tr><th>Score</th><th>Register</th><th>Potential measurement</th><th>Decoding</th><th>Events</th><th>Obs.</th><th>Status</th><th>Actions</th></tr></thead><tbody>' +
    haState.candidates.map(c => {
      const channel = c.col + (c.field ? ' · ' + c.field : '');
      const status = c.status || 'candidate';
      const measurement = (c.identification || {}).measurement || {};
      return `<tr><td><b>${c.score}</b></td><td><b>${haEsc(c.register)}</b></td><td class="haWrapCell"><b>${haEsc(measurement.label || 'Unidentified measurement')}</b><br><span class="haMuted">${haEsc(c.csv_id)}</span></td><td>${haEsc(channel)}${c.unit ? ' ' + haEsc(c.unit) : ''}</td><td>${c.event_hits}/${c.event_count}</td><td>${c.observation_hits}/${c.observation_count}</td><td><span class="haStatus ha-${haEsc(status)}">${haEsc(status)}</span></td><td class="haActions"><button type="button" onclick="haPlot('${c.register}','${c.col}')">📈 Plot</button>${huntAddButton(c.register, 'Hunt', 'haMessage')}<button type="button" onclick="haCandidateStatus('${c.register}','${c.col}','confirmed')">✓</button><button type="button" onclick="haCandidateStatus('${c.register}','${c.col}','rejected')">✗</button></td></tr><tr><td colspan="8">${haIdentification(c)}${haEvidence(c)}</td></tr>`;
    }).join('') + '</tbody></table>';
}

async function haCopyCandidate(reg, col) {
  const c = haState.candidates.find(x => x.register === reg && x.col === col);
  const cfg = c && (c.identification || {}).configuration;
  const text = cfg && (cfg.csv_line || cfg.csv_field);
  if (!text) return haMsg('No automatic CSV configuration is available for this candidate.', true);
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
    } else {
      const ta = document.createElement('textarea');
      ta.value = text; document.body.appendChild(ta); ta.select();
      const copied = document.execCommand('copy');
      document.body.removeChild(ta);
      if (!copied) throw new Error('Clipboard unavailable');
    }
    haMsg('CSV text copied. Validate it manually before using it; no file was changed.');
  } catch (e) { haMsg('Cannot copy CSV text: ' + e.message, true); }
}

async function haCandidateStatus(reg, col, status) {
  if (status !== 'candidate' && !confirm(`Mark ${reg} (${col}) as ${status}?`)) return;
  try {
    await api({ view: 'ha_candidate_status', session_id: haSessionId(), reg, col, status });
    const c = haState.candidates.find(x => x.register === reg && x.col === col);
    if (c) c.status = status;
    haRenderCandidates();
  } catch (e) { haMsg(e.message, true); }
}

async function haAddCandidate(reg) {
  return huntAddFromView(reg, null, null, 'haMessage');
}

async function haPlot(reg, col) {
  const session_id = haSessionId();
  if (!session_id) return;
  try {
    const candidate = haState.candidates.find(c => c.register === reg && c.col === col);
    const saved = candidate && candidate.analysis;
    const params = saved ? {
      before: saved.before, after: saved.after, obs_window: saved.obs_window,
      scope: saved.scope, min_score: saved.min_score, limit: saved.limit,
    } : (haState.params || haParams());
    const r = await api({ view: 'ha_series', session_id, reg, col, ...params });
    if (!r.points || !r.points.length) return haMsg('No numeric point for this channel in the analysis window.', true);
    const after = parseInt(params.after || '120') * 1000;
    const obsWindow = parseInt(params.obs_window || '120') * 1000;
    const points = r.points.map(p => ({ x: Date.parse(p.ts.slice(0, 19).replace(' ', 'T')), y: p.y, label: p.label, ts: p.ts }))
      .filter(p => isFinite(p.x) && isFinite(p.y));
    const events = [];
    for (const e of r.events || []) {
      const t = Date.parse(e.timestamp.slice(0, 19).replace(' ', 'T'));
      const p = points.find(p => p.x >= t && p.x <= t + after) ||
        points.filter(p => Math.abs(p.x - t) <= obsWindow).sort((a, b) => Math.abs(a.x - t) - Math.abs(b.x - t))[0];
      if (p) events.push({ x: p.x, y: p.y, event: e });
    }
    const observations = [];
    for (const o of r.observations || []) {
      const y = parseFloat(String(o.value).replace(',', '.'));
      const x = Date.parse(o.timestamp.slice(0, 19).replace(' ', 'T'));
      if (isFinite(x) && isFinite(y)) observations.push({ x, y, obs: o });
    }
    haCloseChart();
    const wrap = document.getElementById('haChartWrap');
    wrap.style.display = 'block';
    document.getElementById('haChartTitle').textContent =
      `${reg} ${r.csv_id || ''} · ${col}${r.field ? ' · ' + r.field : ''}${r.unit ? ' · ' + r.unit : ''}`;
    haState.chart = new Chart(document.getElementById('haChart'), {
      type: 'line',
      data: { datasets: [
        { label: col, data: points, borderWidth: 1.7, pointRadius: 1.5, tension: .15, borderColor: '#1b6ca8' },
        { label: 'Events', type: 'scatter', data: events, pointRadius: 7, pointStyle: 'triangle', backgroundColor: '#d62828' },
        { label: 'Observations', type: 'scatter', data: observations, pointRadius: 7, pointStyle: 'rectRot', backgroundColor: '#e09f00' },
      ] },
      options: { animation: false, parsing: false, maintainAspectRatio: false,
        plugins: { tooltip: { callbacks: { label: ctx => {
          const p = ctx.raw || {};
          if (p.event) return `${HA_KINDS[p.event.kind] || p.event.kind}: ${p.event.description || ''} (${p.event.timestamp})`;
          if (p.obs) return `${p.obs.label}: ${p.obs.value} ${p.obs.unit || ''} (${p.obs.timestamp})`;
          return `${ctx.dataset.label}: ${p.y} (${p.ts || ''})`;
        } } } },
        scales: { x: xOpts(), y: { beginAtZero: false } } },
    });
    attachTimeZoom(haState.chart);
    wrap.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  } catch (e) { haMsg(e.message, true); }
}

function haCloseChart() {
  if (haState.chart) { haState.chart.destroy(); haState.chart = null; }
  const wrap = document.getElementById('haChartWrap');
  if (wrap) wrap.style.display = 'none';
}

// ---- Read-only comparison: one dynamic column per selected dump cycle ----
async function haRefreshCompareSessions() {
  const button = document.getElementById('haCompareReload');
  if (button) button.disabled = true;
  try {
    const type = document.getElementById('haCompareType').value;
    const r = await api({ view: 'ha_compare_sessions', dump_type: type });
    haState.compareSessions = r.sessions || [];
    const nested = haState.compareSessions.flatMap(s => (s.cycles || []).map(c => ({
      ...c, dump_type: c.dump_type || s.dump_type, source: c.source || s.source,
    })));
    const incoming = Array.isArray(r.cycles) ? r.cycles : nested;
    for (const cycle of incoming) haState.compareCycleCache.set(cycle.key, cycle);
    haState.compareCycles = [...haState.compareCycleCache.values()].sort((a, b) =>
      String(b.started).localeCompare(String(a.started)) || String(b.key).localeCompare(String(a.key)));
    const available = new Set(haState.compareCycles.map(c => c.key));
    haState.compareSelected = new Set([...haState.compareSelected].filter(key => available.has(key)));
    haRenderRelationBuilder();
    haRenderCompareSessions();
    const warning = document.getElementById('haCompareWarnings');
    if (warning) warning.textContent = r.warning || '';
    if (!haState.compareCycles.length) {
      document.getElementById('haCompareResults').innerHTML =
        '<p class="haMuted">Aucun cycle enregistré. Enregistrez de nouveaux dumps ou réimportez les anciens CSV.</p>';
    }
  } catch (e) { haMsg(e.message, true); }
  finally { if (button) button.disabled = false; }
}

function haRenderCompareSessions() {
  const el = document.getElementById('haCompareSessions');
  if (!el) return;
  const filter = (document.getElementById('haCompareFilter').value || '').toLowerCase();
  const type = document.getElementById('haCompareType').value;
  const issueLabels = {
    running: 'en cours', error: 'en erreur', stopped: 'arrêté',
    partial: 'lectures prévues manquantes', empty: 'aucune mesure exploitable',
  };
  const cycles = haState.compareCycles.filter(c =>
    (!type || c.dump_type === type) && (!filter ||
      `${c.started} ${c.ended || ''} ${c.session_id} ${c.cycle_number} ${c.key} ${c.dump_type} ${c.status} ${(c.issues || []).join(' ')}`.toLowerCase().includes(filter)));
  el.innerHTML = cycles.length ? cycles.map(c => {
    const checked = haState.compareSelected.has(c.key);
    const issues = Array.isArray(c.issues) ? c.issues : [];
    const issueText = issues.map(issue => issueLabels[issue] || issue).join(', ');
    const progress = c.registers_planned != null && c.registers_read != null
      ? ` · ${c.registers_read}/${c.registers_planned} lectures prévues` : '';
    const label = `${c.started} · ${c.dump_type} · cycle ${c.cycle_number} · ${c.session_id} · ${c.n_measures} mesures${progress} · ${c.status}${issueText ? ` · ⚠ incomplet: ${issueText}` : ''}`;
    const title = `Session: ${c.session_id} · Fin: ${c.ended || ''} · Source: ${c.source || ''}${issueText ? ` · ${issueText}` : ''}`;
    return `<label class="haDumpOption${issues.length ? ' haDumpIncomplete' : ''}" title="${haEsc(title)}">
      <input type="checkbox" value="${haEsc(c.key)}" ${checked ? 'checked' : ''}
        onchange="haCompareToggle('${c.key}',this.checked)"> ${haEsc(label)}</label>`;
  }).join('') : '<span class="haMuted">Aucun cycle ne correspond à ce filtre.</span>';
  document.getElementById('haCompareSelected').textContent =
    `${haState.compareSelected.size} cycle(s) sélectionné(s) / 8`;
}

function haCompareCycleLabel(key) {
  const cycle = haState.compareCycleCache.get(key);
  return cycle ? `${cycle.started} · ${cycle.dump_type} · cycle ${cycle.cycle_number} · ${cycle.session_id}` : key;
}

function haCompareCycleHeader(cycleOrKey) {
  const cycle = typeof cycleOrKey === 'string'
    ? haState.compareCycleCache.get(cycleOrKey) : cycleOrKey;
  if (!cycle) return String(cycleOrKey || '');
  return `${cycle.started} · ${cycle.dump_type}\ncycle ${cycle.cycle_number} · ${cycle.session_id}`;
}

function haRelationHeader(relation) {
  return `${haCompareCycleHeader(relation.left)}\n${relation.op}\n${haCompareCycleHeader(relation.right)}`;
}

function haCompareModeChange() {
  const next = document.getElementById('haCompareMode').value;
  const formatEl = document.getElementById('haCompareFormat');
  if (next === 'relations' && haState.compareMode !== 'relations') {
    haState.compareTableFormat = formatEl.value;
  }
  haState.compareMode = next;
  const relations = next === 'relations';
  formatEl.parentElement.style.display = relations ? 'none' : '';
  formatEl.value = relations ? 'reply' : haState.compareTableFormat;
  document.getElementById('haRelationBuilder').style.display = relations ? 'block' : 'none';
  document.getElementById('haCompareChanges').parentElement.style.display = relations ? 'none' : '';
  document.getElementById('haCompareBtn').textContent = relations ? 'Comparer les relations' : 'Comparer';
  haState.compareResult = null;
  haState.compareOffset = 0;
  document.getElementById('haCompareResults').innerHTML = '';
  document.getElementById('haCompareWarnings').innerHTML = '';
  haRenderRelationBuilder();
}

function haRenderRelationBuilder() {
  const leftEl = document.getElementById('haRelationLeft');
  const rightEl = document.getElementById('haRelationRight');
  if (!leftEl || !rightEl) return;
  const selected = haState.compareCycles.filter(cycle => haState.compareSelected.has(cycle.key));
  const available = new Set(selected.map(cycle => cycle.key));
  haState.compareRelations = haState.compareRelations.filter(relation =>
    available.has(relation.left) && available.has(relation.right));
  const fill = (el) => {
    const current = el.value;
    el.innerHTML = selected.map(cycle =>
      `<option value="${haEsc(cycle.key)}">${haEsc(haCompareCycleLabel(cycle.key))}</option>`).join('');
    if ([...el.options].some(option => option.value === current)) el.value = current;
  };
  fill(leftEl);
  fill(rightEl);
  const list = document.getElementById('haRelationList');
  list.innerHTML = haState.compareRelations.length ? haState.compareRelations.map((relation, index) =>
    `<div class="haRelationItem"><b>${haEsc(haCompareCycleLabel(relation.left))}</b> ${haEsc(relation.op)} <b>${haEsc(haCompareCycleLabel(relation.right))}</b>
      <button type="button" onclick="haRelationRemove(${index})" title="Supprimer cette relation">✕</button></div>`).join('') :
    '<span class="haMuted">Aucune relation. Ajoutez par exemple A = B et A &lt;&gt; C.</span>';
}

function haRelationAdd() {
  const left = document.getElementById('haRelationLeft').value;
  const right = document.getElementById('haRelationRight').value;
  const op = document.getElementById('haRelationOp').value;
  if (!left || !right || left === right) return haMsg('Choisissez deux cycles différents.', true);
  if (haState.compareRelations.length >= 32) return haMsg('Maximum 32 relations.', true);
  if (haState.compareRelations.some(relation =>
    relation.left === left && relation.right === right && relation.op === op)) {
    return haMsg('Cette relation est déjà présente.', true);
  }
  haState.compareRelations.push({ left, op, right });
  haRenderRelationBuilder();
}

function haRelationRemove(index) {
  haState.compareRelations.splice(index, 1);
  haRenderRelationBuilder();
}

function haCompareToggle(key, checked) {
  if (checked && !haState.compareSelected.has(key) && haState.compareSelected.size >= 8) {
    haMsg('Maximum 8 cycles par comparaison.', true);
    haRenderCompareSessions();
    return;
  }
  if (checked) haState.compareSelected.add(key);
  else haState.compareSelected.delete(key);
  haRenderRelationBuilder();
  haRenderCompareSessions();
}

async function haCompareDumps(offset = 0) {
  const ids = [...haState.compareSelected];
  const relationMode = haState.compareMode === 'relations';
  if (ids.length < 2) return haMsg('Sélectionnez au moins 2 cycles à comparer.', true);
  if (relationMode && !haState.compareRelations.length) {
    return haMsg('Ajoutez au moins une relation, par exemple A = B.', true);
  }
  const button = document.getElementById('haCompareBtn');
  button.disabled = true;
  haMsg('Comparaison des cycles en cours...');
  try {
    const r = await api({
      view: 'ha_compare', cycle_ids: ids.join(','), mode: haState.compareMode,
      relations: relationMode ? JSON.stringify(haState.compareRelations) : '',
      scope: document.getElementById('haCompareScope').value,
      format: document.getElementById('haCompareFormat').value,
      reg: document.getElementById('haCompareReg').value.trim(),
      changes_only: !relationMode && document.getElementById('haCompareChanges').checked ? '1' : '',
      passed_only: relationMode
        ? (document.getElementById('haRelationPassedOnly').checked ? '1' : '0') : '',
      limit: '200', offset: String(offset),
    });
    haState.compareResult = r;
    haState.compareOffset = r.offset || 0;
    haRenderCompareResults();
    haMsg(`${r.total} ligne(s), ${r.register_count} registre(s), ${r.measurement_count} mesures analysées.`);
  } catch (e) { haMsg(e.message, true); }
  finally { button.disabled = false; }
}

function haCompareStatus(row) {
  const labels = {
    changed: 'Modifiée', stable: 'Stable', variable: 'Variable dans un cycle',
    partial: 'Stable partielle', single: 'Non comparable',
  };
  let label = labels[row.status] || row.status;
  if (row.missing && row.status !== 'single') label += ` · ${row.missing} absent(es)`;
  if (row.intra_dump && row.status === 'changed') label += ' · lectures multiples';
  const groups = Array.isArray(row.value_groups) ? row.value_groups : [];
  const brief = value => {
    const text = String(value == null ? '' : value);
    return text.length > 32 ? text.slice(0, 29) + '...' : text;
  };
  if (row.changed && groups.length > 1) {
    const minority = groups.find(group => group.count === 1);
    const majority = groups.find(group => group.count > 1);
    if (groups.length === 2 && minority && majority) {
      label += ` · ${majority.count} valeurs identiques (${brief(majority.value)})` +
        ` · 1 différente (${brief(minority.value)}, cycle ${minority.dumps[0] + 1})`;
    } else {
      label += ' · ' + groups.map(group =>
        `${group.count}× ${brief(group.value)}`).join(' · ');
    }
  }
  return `<span class="haStatus haCompare-${haEsc(row.status)}">${haEsc(label)}</span>`;
}

function haCompareCell(cell, unit) {
  if (!cell) return '<td class="haCompareMissing" title="Aucune valeur dans ce cycle">—</td>';
  const multiple = cell.distinct > 1;
  const title = `Dernière lecture: ${cell.timestamp}\nRéponse: ${cell.reply}\nValeurs distinctes: ${cell.values.join(' | ')}`;
  return `<td class="haCompareCell" title="${haEsc(title)}"><b>${haEsc(cell.value)}</b>${unit ? ' ' + haEsc(unit) : ''}` +
    `${multiple ? ` <span class="haCompareMulti">${cell.distinct} valeurs</span>` : ''}<br>` +
    `<span class="haMuted">${haEsc(cell.timestamp)} · ${cell.reads} lecture(s)</span></td>`;
}

function haRelationCheck(check) {
  const brief = value => {
    const text = String(value == null ? 'absent' : value);
    return text.length > 24 ? text.slice(0, 21) + '...' : text;
  };
  const values = `${brief(check.left_value)} ${check.actual || '?'} ${brief(check.right_value)}`;
  const title = `Attendu: ${check.op} · Réel: ${check.actual || 'non déterminé'} · ${values}`;
  if (check.passed == null) {
    return `<td class="haRelationUnknown" title="${haEsc(title)}">? Non déterminé<br><span class="haMuted">${haEsc(values)}</span></td>`;
  }
  const passed = check.passed === true;
  return `<td class="${passed ? 'haRelationPass' : 'haRelationFail'}" title="${haEsc(title)}">${passed ? '✓ Vrai' : '✗ Faux'}<br><span class="haMuted">${haEsc(values)}</span></td>`;
}

function haRenderRelationResults(r) {
  const el = document.getElementById('haCompareResults');
  if (!r.rows.length) {
    el.innerHTML = r.passed_only
      ? '<p class="haMuted">Aucun registre ne satisfait toutes les relations. Décochez le filtre pour voir les autres résultats.</p>'
      : '<p class="haMuted">Aucun registre ne correspond aux filtres.</p>';
    return;
  }
  const heads = [
    { label: 'Résultat', className: 'haCompareStatusHead' },
    { label: 'Registre', className: 'haCompareRegisterHead' },
    { label: 'csv_id', className: 'haCompareCsvHead' },
  ].concat((r.relations || []).map(relation => ({
    label: haRelationHeader(relation), className: 'haCompareCycleHead haRelationHead',
  })), [{ label: 'Actions', className: 'haCompareActionsHead' }]);
  const statusLabels = { passed: 'OK', failed: 'Échec', unknown: 'Incomplet' };
  const body = r.rows.map(row => {
    return '<tr>' +
      `<td class="haRelation-${haEsc(row.relation_status)}">${haEsc(statusLabels[row.relation_status] || row.relation_status)}</td>` +
      `<td><b>${haEsc(row.register)}</b></td><td class="haWrapCell">${haEsc(row.csv_id)}</td>` +
      row.checks.map(haRelationCheck).join('') +
      `<td>${huntAddButton(row.register, 'Hunt', 'haMessage')}</td></tr>`;
  }).join('');
  const pages = Math.max(1, Math.ceil(r.total / r.limit));
  const page = Math.floor(r.offset / r.limit) + 1;
  const counts = Object.entries(r.counts || {}).filter(([, count]) => count)
    .map(([status, count]) => `${statusLabels[status] || status}: ${count}`).join(' · ');
  const totalLabel = r.passed_only && r.total_all != null
    ? `${r.total} ligne(s) sur ${r.total_all}` : `${r.total} ligne(s)`;
  el.innerHTML = `<div class="haRow haWrap haComparePages">
      <button type="button" ${r.offset <= 0 ? 'disabled' : ''} onclick="haCompareDumps(${Math.max(0, r.offset - r.limit)})">◀</button>
      <span>Page ${page}/${pages} · ${totalLabel} · ${r.register_count} registre(s)${counts ? ' · ' + haEsc(counts) : ''}</span>
      <button type="button" ${r.offset + r.limit >= r.total ? 'disabled' : ''} onclick="haCompareDumps(${r.offset + r.limit})">▶</button>
    </div><div class="haCompareTableWrap"><table class="haCompareTable"><thead><tr>` +
    heads.map(head => `<th class="${head.className}">${haEsc(head.label).replace(/\n/g, '<br>')}</th>`).join('') +
    `</tr></thead><tbody>${body}</tbody></table></div>`;
}

function haRenderCompareResults() {
  const el = document.getElementById('haCompareResults');
  const r = haState.compareResult;
  if (!el || !r) return;
  document.getElementById('haCompareWarnings').innerHTML =
    (r.warnings || []).map(w => `<div>⚠ ${haEsc(w)}</div>`).join('');
  if (r.mode === 'relations') {
    haRenderRelationResults(r);
    return;
  }
  if (!r.rows.length) {
    el.innerHTML = '<p class="haMuted">Aucune ligne ne correspond aux filtres.</p>';
    return;
  }
  const heads = [
    { label: 'Variation', className: 'haCompareStatusHead' },
    { label: 'Registre', className: 'haCompareRegisterHead' },
    { label: 'csv_id', className: 'haCompareCsvHead' },
    { label: 'Décodage', className: 'haCompareDecodingHead' },
    { label: 'Δ premier → dernier', className: 'haCompareDeltaHead' },
    { label: 'Unité', className: 'haCompareUnitHead' },
  ].concat((r.cycles || []).map(c => ({
    label: haCompareCycleHeader(c), className: 'haCompareCycleHead',
  })), [{ label: 'Actions', className: 'haCompareActionsHead' }]);
  const body = r.rows.map(row => {
    const channel = row.col + (row.field ? ` · ${row.field}` : '');
    return '<tr>' +
      `<td>${haCompareStatus(row)}</td><td><b>${haEsc(row.register)}</b></td>` +
      `<td class="haWrapCell">${haEsc(row.csv_id)}</td><td>${haEsc(channel)}</td>` +
      `<td class="${row.delta && row.delta !== '0' ? 'bouge' : ''}">${haEsc(row.delta)}</td>` +
      `<td>${haEsc(row.unit)}</td>` +
      row.cells.map(cell => haCompareCell(cell, row.unit)).join('') +
      `<td>${huntAddButton(row.register, 'Hunt', 'haMessage')}</td></tr>`;
  }).join('');
  const pages = Math.max(1, Math.ceil(r.total / r.limit));
  const page = Math.floor(r.offset / r.limit) + 1;
  const counts = Object.entries(r.counts || {}).filter(([, count]) => count)
    .map(([status, count]) => `${status}: ${count}`).join(' · ');
  el.innerHTML = `<div class="haRow haWrap haComparePages">
      <button type="button" ${r.offset <= 0 ? 'disabled' : ''} onclick="haCompareDumps(${Math.max(0, r.offset - r.limit)})">◀</button>
      <span>Page ${page}/${pages} · ${r.total} ligne(s) · ${r.register_count} registre(s)${counts ? ' · ' + haEsc(counts) : ''}</span>
      <button type="button" ${r.offset + r.limit >= r.total ? 'disabled' : ''} onclick="haCompareDumps(${r.offset + r.limit})">▶</button>
    </div><div class="haCompareTableWrap"><table class="haCompareTable"><thead><tr>` +
    heads.map(head => `<th class="${head.className}">${haEsc(head.label).replace(/\n/g, '<br>')}</th>`).join('') +
    `</tr></thead><tbody>${body}</tbody></table></div>`;
}

window.addEventListener('load', () => {
  const box = document.getElementById('haBox');
  if (!box) return;
  box.innerHTML = haTemplate();
  document.getElementById('haEventTime').value = haNowValue();
  document.getElementById('haObsTime').value = haNowValue();
  document.getElementById('haDumpDate').value = haNowValue();
  setInterval(() => { if (haState.active && haSessionId()) haRefreshRuns(false).catch(() => {}); }, 5000);
});

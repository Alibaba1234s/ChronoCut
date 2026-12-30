/* ChronoCut — CS2 600–900 FPS Motion Blur Clip Studio Frontend */

const state = {
  status: null,
  demos: [],
  activeDemo: null,       // parsed JSON
  teamFilter: 'ALL',
  activePlayerId: null,
  momentFilter: 'ALL',
  selectedClipIds: new Set(),
  tracks: [],
  catalog: [],
  activeTrackId: null,
  renderMode: 'hlae_auto',
  virtualFps: 600,
  outputFps: 60,
  shutterAngle: 360,
  blurCurve: 'gaussian',
  qualityMode: 'fast_blend',
  colorGrade: 'cschrono',
  aspect: '16:9',
  encoder: 'auto',
  uploadedVideoPath: null,
  uploadedVideoName: null,
  jobs: [],
  files: [],
  pollTimer: null,
  shutterAnimId: null,
};

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

/* ---------- Toast ---------- */
function toast(msg, type = 'info') {
  const stack = $('#toastStack');
  const el = document.createElement('div');
  el.className = `toast ${type}`;
  el.textContent = msg;
  stack.appendChild(el);
  setTimeout(() => { el.style.opacity = '0'; el.style.transition = 'opacity 0.25s'; }, 3100);
  setTimeout(() => el.remove(), 3400);
}

/* ---------- API Helper ---------- */
async function api(url, opts = {}) {
  const res = await fetch(url, opts);
  if (!res.ok) {
    let detail = `Hata (${res.status})`;
    try {
      const data = await res.json();
      detail = data.detail || detail;
    } catch {}
    throw new Error(detail);
  }
  return res.json();
}

function fmtTime(sec) {
  const s = Math.max(0, Math.floor(sec || 0));
  return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;
}

function escapeHtml(str) {
  return String(str ?? '').replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));
}

/* ---------- Tabs ---------- */
function switchTab(tabKey) {
  const tabs = $$('[role="tab"]');
  for (const t of tabs) {
    const isTarget = t.id === `tab-${tabKey}`;
    t.setAttribute('aria-selected', String(isTarget));
    const panel = document.getElementById(t.getAttribute('aria-controls'));
    if (panel) panel.hidden = !isTarget;
  }
  if (tabKey === 'music') drawWaveform();
  if (tabKey === 'studio') updateSummary();
  if (tabKey === 'renders') refreshJobs();
  if (tabKey === 'tools') loadToolchain();
}

function initTabs() {
  const tabs = $$('[role="tab"]');
  tabs.forEach((tab, idx) => {
    tab.addEventListener('click', () => {
      switchTab(tab.id.replace('tab-', ''));
    });
    tab.addEventListener('keydown', (e) => {
      let next = -1;
      if (e.key === 'ArrowRight') next = (idx + 1) % tabs.length;
      if (e.key === 'ArrowLeft') next = (idx - 1 + tabs.length) % tabs.length;
      if (next >= 0) {
        e.preventDefault();
        tabs[next].focus();
        tabs[next].click();
      }
    });
  });
  $$('[data-go-tab]').forEach((btn) => {
    btn.addEventListener('click', () => switchTab(btn.dataset.goTab));
  });
}

/* ---------- Native <dialog> fallback for closedby="any" ---------- */
function initDialogs() {
  if (!('closedBy' in HTMLDialogElement.prototype)) {
    const outside = (e, dialog) => {
      const r = dialog.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    for (const dialog of $$('dialog[closedby="any"]')) {
      let pressedOutside = false;
      dialog.addEventListener('pointerdown', (e) => { pressedOutside = outside(e, dialog); });
      dialog.addEventListener('pointerup', (e) => { if (pressedOutside && outside(e, dialog)) dialog.close(); });
    }
  }
  const settingsDialog = $('#settingsDialog');
  settingsDialog.addEventListener('close', () => { settingsDialog.returnValue = ''; });
  $('#btnOpenSettings').addEventListener('click', async () => {
    await loadStatus();
    settingsDialog.showModal();
  });

  const addDemoDialog = $('#addDemoDialog');
  addDemoDialog.addEventListener('close', () => { addDemoDialog.returnValue = ''; });
  const openAddDemo = () => addDemoDialog.showModal();
  $('#btnTopAddDemo')?.addEventListener('click', openAddDemo);
  $('#btnHeaderAddDemo')?.addEventListener('click', openAddDemo);
  $('#btnHeroAddDemo')?.addEventListener('click', openAddDemo);

  const mdz = $('#modalDemoDropzone');
  const mdfi = $('#modalDemoFileInput');
  const handleMultiDemoUpload = async (fileList) => {
    const files = Array.from(fileList || []).filter((f) => f.name.toLowerCase().endsWith('.dem'));
    if (!files.length) { toast('Lütfen .dem uzantılı dosya seç.', 'err'); return; }
    let lastName = null;
    for (const f of files) {
      const fd = new FormData();
      fd.append('file', f);
      toast(`${f.name} yükleniyor...`);
      try {
        const res = await api('/api/demos/upload', { method: 'POST', body: fd });
        lastName = res.filename;
      } catch (e) { toast(e.message, 'err'); }
    }
    await loadDemos();
    addDemoDialog.close();
    if (lastName) {
      toast(`${files.length} demo eklendi!`, 'ok');
      await openDemo(lastName);
    }
  };
  mdfi?.addEventListener('change', (e) => { handleMultiDemoUpload(e.target.files); e.target.value = ''; });
  ['dragenter', 'dragover'].forEach((ev) => mdz?.addEventListener(ev, (e) => { e.preventDefault(); mdz.classList.add('dragover'); }));
  ['dragleave', 'drop'].forEach((ev) => mdz?.addEventListener(ev, (e) => { e.preventDefault(); mdz.classList.remove('dragover'); }));
  mdz?.addEventListener('drop', (e) => handleMultiDemoUpload(e.dataTransfer?.files));

  $('#btnAddDemoPath')?.addEventListener('click', async () => {
    const p = $('#addDemoPathInput').value.trim();
    if (!p) { toast('Lütfen bir dosya veya klasör yolu gir.', 'err'); return; }
    try {
      const res = await api('/api/demos/add-path', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: p }),
      });
      $('#addDemoPathInput').value = '';
      addDemoDialog.close();
      await loadDemos();
      toast(`${res.count} demo eklendi!`, 'ok');
      if (res.added?.[0]) await openDemo(res.added[0]);
    } catch (e) { toast(e.message, 'err'); }
  });

  const installHlaeHandler = async (btn) => {
    if (btn) { btn.disabled = true; btn.textContent = 'İndiriliyor...'; }
    toast('Resmi HLAE (advancedfx) indiriliyor ve kuruluyor...');
    try {
      const res = await api('/api/hlae/install', { method: 'POST' });
      applyStatus(res.status);
      toast(`HLAE ${res.version || ''} başarıyla kuruldu!`, 'ok');
    } catch (e) {
      toast(e.message, 'err');
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = btn.id === 'btnInstallHlaeModal' ? 'Otomatik Kur' : 'HLAE Otomatik Kur'; }
    }
  };
  $('#btnInstallHlaeStudio')?.addEventListener('click', (e) => installHlaeHandler(e.currentTarget));
  $('#btnInstallHlaeModal')?.addEventListener('click', (e) => installHlaeHandler(e.currentTarget));
  $('#btnSaveSettings').addEventListener('click', async () => {
    try {
      const data = await api('/api/settings', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          cs2_exe: $('#setCs2Exe').value.trim(),
          replays_dir: $('#setReplaysDir').value.trim(),
          hlae_exe: $('#setHlaeExe').value.trim(),
          output_dir: $('#setOutputDir').value.trim(),
        }),
      });
      applyStatus(data);
      toast('Ayarlar kaydedildi.', 'ok');
      settingsDialog.close();
      loadDemos();
      refreshJobs();
    } catch (e) { toast(e.message, 'err'); }
  });
  $('#btnClearCache').addEventListener('click', async () => {
    const res = await api('/api/cache/clear', { method: 'POST' });
    toast(`${res.cleared} demo önbelleği temizlendi.`, 'ok');
    loadDemos();
  });

  const videoDialog = $('#videoDialog');
  videoDialog.addEventListener('close', () => {
    const v = $('#modalVideoPlayer');
    v.pause();
    v.removeAttribute('src');
    v.load();
    videoDialog.returnValue = '';
  });
}

/* ---------- Status ---------- */
function applyStatus(data) {
  state.status = data;
  const setChip = (id, ok, labelOk, labelWarn) => {
    const el = $(id);
    if (!el) return;
    el.className = `chip ${ok ? 'ok' : 'warn'}`;
    el.textContent = ok ? labelOk : labelWarn;
  };
  setChip('#chipCs2', data.cs2_found, 'CS2 ✓', 'CS2 ?');
  setChip('#chipFfmpeg', data.ffmpeg?.available, `FFmpeg ✓`, 'FFmpeg ✕');
  setChip('#chipHlae', data.hlae_found, 'HLAE ✓', 'HLAE Kurulu Değil');
  const hb = $('#hlaeInstallBanner');
  if (hb) hb.hidden = !!data.hlae_found;

  $('#setCs2Exe').value = data.settings?.cs2_exe || '';
  $('#setReplaysDir').value = data.settings?.replays_dir || '';
  $('#setHlaeExe').value = data.settings?.hlae_exe || '';
  $('#setOutputDir').value = data.output_dir || data.settings?.output_dir || '';
  const encs = (data.ffmpeg?.encoders || []).join(', ');
  $('#diagBox').innerHTML = `
    <div><strong>FFmpeg:</strong> ${escapeHtml(data.ffmpeg?.version || 'Bulunamadı')}</div>
    <div><strong>Encoder'lar:</strong> ${escapeHtml(encs || '—')} (Önerilen: ${escapeHtml(data.ffmpeg?.recommended_encoder || 'libx264')})</div>
    <div><strong>CS2 Replays:</strong> ${data.replays_found ? 'Algılandı ✓' : 'Bulunamadı'}</div>
    <div><strong>HLAE:</strong> ${data.hlae_found ? 'Algılandı ✓' : 'Kurulu değil (Video Blur modu yine de tam çalışır!)'}</div>
  `;
}

async function loadStatus() {
  try {
    const data = await api('/api/status');
    applyStatus(data);
  } catch (e) { console.error(e); }
}

/* ---------- Demos ---------- */
async function loadDemos() {
  try {
    const data = await api('/api/demos');
    state.demos = data.demos || [];
    $('#badgeDemos').textContent = state.demos.length;
    $('#replaysPathLabel').textContent = data.replays_dir || 'CS2 replays klasörü bulunamadı';
    renderDemos();
  } catch (e) {
    toast(`Demolar yüklenemedi: ${e.message}`, 'err');
  }
}

function renderDemos() {
  const q = ($('#demoSearch').value || '').toLowerCase().trim();
  const list = state.demos.filter((d) => {
    if (!q) return true;
    const hay = `${d.filename} ${d.summary?.map_name || ''}`.toLowerCase();
    return hay.includes(q);
  });
  const grid = $('#demoGrid');
  if (!list.length) {
    grid.innerHTML = `<div class="empty-state" style="grid-column: 1 / -1"><h3>Demo bulunamadı</h3><p>Yukarıdaki alana bir <code>.dem</code> dosyası sürükleyebilirsin.</p></div>`;
    return;
  }
  grid.innerHTML = list.map((d) => {
    const isAct = state.activeDemo && state.activeDemo.id === d.id;
    const dt = new Date(d.modified_ts * 1000).toLocaleDateString('tr-TR', { day: '2-digit', month: 'short', year: 'numeric' });
    const mapBadge = d.summary?.map_name
      ? `<span class="map-tag">${escapeHtml(d.summary.map_name)}</span>`
      : `<span class="map-tag uncached">${d.source === 'upload' ? 'YÜKLENDİ' : 'CS2 REPLAY'}</span>`;
    const sumLine = d.summary
      ? `<div class="demo-summary-line"><span>CT ${d.summary.score_ct} - ${d.summary.score_t} T</span><span>${d.summary.players_count} Oyuncu · ${d.summary.kills_count} Kill</span></div>`
      : `<div class="muted small">Analiz etmek için tıkla →</div>`;
    return `
      <button type="button" class="demo-card ${isAct ? 'active' : ''}" data-demo-id="${escapeHtml(d.id)}">
        <div class="demo-card-top">
          ${mapBadge}
          <span class="muted mono small">${d.size_mb} MB</span>
        </div>
        <div class="demo-name">${escapeHtml(d.filename)}</div>
        <div class="demo-meta">
          <span>${dt}</span>
          <span>${d.cached ? 'Önbellekte ⚡' : 'Yeni'}</span>
        </div>
        ${sumLine}
      </button>
    `;
  }).join('');

  $$('.demo-card', grid).forEach((btn) => {
    btn.addEventListener('click', () => openDemo(btn.dataset.demoId));
  });
}

async function openDemo(demoId) {
  const statusEl = $('#parseStatus');
  statusEl.hidden = false;
  $('#parseStatusTitle').textContent = 'Demo okunuyor ve highlight anları çıkarılıyor...';
  try {
    const parsed = await api('/api/demos/parse', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ demo_id: demoId }),
    });
    state.activeDemo = parsed;
    state.selectedClipIds.clear();
    state.activePlayerId = parsed.players[0]?.steamid || null;
    state.momentFilter = 'ALL';

    // Top pill
    const m = parsed.match;
    $('#activeMatchPill').hidden = false;
    $('#pillMapName').textContent = m.map_name || 'CS2';
    $('#pillScore').textContent = `CT ${m.score_ct} : ${m.score_t} T`;
    $('#pillMeta').textContent = `${m.total_rounds}R · ${m.total_kills}K · ${m.duration_fmt}`;

    renderDemos();
    renderPlayersWorkspace();
    // Auto-select top 3 highlight clips for convenience!
    const firstP = parsed.players[0];
    if (firstP?.clips?.length) {
      firstP.clips.slice(0, 3).forEach((c) => state.selectedClipIds.add(c.id));
      renderClips();
    }
    updateSelectionBar();
    updateSummary();
    toast(`${m.map_name} analiz edildi: ${parsed.players.length} oyuncu, ${m.total_kills} kill!`, 'ok');
    switchTab('players');
  } catch (e) {
    toast(e.message, 'err');
  } finally {
    statusEl.hidden = true;
  }
}

async function uploadDemoFile(file) {
  if (!file) return;
  const fd = new FormData();
  fd.append('file', file);
  const statusEl = $('#parseStatus');
  statusEl.hidden = false;
  $('#parseStatusTitle').textContent = `${file.name} yükleniyor...`;
  try {
    const res = await api('/api/demos/upload', { method: 'POST', body: fd });
    toast(`${res.filename} yüklendi (${res.size_mb} MB)`, 'ok');
    await loadDemos();
    await openDemo(res.filename);
  } catch (e) {
    toast(e.message, 'err');
  } finally {
    statusEl.hidden = true;
  }
}

/* ---------- Players & Moments ---------- */
function getActivePlayer() {
  if (!state.activeDemo) return null;
  return state.activeDemo.players.find((p) => p.steamid === state.activePlayerId) || state.activeDemo.players[0] || null;
}

function renderPlayersWorkspace() {
  const demo = state.activeDemo;
  if (!demo) {
    $('#playersEmpty').hidden = false;
    $('#playersWorkspace').hidden = true;
    return;
  }
  $('#playersEmpty').hidden = true;
  $('#playersWorkspace').hidden = false;

  const m = demo.match;
  $('#rosterMatchInfo').textContent = `${m.map_name} · CT ${m.score_ct}-${m.score_t} T · ${m.total_rounds} Round`;

  const players = demo.players.filter((p) => state.teamFilter === 'ALL' || p.team === state.teamFilter);
  const list = $('#rosterList');
  list.innerHTML = players.map((p) => {
    const mkBadges = [];
    if (p.multi_kills['5k']) mkBadges.push(`<span class="tag ace">ACE×${p.multi_kills['5k']}</span>`);
    if (p.multi_kills['4k']) mkBadges.push(`<span class="tag k4">4K×${p.multi_kills['4k']}</span>`);
    if (p.multi_kills['3k']) mkBadges.push(`<span class="tag k3">3K×${p.multi_kills['3k']}</span>`);
    if (p.noscopes) mkBadges.push(`<span class="tag special">NS×${p.noscopes}</span>`);
    return `
      <button type="button" class="player-row ${p.steamid === state.activePlayerId ? 'active' : ''}" data-sid="${escapeHtml(p.steamid)}">
        <span class="team-bar ${p.team}"></span>
        <div style="min-inline-size:0">
          <div class="p-name">${escapeHtml(p.name)}</div>
          <div class="p-stats">
            <span>${p.kills}/${p.deaths}/${p.assists}</span>
            <span>HS ${p.hs_pct}%</span>
            <span>ADR ${Math.round(p.adr)}</span>
          </div>
          ${mkBadges.length ? `<div class="p-badges">${mkBadges.join('')}</div>` : ''}
        </div>
        <span class="p-rating">${p.rating.toFixed(2)}</span>
      </button>
    `;
  }).join('');

  $$('.player-row', list).forEach((btn) => {
    btn.addEventListener('click', () => {
      state.activePlayerId = btn.dataset.sid;
      state.selectedClipIds.clear();
      const pl = getActivePlayer();
      if (pl?.clips?.length) pl.clips.slice(0, 3).forEach((c) => state.selectedClipIds.add(c.id));
      renderPlayersWorkspace();
      updateSelectionBar();
      updateSummary();
    });
  });

  renderPlayerHero();
  renderKillTimeline();
  renderClips();
}

function renderPlayerHero() {
  const p = getActivePlayer();
  if (!p) return;
  $('#playerHero').innerHTML = `
    <div class="ph-left">
      <h2>
        <span class="tag ${p.team === 'CT' ? 'k2' : 'k4'}">${p.team}</span>
        ${escapeHtml(p.name)}
      </h2>
      <div class="muted small mono">${p.clips_count} klip anı bulundu · ${p.awp_kills} AWP · ${p.wallbangs} Wallbang · ${p.noscopes} NoScope · ${p.smoke_kills} Smoke</div>
    </div>
    <div class="ph-kpis">
      <div class="kpi"><strong>${p.rating.toFixed(2)}</strong><span>Rating</span></div>
      <div class="kpi"><strong>${p.kills}/${p.deaths}</strong><span>K / D</span></div>
      <div class="kpi"><strong>${p.kd.toFixed(2)}</strong><span>Oran</span></div>
      <div class="kpi"><strong>${p.hs_pct}%</strong><span>HS%</span></div>
      <div class="kpi"><strong>${Math.round(p.adr)}</strong><span>ADR</span></div>
    </div>
  `;
}

function renderKillTimeline() {
  const p = getActivePlayer();
  const bar = $('#killTimelineBar');
  if (!p || !state.activeDemo) { bar.innerHTML = ''; return; }
  const maxTick = Math.max(1, state.activeDemo.match.max_tick || 1);
  bar.innerHTML = p.clips.map((c) => {
    const pct = Math.min(98, Math.max(2, (c.first_kill_tick / maxTick) * 100));
    const cls = c.kill_count >= 3 ? 'multi' : (c.headshots > 0 ? 'hs' : '');
    return `<span class="kt-marker ${cls}" style="left:${pct}%" title="${escapeHtml(c.title)} (${c.start_time_fmt})"></span>`;
  }).join('');
}

function filterClips(clips) {
  const f = state.momentFilter;
  if (f === 'ALL') return clips;
  if (f === 'MULTI') return clips.filter((c) => c.kill_count >= 2);
  if (f === 'BIG') return clips.filter((c) => c.kill_count >= 3);
  if (f === 'HS') return clips.filter((c) => c.headshots > 0);
  if (f === 'AWP') return clips.filter((c) => c.tags.includes('AWP') || c.tags.includes('AWP_SPREE'));
  if (f === 'SPECIAL') return clips.filter((c) => c.tags.some((t) => ['WALLBANG', 'NOSCOPE', 'SMOKE', 'BLIND', 'AIR'].includes(t)));
  if (f === 'PISTOL') return clips.filter((c) => c.tags.includes('PISTOL'));
  return clips;
}

function tagClass(t) {
  if (t === 'ACE') return 'ace';
  if (t === '4K') return 'k4';
  if (t === '3K') return 'k3';
  if (t === '2K') return 'k2';
  if (t === 'HS' || t === 'ALL_HS') return 'hs';
  if (['WALLBANG', 'NOSCOPE', 'SMOKE', 'BLIND', 'AIR'].includes(t)) return 'special';
  return '';
}

function renderClips() {
  const p = getActivePlayer();
  const grid = $('#clipsGrid');
  if (!p) { grid.innerHTML = ''; return; }
  const clips = filterClips(p.clips);
  if (!clips.length) {
    grid.innerHTML = `<div class="empty-state" style="grid-column:1/-1"><h3>Bu filtreye uyan an yok</h3><p>Farklı bir filtre veya oyuncu seçebilirsin.</p></div>`;
    return;
  }
  grid.innerHTML = clips.map((c) => {
    const sel = state.selectedClipIds.has(c.id);
    const killRows = c.kills.map((k) => `
      <div class="clip-kill-line">
        <span>${escapeHtml(k.weapon)} → <strong>${escapeHtml(k.victim_name)}</strong></span>
        <span class="mono">${k.headshot ? 'HS' : ''}${k.noscope ? ' NS' : ''}${k.wallbang ? ' WB' : ''}${k.thrusmoke ? ' SM' : ''}${k.distance_m ? ` ${k.distance_m}m` : ''}</span>
      </div>
    `).join('');
    return `
      <article class="clip-card ${sel ? 'selected' : ''}" data-clip-id="${escapeHtml(c.id)}">
        <div class="clip-head">
          <label class="clip-check">
            <input type="checkbox" ${sel ? 'checked' : ''} data-toggle-clip="${escapeHtml(c.id)}">
            <span>${escapeHtml(c.title)}</span>
          </label>
          <span class="clip-score">Skor ${c.score}</span>
        </div>
        <div class="clip-meta">
          <span>Round ${c.round}</span>
          <span>Tick ${c.start_tick}</span>
          <span>${c.duration_sec}s</span>
          <span>${c.start_time_fmt}</span>
        </div>
        <div class="clip-tags">
          ${c.tags.map((t) => `<span class="tag ${tagClass(t)}">${escapeHtml(t)}</span>`).join('')}
        </div>
        <div class="clip-kills">${killRows}</div>
        <div class="clip-foot">
          <span class="muted small mono">${escapeHtml(c.weapons.join(', '))}</span>
          <button type="button" class="btn btn-sm btn-ghost" data-copy-cmd="${escapeHtml(c.console_cmd)}">CS2 Komut</button>
        </div>
      </article>
    `;
  }).join('');

  $$('[data-toggle-clip]', grid).forEach((chk) => {
    chk.addEventListener('change', (e) => {
      const id = e.target.dataset.toggleClip;
      if (e.target.checked) state.selectedClipIds.add(id);
      else state.selectedClipIds.delete(id);
      e.target.closest('.clip-card')?.classList.toggle('selected', e.target.checked);
      updateSelectionBar();
      updateSummary();
    });
  });

  $$('[data-copy-cmd]', grid).forEach((btn) => {
    btn.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(btn.dataset.copyCmd);
        toast('CS2 demo_gototick komutu kopyalandı!', 'ok');
      } catch {
        toast('Kopyalanamadı.', 'err');
      }
    });
  });
}

function getSelectedClips() {
  const p = getActivePlayer();
  if (!p) return [];
  return p.clips.filter((c) => state.selectedClipIds.has(c.id));
}

function updateSelectionBar() {
  const sel = getSelectedClips();
  const totalSec = sel.reduce((a, b) => a + (b.duration_sec || 0), 0);
  $('#selCountText').textContent = `${sel.length} klip seçili`;
  $('#selDurText').textContent = `Toplam süre: ${totalSec.toFixed(1)}s`;
  $('#badgeSelectedClips').textContent = sel.length;
}

/* ---------- Music Studio ---------- */
function getActiveTrack() {
  return state.tracks.find((t) => t.id === state.activeTrackId) || state.tracks[0] || null;
}

async function loadMusic() {
  try {
    const data = await api('/api/music');
    state.tracks = data.tracks || [];
    state.catalog = data.reference_catalog || [];
    if (!state.activeTrackId && state.tracks.length) {
      state.activeTrackId = state.tracks[0].id;
    }
    renderMusic();
    syncAudioSource();
    updateSummary();
  } catch (e) {
    toast(`Müzikler yüklenemedi: ${e.message}`, 'err');
  }
}

function renderMusic() {
  const grid = $('#trackGrid');
  if (!state.tracks.length) {
    $('#badgeMusic').textContent = 'Oyun Sesi';
    $('#wfTitle').textContent = 'Müzik eklenmedi (Orijinal CS2 oyun sesi)';
    $('#wfMeta').textContent = 'Sağdaki NCS/Phonk bağlantılarından veya kendi arşivinden MP3/WAV sürükleyebilirsin.';
    $('#wfBpm').textContent = '— BPM';
    $('#wfDrop').textContent = 'DROP: —';
    $('#wfTime').textContent = '00:00 / 00:00';
    grid.innerHTML = `<div class="empty-state" style="grid-column:1/-1;padding:34px 18px"><h3>Henüz gerçek müzik dosyası eklenmedi</h3><p>Üstteki <strong>+ Kendi Müziğini Ekle</strong> butonundan herhangi bir MP3, WAV veya FLAC şarkıyı ekleyebilirsin. İstersen müziksiz (saf CS2 sesiyle) de devam edebilirsin.</p></div>`;
  } else {
    grid.innerHTML = state.tracks.map((t) => `
      <div class="track-card ${t.id === state.activeTrackId ? 'selected' : ''}" data-track-id="${escapeHtml(t.id)}" role="button" tabindex="0">
        <div class="track-head">
          <span class="track-bar" style="background:${escapeHtml(t.accent || '#f5a623')}"></span>
          <span class="tag k4">MP3 / SES</span>
        </div>
        <div class="track-title">${escapeHtml(t.title)}</div>
        <div class="track-sub">${escapeHtml(t.mood)}</div>
        <div class="track-foot">
          <span>${t.bpm} BPM · Drop ${t.drop_sec}s</span>
          <span>${fmtTime(t.duration_sec)}</span>
        </div>
        <button type="button" class="btn btn-sm btn-ghost" data-del-music="${escapeHtml(t.filename)}" style="align-self:flex-start;margin-top:4px">Sil</button>
      </div>
    `).join('');
  }

  $$('.track-card', grid).forEach((card) => {
    const selectFn = (e) => {
      if (e.target.closest('[data-del-music]')) return;
      state.activeTrackId = card.dataset.trackId;
      renderMusic();
      syncAudioSource(true);
      updateSummary();
    };
    card.addEventListener('click', selectFn);
    card.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); selectFn(e); } });
  });

  $$('[data-del-music]', grid).forEach((btn) => {
    btn.addEventListener('click', async (e) => {
      e.stopPropagation();
      try {
        await api(`/api/music/custom/${encodeURIComponent(btn.dataset.delMusic)}`, { method: 'DELETE' });
        toast('Özel müzik silindi.', 'ok');
        await loadMusic();
      } catch (err) { toast(err.message, 'err'); }
    });
  });

  $('#catalogList').innerHTML = state.catalog.map((c) => `
    <a class="catalog-item" href="${escapeHtml(c.search_url)}" target="_blank" rel="noopener">
      <div>
        <strong>${escapeHtml(c.title)}</strong>
        <span>${escapeHtml(c.genre)} · ${c.bpm} BPM · ${escapeHtml(c.vibe)}</span>
      </div>
      <span class="tag">${escapeHtml(c.artist === 'NCS' ? 'NCS ↗' : 'ARA ↗')}</span>
    </a>
  `).join('');
}

function syncAudioSource(autoplay = false) {
  const t = getActiveTrack();
  const audio = $('#audioPlayer');
  if (!t) return;
  $('#wfTitle').textContent = t.title;
  $('#wfMeta').textContent = `${t.artist} · ${t.genre} · ${t.mood}`;
  $('#wfBpm').textContent = `${t.bpm} BPM`;
  $('#wfDrop').textContent = `DROP: ${t.drop_sec}s`;
  $('#wfTime').textContent = `00:00 / ${fmtTime(t.duration_sec)}`;
  $('#badgeMusic').textContent = `${t.bpm} BPM`;

  if (audio.dataset.src !== t.url) {
    audio.src = t.url;
    audio.dataset.src = t.url;
    audio.load();
  }
  audio.volume = Number($('#musicVolumeSlider').value);
  drawWaveform();
  if (autoplay) {
    audio.play().catch(() => {});
  }
}

function drawWaveform() {
  const canvas = $('#waveformCanvas');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  const w = canvas.width;
  const h = canvas.height;
  ctx.clearRect(0, 0, w, h);

  const t = getActiveTrack();
  if (!t) return;
  const peaks = t.peaks?.length ? t.peaks : Array(120).fill(0.35);
  const audio = $('#audioPlayer');
  const dur = audio.duration || t.duration_sec || 1;
  const progress = Math.min(1, Math.max(0, (audio.currentTime || 0) / dur));

  // Beat markers
  ctx.fillStyle = 'rgba(255,255,255,0.08)';
  (t.beats || []).forEach((bt) => {
    const x = (bt / dur) * w;
    if (x >= 0 && x <= w) ctx.fillRect(x, 0, 1.5, h);
  });

  // Waveform bars
  const barW = w / peaks.length;
  peaks.forEach((pk, i) => {
    const x = i * barW;
    const bh = Math.max(4, pk * (h * 0.78));
    const y = (h - bh) / 2;
    const played = (i / peaks.length) <= progress;
    ctx.fillStyle = played ? (t.accent || '#f5a623') : 'rgba(148, 163, 184, 0.35)';
    ctx.fillRect(x + 1, y, Math.max(1.5, barW - 2.2), bh);
  });

  // DROP line
  const dropX = (t.drop_sec / dur) * w;
  if (dropX > 2 && dropX < w - 2) {
    ctx.strokeStyle = '#22d3ee';
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(dropX, 0);
    ctx.lineTo(dropX, h);
    ctx.stroke();
    ctx.fillStyle = '#22d3ee';
    ctx.font = 'bold 11px JetBrains Mono, monospace';
    ctx.fillText('DROP', dropX + 5, 14);
  }

  // Playhead
  const px = progress * w;
  ctx.strokeStyle = '#f8fafc';
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(px, 0);
  ctx.lineTo(px, h);
  ctx.stroke();
}

function initMusicControls() {
  const audio = $('#audioPlayer');
  $('#btnPlayPause').addEventListener('click', () => {
    if (!audio.src) syncAudioSource();
    if (audio.paused) audio.play().catch(() => {});
    else audio.pause();
  });
  audio.addEventListener('play', () => { $('#iconPlay').hidden = true; $('#iconPause').hidden = false; });
  audio.addEventListener('pause', () => { $('#iconPlay').hidden = false; $('#iconPause').hidden = true; });
  audio.addEventListener('timeupdate', () => {
    const t = getActiveTrack();
    $('#wfTime').textContent = `${fmtTime(audio.currentTime)} / ${fmtTime(audio.duration || t?.duration_sec || 0)}`;
    drawWaveform();
  });
  $('#waveformCanvas').addEventListener('click', (e) => {
    const t = getActiveTrack();
    const dur = audio.duration || t?.duration_sec || 0;
    if (!dur) return;
    const r = e.target.getBoundingClientRect();
    const frac = (e.clientX - r.left) / r.width;
    audio.currentTime = Math.max(0, Math.min(dur, frac * dur));
    drawWaveform();
  });
  $('#musicVolumeSlider').addEventListener('input', (e) => {
    audio.volume = Number(e.target.value);
    $('#musicVolVal').textContent = `${Math.round(audio.volume * 100)}%`;
  });
  $('#musicFileInput').addEventListener('change', async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const fd = new FormData();
    fd.append('file', file);
    toast(`${file.name} analiz ediliyor (BPM & Drop)...`);
    try {
      const res = await api('/api/music/upload', { method: 'POST', body: fd });
      state.tracks = res.tracks;
      const added = res.tracks.find((t) => t.filename === res.uploaded) || res.tracks[0];
      if (added) state.activeTrackId = added.id;
      renderMusic();
      syncAudioSource(false);
      updateSummary();
      toast(`${res.uploaded} eklendi!`, 'ok');
    } catch (err) { toast(err.message, 'err'); }
    e.target.value = '';
  });
  $('#btnOpenMusicFolder').addEventListener('click', () => {
    api('/api/open-folder', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ target: 'custom_music' }) });
  });
}

/* ---------- Shutter Live Visualizer ---------- */
function startShutterViz() {
  const canvas = $('#shutterCanvas');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  let phase = 0;

  function tick() {
    phase += 0.045;
    const w = canvas.width;
    const h = canvas.height;
    ctx.clearRect(0, 0, w, h);

    // Subtle baseline grid
    ctx.fillStyle = '#090c14';
    ctx.fillRect(0, 0, w, h);
    ctx.strokeStyle = 'rgba(255,255,255,0.05)';
    for (let x = 0; x < w; x += 64) {
      ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, h); ctx.stroke();
    }

    const blend = blendCount();
    const spread = (state.shutterAngle / 360) * 0.65;

    for (let i = 0; i < blend; i++) {
      const frac = blend > 1 ? i / (blend - 1) : 1;
      const t = phase - (1 - frac) * spread;
      const x = w * 0.5 + Math.sin(t * 2.2) * (w * 0.36);
      const y = h * 0.5;
      let alpha = 1 / blend;
      if (state.blurCurve === 'gaussian') {
        const d = (frac - 0.5) * 2.4;
        alpha = Math.exp(-0.5 * d * d) * 0.62;
      } else if (state.blurCurve === 'trail') {
        alpha = Math.exp(-(1 - frac) * 3.2) * 0.72;
      } else {
        alpha = 0.42;
      }
      ctx.fillStyle = `rgba(34, 211, 238, ${alpha.toFixed(3)})`;
      ctx.beginPath();
      ctx.arc(x, y, 16, 0, Math.PI * 2);
      ctx.fill();
    }

    // Crisp leading crosshair dot
    const leadX = w * 0.5 + Math.sin(phase * 2.2) * (w * 0.36);
    ctx.strokeStyle = '#f5a623';
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.arc(leadX, h * 0.5, 16, 0, Math.PI * 2);
    ctx.stroke();

    state.shutterAnimId = requestAnimationFrame(tick);
  }
  tick();
}

/* ---------- Studio Controls & Summary ---------- */
// Same formula as backend/motion_blur.py
function blendCount() {
  return Math.max(2, Math.min(60, Math.round((state.virtualFps / state.outputFps) * (state.shutterAngle / 360))));
}

// Blur strength is the time the shutter stays open, not the angle. 360° at 120 FPS is only half of 360° at 60 FPS.
function setOutputFps(fps) {
  const openTime = state.shutterAngle / state.outputFps;
  state.outputFps = fps;
  setShutter(openTime * fps);
}

function setShutter(angle) {
  const slider = $('#shutterSlider');
  slider.value = String(Math.round(angle / 15) * 15);
  state.shutterAngle = Number(slider.value); // the slider keeps it inside its own limits
}

function updateSummary() {
  const p = getActivePlayer();
  const sel = getSelectedClips();
  const track = getActiveTrack();
  const blend = blendCount();

  const blurMs = (blend / state.virtualFps) * 1000;
  $('#blendReadout').textContent = `${blend} alt-kare · ${blurMs.toFixed(1)} ms blur`;
  const hint = $('#blurHint');
  hint.textContent = blurMs < 10
    ? 'Blur zayıf: hızlı flick\'ler keskin görünür. Shutter açısını yükselt.'
    : blurMs > 25 ? 'Çok ağır blur: hareket ederken rakipler seçilmeyebilir.' : 'Blur sinematik aralıkta (60 FPS\'te 360° ile aynı ya da yakın).';
  hint.classList.toggle('warn', blurMs < 10);
  $('#shutterVal').textContent = `${state.shutterAngle}°`;
  $('#shutterVizLabel').textContent = `${state.virtualFps} FPS · ${state.shutterAngle}° · ${state.blurCurve}`;

  $('#sumDemo').textContent = state.activeDemo ? state.activeDemo.match.map_name : 'Seçilmedi';
  $('#sumPlayer').textContent = p ? `${p.name} (${p.team})` : '—';
  $('#sumClips').textContent = `${sel.length} an`;
  $('#sumMusic').textContent = track ? `${track.title} (${track.bpm})` : 'Yok';
  $('#sumFps').textContent = `${state.virtualFps} FPS → ${state.outputFps} FPS`;
  $('#sumShutter').textContent = `${state.shutterAngle}° · ${state.blurCurve}`;
  const aspectLabel = state.aspect === '4:3' ? '4:3 (1440×1080)' : state.aspect;
  $('#sumGrade').textContent = `${state.colorGrade.toUpperCase()} · ${aspectLabel}`;

  const lbl = {
    hlae_auto: `Otomatik HLAE ${state.virtualFps} FPS Başlat`,
    video_blur: `Videoyu ${state.virtualFps} FPS Blur ile Render Et`,
    compare_preview: `60 vs ${state.virtualFps} FPS Karşılaştırma Üret`,
  }[state.renderMode] || 'Render Başlat';
  $('#btnStartRenderLabel').textContent = lbl;
  $('#uploadVideoBox').hidden = state.renderMode !== 'video_blur';
  const hb = $('#hlaeInstallBanner');
  if (hb) hb.hidden = (state.renderMode !== 'hlae_auto') || Boolean(state.status?.hlae_found);
}

function initStudioControls() {
  $$('#renderModeCards .mode-card').forEach((card) => {
    card.addEventListener('click', () => {
      $$('#renderModeCards .mode-card').forEach((c) => c.classList.remove('active'));
      card.classList.add('active');
      state.renderMode = card.dataset.mode;
      updateSummary();
    });
  });

  $$('#fpsSelector .fps-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      $$('#fpsSelector .fps-btn').forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      state.virtualFps = Number(btn.dataset.fps);
      updateSummary();
    });
  });

  $('#shutterSlider').addEventListener('input', (e) => { state.shutterAngle = Number(e.target.value); updateSummary(); });
  $('#outputFpsSelect').addEventListener('change', (e) => { setOutputFps(Number(e.target.value)); updateSummary(); });
  $('#blurCurveSelect').addEventListener('change', (e) => { state.blurCurve = e.target.value; updateSummary(); });
  $('#qualityModeSelect').addEventListener('change', (e) => { state.qualityMode = e.target.value; });
  $('#aspectSelect').addEventListener('change', (e) => { state.aspect = e.target.value; updateSummary(); });
  $('#encoderSelect').addEventListener('change', (e) => { state.encoder = e.target.value; });

  $$('#gradeGrid .grade-card').forEach((card) => {
    card.addEventListener('click', () => {
      $$('#gradeGrid .grade-card').forEach((c) => c.classList.remove('active'));
      card.classList.add('active');
      state.colorGrade = card.dataset.grade;
      updateSummary();
    });
  });

  $('#videoFileInput').addEventListener('change', async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const fd = new FormData();
    fd.append('file', file);
    $('#videoUploadLabel').textContent = `${file.name} yükleniyor...`;
    try {
      const res = await api('/api/video/upload', { method: 'POST', body: fd });
      state.uploadedVideoPath = res.path;
      state.uploadedVideoName = file.name;
      $('#videoUploadLabel').textContent = `✓ ${file.name} (${res.size_mb} MB)`;
      toast('Video hazır!', 'ok');
    } catch (err) {
      $('#videoUploadLabel').textContent = 'Yükleme başarısız — tekrar dene';
      toast(err.message, 'err');
    }
    e.target.value = '';
  });

  $('#btnStartRender').addEventListener('click', handleStartRender);
  $('#btnPresetPgl')?.addEventListener('click', () => {
    state.virtualFps = 600;
    state.outputFps = 60;
    state.shutterAngle = 270;
    state.blurCurve = 'linear';
    state.colorGrade = 'pgl_major';
    $$('#fpsSelector .fps-btn').forEach((b) => b.classList.toggle('active', Number(b.dataset.fps) === 600));
    $$('#gradeGrid .grade-card').forEach((c) => c.classList.toggle('active', c.dataset.grade === 'pgl_major'));
    $('#shutterSlider').value = '270';
    $('#outputFpsSelect').value = '60';
    $('#blurCurveSelect').value = 'linear';
    if ($('#transitionStyleSelect')) $('#transitionStyleSelect').value = 'fadewhite';
    if ($('#transitionDurInput')) $('#transitionDurInput').value = '0.22';
    if ($('#chkPunchZoom')) $('#chkPunchZoom').checked = false;
    if ($('#chkCameraShake')) $('#chkCameraShake').checked = false;
    if ($('#chkKillFlash')) $('#chkKillFlash').checked = false;
    if ($('#chkBloom')) $('#chkBloom').checked = false;
    if ($('#chkRgbPulse')) $('#chkRgbPulse').checked = false;
    if ($('#chkVignette')) $('#chkVignette').checked = false;
    if ($('#chkShowHud')) $('#chkShowHud').checked = true;
    if ($('#chkCleanHud')) $('#chkCleanHud').checked = true;
    updateSummary();
    toast('PGL Major Singapore 2026 ayarları uygulandı (600→60 FPS @ 270° Linear + Temiz Renk + Oyuncu Rozeti)!', 'ok');
  });
  $('#btnGenerateBundleOnly')?.addEventListener('click', handleGenerateBundleOnly);
  $('#btnBlender3D')?.addEventListener('click', handleBlender3D);
  $('#btnBlenderFinalize')?.addEventListener('click', handleBlenderFinalize);
  $('#btnApplyMontageFx')?.addEventListener('click', handleApplyMontageFx);
  $('#btnS2fmShotSheet')?.addEventListener('click', handleS2fmShotSheet);
}

async function handleApplyMontageFx() {
  const latestVid = state.files.find((f) => f.type === 'video');
  if (!latestVid) {
    toast('Önce Kuyruk & Çıktı içinde gerçek bir CS2 MP4 klibi olmalı.', 'err');
    return;
  }
  const player = getActivePlayer();
  const firstClip = getSelectedClips()[0];
  try {
    await api('/api/render/montage-fx', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        source_filename: latestVid.filename,
        player_name: player?.name || 'Montage',
        virtual_fps: state.virtualFps,
        shutter_angle: state.shutterAngle,
        transition_style: $('#transitionStyleSelect')?.value || 'auto',
        kill_times_sec: firstClip?.kill_offsets_sec || [],
        punch_zoom: $('#chkPunchZoom')?.checked ?? true,
        camera_shake: $('#chkCameraShake')?.checked ?? true,
        kill_flash: $('#chkKillFlash')?.checked ?? true,
        bloom: $('#chkBloom')?.checked ?? true,
        rgb_pulse: $('#chkRgbPulse')?.checked ?? true,
        add_sfx: false,
        music_id: state.activeTrackId,
        music_volume: Number($('#musicVolumeSlider').value),
        game_volume: Number($('#gameVolumeSlider')?.value || 0.72),
      }),
    });
    toast('Montaj FX (Zoom, Shake, Flash & Bloom) uygulanıyor!', 'ok');
    switchTab('renders');
    startPolling();
  } catch (e) { toast(e.message, 'err'); }
}

async function handleBlender3D() {
  const demo = state.activeDemo;
  const player = getActivePlayer();
  const clips = getSelectedClips();
  if (!demo || !player || !clips.length) {
    toast('Önce Demolar sekmesinden bir demo, oyuncu ve en az 1 klip seç.', 'err');
    switchTab('players');
    return;
  }
  try {
    await api('/api/blender/3d-export', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        demo_id: demo.id,
        player_name: player.name,
        player_steamid: player.steamid,
        clip: clips[0],
        aspect: state.aspect,
        shutter: state.shutterAngle / 360.0,
        render_preview: true,
      }),
    });
    toast(clips.length > 1 ? 'Blender 3D kuyruğa eklendi (yalnız ilk seçili klip).' : 'Blender 3D sahnesi kuyruğa eklendi!', 'ok');
    switchTab('renders');
    startPolling();
  } catch (e) { toast(e.message, 'err'); }
}

async function handleBlenderFinalize() {
  const latestVid = state.files.find((f) => f.type === 'video');
  if (!latestVid) {
    toast('Önce Kuyruk & Çıktı içinde işlenecek gerçek bir CS2 MP4 klibi olmalı.', 'err');
    return;
  }
  const engine = $('#finalizeEngineSelect').value;
  const player = getActivePlayer();
  const clips = getSelectedClips();
  const firstClip = clips[0];
  try {
    await api('/api/blender/finalize', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        source_filename: latestVid.filename,
        engine,
        encoder: state.encoder,
        player_name: player?.name || 'Player',
        kills: firstClip?.kills || [],
        clip_start_tick: firstClip?.start_tick || 0,
        bloom_mix: 0.35,
        shutter_angle: state.shutterAngle,
        // HLAE recordings already show CS2's own killfeed
        add_killfeed: !/_CS2_\d+fps_/.test(latestVid.filename),
      }),
    });
    toast(engine === 'blender' ? 'Gerçek Blender AgX işlemi başlatıldı.' : 'Film görünümü + bloom işlemi başlatıldı.', 'ok');
    switchTab('renders');
    startPolling();
  } catch (e) { toast(e.message, 'err'); }
}

async function handleS2fmShotSheet() {
  const demo = state.activeDemo;
  const player = getActivePlayer();
  const clips = getSelectedClips();
  if (!demo || !player || !clips.length) {
    toast('Önce demo, oyuncu ve en az 1 klip seç.', 'err');
    switchTab('players');
    return;
  }
  try {
    const res = await api('/api/s2fm/shotsheet', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        demo_name: demo.filename,
        map_name: demo.match.map_name,
        player_name: player.name,
        clips,
      }),
    });
    $('#bundlePreviewCard').hidden = false;
    $('#bundleZipLink').href = res.download_url;
    $('#bundleZipLink').setAttribute('download', res.filename);
    $('#bundleZipLink').textContent = 'TXT İndir';
    $('#bundleCfgPreview').textContent = res.content;
    toast('S2FM Sahne Rehberi hazır!', 'ok');
    if (res.s2fm_installed) {
      await api('/api/s2fm/launch', { method: 'POST' });
      toast('CS2 Workshop Tools (S2FM) başlatılıyor!', 'ok');
    }
    refreshJobs();
  } catch (e) { toast(e.message, 'err'); }
}

async function handleGenerateBundleOnly() {
  const demo = state.activeDemo;
  const player = getActivePlayer();
  const clips = getSelectedClips();
  if (!demo || !player) {
    toast('Önce Demolar sekmesinden bir maç aç ve oyuncu seç.', 'err');
    switchTab('demos');
    return;
  }
  if (!clips.length) {
    toast('Lütfen en az 1 klip/an seç.', 'err');
    switchTab('players');
    return;
  }
  try {
    const res = await api('/api/render/hlae-bundle', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        demo_id: demo.id,
        player_name: player.name,
        clips,
        options: {
          virtual_fps: state.virtualFps,
          output_fps: state.outputFps,
          shutter_angle: state.shutterAngle,
          blur_curve: state.blurCurve,
          color_grade: state.colorGrade,
          aspect: state.aspect,
          clean_hud: $('#chkCleanHud').checked,
          music_id: state.activeTrackId,
        },
      }),
    });
    $('#bundlePreviewCard').hidden = false;
    $('#bundleZipLink').href = res.zip_url;
    $('#bundleZipLink').setAttribute('download', res.zip_filename);
    $('#bundleCfgPreview').textContent = res.cfg_content;
    toast(`HLAE ${state.virtualFps} FPS ZIP paketi hazır! (${res.clips_count} klip)`, 'ok');
    refreshJobs();
  } catch (e) { toast(e.message, 'err'); }
}

async function handleStartRender() {
  if (state.renderMode === 'hlae_auto') {
    const demo = state.activeDemo;
    const player = getActivePlayer();
    const clips = getSelectedClips();
    if (!demo || !player) {
      toast('Önce Demolar sekmesinden bir maç aç ve oyuncu seç.', 'err');
      switchTab('demos');
      return;
    }
    if (!clips.length) {
      toast('Lütfen en az 1 klip/an seç.', 'err');
      switchTab('players');
      return;
    }
    if (!state.status?.hlae_found) {
      toast('Önce "HLAE Otomatik Kur" butonuna basıp HLAE’yi kur.', 'err');
      return;
    }
    try {
      await api('/api/render/hlae-auto', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          demo_id: demo.id,
          player_name: player.name,
          player_team: player.team,
          player_steamid: player.steamid,
          player_user_id: player.user_id,
          clips,
          virtual_fps: state.virtualFps,
          output_fps: state.outputFps,
          shutter_angle: state.shutterAngle,
          blur_curve: state.blurCurve,
          aspect: state.aspect,
          color_grade: state.colorGrade,
          vignette: $('#chkVignette').checked,
          clean_hud: $('#chkCleanHud').checked,
          show_hud: $('#chkShowHud').checked,
          music_id: state.activeTrackId,
          music_volume: Number($('#musicVolumeSlider').value),
          game_volume: Number($('#gameVolumeSlider')?.value || 0.75),
          align_to_drop: $('#chkAlignDrop').checked,
          encoder: state.encoder,
          enable_montage_fx: true,
          transition_style: $('#transitionStyleSelect')?.value || 'auto',
          transition_dur: Number($('#transitionDurInput')?.value || 0.36),
          punch_zoom: $('#chkPunchZoom')?.checked ?? true,
          camera_shake: $('#chkCameraShake')?.checked ?? true,
          kill_flash: $('#chkKillFlash')?.checked ?? true,
          bloom: $('#chkBloom')?.checked ?? true,
          rgb_pulse: $('#chkRgbPulse')?.checked ?? true,
          add_sfx: false,
        }),
      });
      toast('Otomatik HLAE kaydı başlatıldı! İlerlemeyi Kuyruk sekmesinde görebilirsin.', 'ok');
      switchTab('renders');
      startPolling();
    } catch (e) { toast(e.message, 'err'); }
  } else if (state.renderMode === 'video_blur') {
    if (!state.uploadedVideoPath) {
      toast('Lütfen önce işlenecek video dosyasını yükle.', 'err');
      return;
    }
    await triggerVideoRender('video_blur');
  } else {
    await triggerVideoRender('compare_preview');
  }
}

async function triggerVideoRender(mode) {
  const player = getActivePlayer();
  const clips = getSelectedClips();
  const firstClip = clips[0];
  const payload = {
    mode,
    player_name: player?.name || 'CHRONO PRO',
    clip_title: firstClip?.title || (mode === 'compare_preview' ? `60 vs ${state.virtualFps} FPS Karşılaştırma` : `${state.virtualFps} FPS Flick Demo`),
    badge: firstClip?.tags?.[0] || 'ACE',
    weapon: firstClip?.primary_weapon || 'AK-47',
    virtual_fps: state.virtualFps,
    output_fps: state.outputFps,
    shutter_angle: state.shutterAngle,
    blur_curve: state.blurCurve,
    quality_mode: state.qualityMode,
    aspect: state.aspect,
    color_grade: state.colorGrade,
    vignette: $('#chkVignette').checked,
    kill_flash: $('#chkKillFlash').checked,
    show_hud: $('#chkShowHud').checked,
    music_id: state.activeTrackId,
    music_volume: Number($('#musicVolumeSlider').value),
    game_volume: Number($('#gameVolumeSlider')?.value || 0.55),
    align_to_drop: $('#chkAlignDrop').checked,
    trim_start: Number($('#trimStart')?.value || 0),
    trim_duration: Number($('#trimDuration')?.value || 0),
    encoder: state.encoder,
    source_video_path: mode === 'video_blur' ? state.uploadedVideoPath : null,
  };
  try {
    await api('/api/render/video', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    toast('Render kuyruğa eklendi! Kuyruk sekmesinde takip edebilirsin.', 'ok');
    switchTab('renders');
    startPolling();
  } catch (e) { toast(e.message, 'err'); }
}

/* ---------- Jobs & Output ---------- */
function startPolling() {
  if (state.pollTimer) return;
  state.pollTimer = setInterval(async () => {
    await refreshJobs();
    const active = state.jobs.some((j) => j.status === 'queued' || j.status === 'running');
    if (!active && state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  }, 1100);
}

async function refreshJobs() {
  try {
    const data = await api('/api/jobs');
    state.jobs = data.jobs || [];
    state.files = data.files || [];
    const runningCount = state.jobs.filter((j) => j.status === 'queued' || j.status === 'running').length;
    const badge = $('#badgeJobs');
    badge.hidden = runningCount === 0 && state.files.length === 0;
    badge.textContent = runningCount > 0 ? `${runningCount} aktif` : state.files.length;
    renderJobs();
    if (runningCount > 0) startPolling();
  } catch (e) { console.error(e); }
}

async function saveRenderToDownloads(filename) {
  if (!filename) return;
  try {
    const res = await api(`/api/renders/save-to-downloads/${encodeURIComponent(filename)}`, { method: 'POST' });
    toast(`İndirilenler klasörüne kaydedildi: ${res.filename}`, 'ok');
  } catch (e) {
    toast(`İndirilemedi: ${e.message}`, 'err');
  }
}

function renderJobs() {
  const jl = $('#jobsList');
  if (!state.jobs.length) {
    jl.innerHTML = `<div class="muted small">Henüz aktif bir video render işi yok. <strong>FX & 600–900 FPS</strong> sekmesinden bir render veya karşılaştırma başlatabilirsin.</div>`;
  } else {
    jl.innerHTML = state.jobs.slice(0, 8).map((j) => `
      <div class="job-card">
        <div class="job-top">
          <div>
            <div class="job-title">${escapeHtml(j.player_name)} · ${escapeHtml(j.clip_title)}</div>
            <div class="job-meta">${j.virtual_fps} FPS → ${j.output_fps} FPS · ${j.shutter_angle}° · ${escapeHtml(j.stage)}</div>
          </div>
          <div style="display:flex;align-items:center;gap:8px">
            <span class="tag ${j.status === 'done' ? 'hs' : (j.status === 'failed' ? 'ace' : 'k2')}">${j.status.toUpperCase()}</span>
            ${(j.status === 'running' || j.status === 'queued') ? `<button type="button" class="btn btn-sm btn-ghost" data-cancel-job="${escapeHtml(j.id)}">İptal</button>` : ''}
            ${j.status === 'done' ? `<button type="button" class="btn btn-sm btn-primary" data-preview-video="${escapeHtml(j.output_url)}" data-preview-title="${escapeHtml(j.clip_title)}" data-preview-dl="${escapeHtml(j.download_url)}">İzle</button>` : ''}
          </div>
        </div>
        <progress class="job-progress" max="100" value="${j.progress || 0}" aria-label="Render ilerlemesi">${j.progress || 0}%</progress>
        ${j.error ? `<div class="small" style="color:var(--red)">${escapeHtml(j.error)}</div>` : ''}
        ${(j.logs || []).length ? `<div class="small muted">${escapeHtml([...j.logs].reverse().find((l) => l.startsWith('[Uyarı]')) || j.logs[j.logs.length - 1])}</div>` : ''}
      </div>
    `).join('');
  }

  const rg = $('#rendersGrid');
  if (!state.files.length) {
    rg.innerHTML = `<div class="empty-state" style="grid-column:1/-1"><h3>Henüz çıktı yok</h3><p>Ürettiğin videolar ve HLAE kayıt paketleri burada görünecek.</p></div>`;
  } else {
    rg.innerHTML = state.files.map((f) => {
      const isVid = f.type === 'video';
      const isBlend = f.type === 'blend';
      const isSheet = f.type === 'shotsheet';
      const thumbInner = isVid
        ? `<video src="${escapeHtml(f.url)}#t=0.5" muted preload="metadata"></video>`
        : isBlend
          ? `<div style="text-align:center;color:var(--cyan)"><strong style="font-size:18px;font-family:var(--mono)">.BLEND 3D</strong><div class="muted small">Blender 5.3 Sahnesi</div></div>`
          : isSheet
            ? `<div style="text-align:center;color:var(--green)"><strong style="font-size:18px;font-family:var(--mono)">S2FM</strong><div class="muted small">Sahne Rehberi (.TXT)</div></div>`
            : `<div style="text-align:center;color:var(--amber)"><strong style="font-size:18px;font-family:var(--mono)">HLAE ZIP</strong><div class="muted small">600–900 FPS Kayıt Paketi</div></div>`;
      return `
        <article class="render-card">
          <div class="render-thumb" ${isVid ? `data-preview-video="${escapeHtml(f.url)}" data-preview-title="${escapeHtml(f.filename)}" data-preview-dl="${escapeHtml(f.filename)}"` : ''}>
            ${thumbInner}
          </div>
          <div class="render-body">
            <div class="render-name">${escapeHtml(f.filename)}</div>
            <div class="muted mono small">${f.size_mb} MB</div>
            <div class="render-actions">
              <div style="display:flex;gap:6px">
                ${isVid ? `<button type="button" class="btn btn-sm btn-primary" data-preview-video="${escapeHtml(f.url)}" data-preview-title="${escapeHtml(f.filename)}" data-preview-dl="${escapeHtml(f.filename)}">İzle</button>` : ''}
                ${isBlend ? `<button type="button" class="btn btn-sm btn-primary" data-open-blend="${escapeHtml(f.filename)}">Blender'da Aç</button>` : ''}
                <button type="button" class="btn btn-sm btn-ghost" data-save-dl="${escapeHtml(f.filename)}">İndir</button>
              </div>
              <button type="button" class="btn btn-sm btn-ghost" data-del-render="${escapeHtml(f.filename)}">Sil</button>
            </div>
          </div>
        </article>
      `;
    }).join('');
  }

  $$('[data-preview-video]').forEach((el) => {
    el.addEventListener('click', () => {
      const v = $('#modalVideoPlayer');
      const fname = (el.dataset.previewDl || '').split('/').pop() || el.dataset.previewTitle;
      $('#videoDialogTitle').textContent = el.dataset.previewTitle || 'Video Önizleme';
      $('#videoDialogDownload').onclick = () => saveRenderToDownloads(fname);
      $('#videoDialogMeta').textContent = el.dataset.previewTitle || '';
      v.src = el.dataset.previewVideo;
      $('#videoDialog').showModal();
    });
  });

  $$('[data-save-dl]').forEach((btn) => {
    btn.addEventListener('click', () => saveRenderToDownloads(btn.dataset.saveDl));
  });

  $$('[data-open-blend]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      try {
        await api(`/api/blender/open/${encodeURIComponent(btn.dataset.openBlend)}`, { method: 'POST' });
        toast("Blender 5.3'te açılıyor!", 'ok');
      } catch (e) { toast(e.message, 'err'); }
    });
  });

  $$('[data-cancel-job]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      try {
        await api(`/api/jobs/${encodeURIComponent(btn.dataset.cancelJob)}/cancel`, { method: 'POST' });
        toast('İş iptal edildi.', 'ok');
        refreshJobs();
      } catch (e) { toast(e.message, 'err'); }
    });
  });

  $$('[data-del-render]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      try {
        await api(`/api/renders/${encodeURIComponent(btn.dataset.delRender)}`, { method: 'DELETE' });
        toast('Dosya silindi.', 'ok');
        refreshJobs();
      } catch (e) { toast(e.message, 'err'); }
    });
  });
}

/* ---------- Wire Global Events ---------- */
function initEvents() {
  $('#demoSearch').addEventListener('input', renderDemos);
  $('#btnRefreshDemos').addEventListener('click', loadDemos);

  const dz = $('#demoDropzone');
  const dfi = $('#demoFileInput');
  dfi.addEventListener('change', (e) => { uploadDemoFile(e.target.files?.[0]); e.target.value = ''; });
  ['dragenter', 'dragover'].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.add('dragover'); }));
  ['dragleave', 'drop'].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.remove('dragover'); }));
  dz.addEventListener('drop', (e) => { const f = e.dataTransfer?.files?.[0]; if (f) uploadDemoFile(f); });

  $$('#teamFilter .seg-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      $$('#teamFilter .seg-btn').forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      state.teamFilter = btn.dataset.team;
      renderPlayersWorkspace();
    });
  });

  $$('#momentFilters .fchip').forEach((chip) => {
    chip.addEventListener('click', () => {
      $$('#momentFilters .fchip').forEach((c) => c.classList.remove('active'));
      chip.classList.add('active');
      state.momentFilter = chip.dataset.filter;
      renderClips();
    });
  });

  $('#btnSelectTop').addEventListener('click', () => {
    const p = getActivePlayer();
    if (!p) return;
    state.selectedClipIds.clear();
    p.clips.slice(0, 5).forEach((c) => state.selectedClipIds.add(c.id));
    renderClips();
    updateSelectionBar();
    updateSummary();
  });

  $('#btnClearClips').addEventListener('click', () => {
    state.selectedClipIds.clear();
    renderClips();
    updateSelectionBar();
    updateSummary();
  });

  $('#btnCopyAllCommands').addEventListener('click', async () => {
    const sel = getSelectedClips();
    if (!sel.length) { toast('Önce klip seç.', 'err'); return; }
    const text = sel.map((c, i) => `// [${i + 1}] ${c.title}\n${c.console_cmd}`).join('\n\n');
    try {
      await navigator.clipboard.writeText(text);
      toast(`${sel.length} klibin CS2 komutu kopyalandı!`, 'ok');
    } catch { toast('Kopyalanamadı.', 'err'); }
  });

  $('#btnRefreshJobs').addEventListener('click', refreshJobs);
  $('#btnOpenRendersFolder').addEventListener('click', () => {
    api('/api/open-folder', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ target: 'renders' }) });
  });
}

/* ---------- All-in-One Toolchain Installer ---------- */
let toolsPollTimer = null;

async function loadToolchain() {
  try {
    const data = await api('/api/toolchain');
    $('#badgeTools').textContent = `${data.installed_count}/${data.total_count}`;
    renderToolchain(data.tools || []);
    const anyRunning = (data.tools || []).some((t) => t.state?.status === 'running');
    if (anyRunning && !toolsPollTimer) {
      toolsPollTimer = setInterval(async () => {
        await loadToolchain();
      }, 1500);
    } else if (!anyRunning && toolsPollTimer) {
      clearInterval(toolsPollTimer);
      toolsPollTimer = null;
      loadStatus();
    }
  } catch (e) { console.error(e); }
}

function renderToolchain(tools) {
  const grid = $('#toolsGrid');
  if (!grid) return;
  grid.innerHTML = tools.map((t) => {
    const st = t.state || {};
    const running = st.status === 'running';
    const badge = t.installed
      ? `<span class="tag hs">KURULU ✓</span>`
      : (running ? `<span class="tag k2">KURULUYOR</span>` : `<span class="tag k4">EKSİK · ${escapeHtml(t.size_hint || '')}</span>`);
    const actions = [];
    if (t.can_launch) {
      actions.push(`<button type="button" class="btn btn-sm btn-ghost" data-launch-tool="${escapeHtml(t.id)}">Aç</button>`);
    }
    if (t.steam_dlc && !t.installed) {
      actions.push(`<button type="button" class="btn btn-sm btn-primary" data-launch-tool="${escapeHtml(t.id)}">Steam'de İşaretle (DLC)</button>`);
    } else if (!t.installed && t.installable && !running) {
      actions.push(`<button type="button" class="btn btn-sm btn-primary" data-install-tool="${escapeHtml(t.id)}">Otomatik Kur</button>`);
    } else if (t.installed && t.installable && !running && t.id === 'hlae') {
      actions.push(`<button type="button" class="btn btn-sm btn-ghost" data-install-tool="${escapeHtml(t.id)}">Güncelle</button>`);
    }
    return `
      <article class="tool-card ${t.installed ? 'installed' : ''}">
        <div class="tool-top">
          <div>
            <div class="tool-cat">${escapeHtml(t.category)}</div>
            <div class="tool-name">${escapeHtml(t.name)}</div>
          </div>
          ${badge}
        </div>
        <p class="tool-desc">${escapeHtml(t.description)}</p>
        ${running ? `<progress class="job-progress" max="100" value="${st.progress || 10}"></progress><div class="small" style="color:var(--cyan)">${escapeHtml(st.message || 'Kuruluyor...')}</div>` : ''}
        ${st.status === 'failed' ? `<div class="small" style="color:var(--red)">${escapeHtml(st.message || 'Hata')}</div>` : ''}
        ${st.status === 'done' && !running ? `<div class="small" style="color:var(--green)">${escapeHtml(st.message || 'Hazır')}</div>` : ''}
        ${t.path ? `<div class="tool-path">${escapeHtml(t.path)}</div>` : ''}
        <div class="tool-foot">
          <a class="muted small" href="${escapeHtml(t.url)}" target="_blank" rel="noopener" style="text-decoration:none">Resmi Kaynak ↗</a>
          <div style="display:flex;gap:6px">${actions.join('')}</div>
        </div>
      </article>
    `;
  }).join('');

  $$('[data-install-tool]', grid).forEach((btn) => {
    btn.addEventListener('click', async () => {
      const id = btn.dataset.installTool;
      try {
        await api(`/api/toolchain/install/${encodeURIComponent(id)}`, { method: 'POST' });
        toast(`${id} kurulumu başlatıldı!`, 'ok');
        loadToolchain();
      } catch (e) { toast(e.message, 'err'); }
    });
  });
  $$('[data-launch-tool]', grid).forEach((btn) => {
    btn.addEventListener('click', async () => {
      const id = btn.dataset.launchTool;
      try {
        const res = await api(`/api/toolchain/launch/${encodeURIComponent(id)}`, { method: 'POST' });
        toast(`${res.launched} açıldı.`, 'ok');
      } catch (e) { toast(e.message, 'err'); }
    });
  });
}

/* ---------- Boot ---------- */
async function boot() {
  initTabs();
  initDialogs();
  initEvents();
  initMusicControls();
  initStudioControls();
  $('#btnRefreshTools')?.addEventListener('click', loadToolchain);
  $('#btnInstallAllTools')?.addEventListener('click', async () => {
    try {
      const res = await api('/api/toolchain/install/all', { method: 'POST' });
      if (res.started?.length) {
        toast(`Toplu kurulum başladı: ${res.started.join(', ')}`, 'ok');
      } else {
        toast(res.message || 'Eksik kurulabilir araç yok.', 'ok');
      }
      loadToolchain();
    } catch (e) { toast(e.message, 'err'); }
  });
  startShutterViz();
  await Promise.all([loadStatus(), loadDemos(), loadMusic(), refreshJobs(), loadToolchain()]);
  updateSummary();
}

boot();

(() => {
  const authOverlay = document.getElementById('auth-overlay');
  const appEl = document.getElementById('app');
  const inpName = document.getElementById('inp-name');
  const inpPass = document.getElementById('inp-pass');
  const authErr = document.getElementById('auth-err');
  const btnJoin = document.getElementById('btn-join');

  const canvas = document.getElementById('map-canvas');
  const ctx = canvas.getContext('2d');
  const fogCanvas = document.createElement('canvas');
  const fogCtx = fogCanvas.getContext('2d');
  const fogTopCanvas = document.createElement('canvas');
  const fogTopCtx = fogTopCanvas.getContext('2d');

  const hudStatus = document.getElementById('hud-status');
  const hudClock = document.getElementById('hud-clock');
  const hudFloor = document.getElementById('hud-floor');
  const hudIso = document.getElementById('hud-iso');
  const hudTurn = document.getElementById('hud-turn');
  const btnGoGm = document.getElementById('btn-go-gm');
  const btnFollow = document.getElementById('btn-follow');
  const toolPan = document.getElementById('tool-pan');
  const toolRuler = document.getElementById('tool-ruler');
  const toolPing = document.getElementById('tool-ping');
  const toolMove = document.getElementById('tool-move');
  const toolDoor = document.getElementById('tool-door');
  const toolChalk = document.getElementById('tool-chalk');
  const drawer = document.getElementById('drawer');
  const sheetSelect = document.getElementById('sheet-select');
  const sheetBody = document.getElementById('sheet-body');
  const rulesBody = document.getElementById('rules-body');
  const rollLog = document.getElementById('roll-log');
  const sharedNotes = document.getElementById('shared-notes');
  const permBadges = document.getElementById('perm-badges');
  const toastEl = document.getElementById('toast');

  inpName.value = localStorage.getItem('ig_player_name') || '';

  let ws = null;
  let session = null;
  let state = null;
  let followGM = true;
  let activeTool = 'pan'; // 'pan' | 'ruler' | 'ping' | 'move' | 'door' | 'chalk'
  let cam = { cx: 0, cy: 0, zoom: 1.0 };
  let draggingPan = null;
  let draggingToken = null;
  let localRuler = null; // { x1, y1, x2, y2 }
  let localChalk = null; // [[x, y], ...]
  let pings = [];
  let toastTimer = null;
  let reconnectTimer = null;
  let lastAuth = null;
  let kickedOut = false;
  let selectedSheetId = '';
  const activePointers = new Map();
  let lastPinchDist = null;

  function showToast(msg) {
    toastEl.textContent = msg;
    toastEl.classList.remove('hidden');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.add('hidden'), 4200);
  }

  let whisperBannerEl = null;
  function showWhisperBanner(sender, message) {
    if (!whisperBannerEl) {
      whisperBannerEl = document.createElement('div');
      whisperBannerEl.className = 'whisper-banner hidden';
      document.body.appendChild(whisperBannerEl);
    }
    whisperBannerEl.innerHTML =
      `<div class="whisper-hdr"><span>🔒 Private Whisper from ${escapeHtml(sender)}</span>` +
      `<button class="whisper-close" type="button">&times;</button></div>` +
      `<div class="whisper-body">${escapeHtml(message)}</div>`;
    whisperBannerEl.classList.remove('hidden');
    const closeBtn = whisperBannerEl.querySelector('.whisper-close');
    if (closeBtn) closeBtn.onclick = () => whisperBannerEl.classList.add('hidden');
    if (rollLog) {
      const div = document.createElement('div');
      div.className = 'roll-item whisper-log-item';
      div.textContent = `🔒 [Whisper from ${sender}]: ${message}`;
      rollLog.prepend(div);
    }
  }

  function escapeHtml(s) {
    return String(s || '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  function setTool(t) {
    activeTool = t;
    [
      ['pan', toolPan], ['ruler', toolRuler], ['ping', toolPing],
      ['move', toolMove], ['door', toolDoor], ['chalk', toolChalk],
    ].forEach(([k, el]) => el.classList.toggle('active', k === activeTool));
  }

  function applyPermissions() {
    if (!session) return;
    toolMove.classList.toggle('hidden', !session.can_move_token);
    toolDoor.classList.toggle('hidden', !session.can_toggle_doors);
    toolChalk.classList.toggle('hidden', !session.can_draw_chalk);
    toolPing.classList.toggle('hidden', !session.can_ping);
    document.querySelectorAll('.dice-btn').forEach(b => b.classList.toggle('hidden', !session.can_roll_dice));
    if (activeTool === 'move' && !session.can_move_token) setTool('pan');
    if (activeTool === 'door' && !session.can_toggle_doors) setTool('pan');
    if (activeTool === 'chalk' && !session.can_draw_chalk) setTool('pan');

    const tags = [`<span class="pill">${escapeHtml(session.name)}</span>`];
    if (session.can_move_token) tags.push('<span class="pill pill-ok">Move</span>');
    if (session.can_toggle_doors) tags.push('<span class="pill pill-ok">Doors</span>');
    if (session.can_draw_chalk) tags.push('<span class="pill pill-ok">Chalk</span>');
    if (session.can_roll_dice) tags.push('<span class="pill pill-ok">Dice</span>');
    if (session.can_ping) tags.push('<span class="pill pill-ok">Ping</span>');
    if (!session.can_move_token && !session.can_toggle_doors && !session.can_draw_chalk) {
      tags.push('<span class="pill">View-Only Map</span>');
    }
    permBadges.innerHTML = tags.join('');
    if (session.owned_tokens && session.owned_tokens.length && !selectedSheetId) {
      selectedSheetId = session.owned_tokens[0];
    }
  }

  function detectRoomCode() {
    const m = location.pathname.match(/^\/r\/([A-Za-z0-9_-]+)/);
    if (m) return m[1].toUpperCase();
    const qs = new URLSearchParams(location.search);
    return (qs.get('room') || '').trim().toUpperCase();
  }

  function connect(name, password) {
    kickedOut = false;
    lastAuth = { name, password };
    clearTimeout(reconnectTimer);
    authErr.classList.add('hidden');
    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
    const room = detectRoomCode();
    const url = `${proto}//${location.host}/ws${room ? '?room=' + encodeURIComponent(room) : ''}`;
    if (ws) { try { ws.close(); } catch (_) {} }
    ws = new WebSocket(url);

    ws.onopen = () => {
      ws.send(JSON.stringify({ type: 'auth', name, password, room }));
    };

    ws.onmessage = (ev) => {
      let msg = null;
      try { msg = JSON.parse(ev.data); } catch (_) { return; }
      if (msg.type === 'auth_error') {
        lastAuth = null;
        authErr.textContent = msg.error || 'Authentication failed.';
        authErr.classList.remove('hidden');
        return;
      }
      if (msg.type === 'auth_ok') {
        session = msg.session;
        localStorage.setItem('ig_player_name', name);
        sessionStorage.setItem('ig_session_pw', password);
        authOverlay.classList.add('hidden');
        appEl.classList.remove('hidden');
        hudStatus.textContent = '● Live';
        hudStatus.className = 'pill pill-ok';
        applyPermissions();
        resizeCanvas();
        return;
      }
      if (msg.type === 'permissions') {
        session = msg.session;
        applyPermissions();
        showToast('GM updated your session permissions.');
        return;
      }
      if (msg.type === 'kicked') {
        kickedOut = true;
        lastAuth = null;
        sessionStorage.removeItem('ig_session_pw');
        authErr.textContent = msg.reason || 'Disconnected by GM.';
        authErr.classList.remove('hidden');
        authOverlay.classList.remove('hidden');
        appEl.classList.add('hidden');
        return;
      }
      if (msg.type === 'error') {
        showToast(msg.error || 'Action denied.');
        return;
      }
      if (msg.type === 'ping') {
        pings.push({ x: msg.x, y: msg.y, color: msg.color || '#38bdf8', label: msg.label || 'Ping', t0: performance.now() });
        scheduleRender();
        return;
      }
      if (msg.type === 'roll') {
        showToast(msg.summary || 'Dice rolled');
        return;
      }
      if (msg.type === 'gm_whisper') {
        showWhisperBanner(msg.sender || 'GM', msg.message || '');
        return;
      }
      if (msg.type === 'creator_options') {
        creatorOptions = msg.data || null;
        if (creatorPendingOpen) {
          creatorPendingOpen = false;
          renderCreatorModal();
        }
        return;
      }
      if (msg.type === 'character_result') {
        if (btnCcSubmit) {
          btnCcSubmit.disabled = false;
          btnCcSubmit.textContent = 'Submit to GM for Approval';
        }
        if (msg.message) showToast(msg.message);
        if (msg.status === 'pending' && creatorModal && !creatorModal.classList.contains('hidden')) {
          closeCreatorModal();
        }
        if (msg.status === 'spawned' && msg.token_id) {
          selectedSheetId = String(msg.token_id);
          lastSheetsKey = '';
          renderSheetTab();
        }
        return;
      }
      if (msg.type === 'gm_camera' && Array.isArray(msg.camera)) {
        if (state) state.gm_camera = msg.camera;
        fitCameraRect(msg.camera);
        scheduleRender();
        return;
      }
      if (msg.type === 'camera' && Array.isArray(msg.camera)) {
        if (state) {
          state.camera = msg.camera;
          if (Array.isArray(msg.gm_camera)) state.gm_camera = msg.gm_camera;
        }
        if (msg.force) {
          followGM = true;
          btnFollow.classList.add('active');
        }
        if (followGM) {
          fitCameraRect(Array.isArray(msg.gm_camera) ? msg.gm_camera : msg.camera);
          scheduleRender();
        }
        return;
      }
      if (msg.type === 'state') {
        state = msg;
        if (followGM && (state.gm_camera || state.camera)) fitCameraRect(state.gm_camera || state.camera);
        syncHud();
        scheduleRender();
      }
    };

    ws.onclose = () => {
      hudStatus.textContent = '○ Reconnecting…';
      hudStatus.className = 'pill pill-warn';
      if (!kickedOut && lastAuth) {
        reconnectTimer = setTimeout(() => connect(lastAuth.name, lastAuth.password), 2200);
      }
    };
  }

  function fitCameraRect(rect) {
    const [rx, ry, rw, rh] = rect;
    const cw = canvas.clientWidth || window.innerWidth;
    const ch = canvas.clientHeight || window.innerHeight;
    if (rw <= 1 || rh <= 1 || cw <= 1 || ch <= 1) return;
    cam.cx = rx + rw * 0.5;
    cam.cy = ry + rh * 0.5;
    cam.zoom = Math.min(cw / rw, ch / rh);
  }

  function renderSheetTab() {
    const sheets = (state && state.sheets) || [];
    if (!sheets.length) {
      sheetSelect.innerHTML = '<option value="">(No player tokens)</option>';
      sheetBody.innerHTML =
        '<div class="empty-msg">No player tokens on this floor yet.</div>' +
        '<button type="button" class="btn-primary cc-empty-cta">+ Create Your Character</button>';
      const cta = sheetBody.querySelector('.cc-empty-cta');
      if (cta) cta.addEventListener('click', openCreatorModal);
      return;
    }
    if (!sheets.some(s => s.token_id === selectedSheetId)) {
      selectedSheetId = (session && session.owned_tokens && session.owned_tokens[0]) || sheets[0].token_id;
    }
    sheetSelect.innerHTML = sheets.map(s =>
      `<option value="${escapeHtml(s.token_id)}" ${s.token_id === selectedSheetId ? 'selected' : ''}>${escapeHtml(s.name)}</option>`
    ).join('');

    const cur = sheets.find(s => s.token_id === selectedSheetId) || sheets[0];
    const parts = [];

    if (cur.job || cur.job_perk) {
      parts.push(
        `<div class="job-card">` +
        `<div class="job-title">${escapeHtml(cur.job || cur.name)}</div>` +
        (cur.job_perk ? `<div class="job-perk">${escapeHtml(cur.job_perk)}</div>` : '') +
        `</div>`
      );
    }

    const v = cur.vitals || {};
    const vCards = [];
    if (v.hp_cur !== undefined || v.hp_max !== undefined) {
      vCards.push(`<div class="vital-card"><span class="vital-k">HP</span><span class="vital-v">${escapeHtml(v.hp_cur ?? '?')} / ${escapeHtml(v.hp_max ?? '?')}</span></div>`);
    }
    if (cur.move_sq !== null && cur.move_sq !== undefined) {
      vCards.push(`<div class="vital-card"><span class="vital-k">Move</span><span class="vital-v">${escapeHtml(cur.move_sq)} sq (${escapeHtml(cur.move_sq * 5)} ft)</span></div>`);
    }
    if (cur.wound_state) {
      vCards.push(`<div class="vital-card"><span class="vital-k">Wound</span><span class="vital-v vital-sm">${escapeHtml(cur.wound_state)}</span></div>`);
    }
    if (cur.layout === 'contagion') {
      if (v.infection !== undefined) vCards.push(`<div class="vital-card"><span class="vital-k">Infection</span><span class="vital-v">${escapeHtml(v.infection)} / 6</span></div>`);
      if (v.exhaustion !== undefined) vCards.push(`<div class="vital-card"><span class="vital-k">Exhaustion</span><span class="vital-v">${escapeHtml(v.exhaustion)} / 4</span></div>`);
      if (v.stress !== undefined) vCards.push(`<div class="vital-card"><span class="vital-k">Stress</span><span class="vital-v">${escapeHtml(v.stress)} / 10</span></div>`);
      if (cur.armor) vCards.push(`<div class="vital-card"><span class="vital-k">Armor</span><span class="vital-v vital-sm">${escapeHtml(cur.armor)}</span></div>`);
    } else {
      ['ac', 'defense', 'quality', 'infection', 'exhaustion', 'stress', 'sanity'].forEach(k => {
        if (v[k] !== undefined) {
          vCards.push(`<div class="vital-card"><span class="vital-k">${escapeHtml(k)}</span><span class="vital-v">${escapeHtml(v[k])}</span></div>`);
        }
      });
    }
    if (vCards.length) parts.push(`<div class="vitals-grid">${vCards.join('')}</div>`);

    const allBadges = [];
    (cur.ailments || []).forEach(a => allBadges.push(`<span class="pill pill-danger">${escapeHtml(a)}</span>`));
    (cur.statuses || []).forEach(st => {
      if (!(cur.ailments || []).includes(st)) {
        allBadges.push(`<span class="pill pill-warn">${escapeHtml(st)}</span>`);
      }
    });
    if (allBadges.length) {
      parts.push(`<div class="perm-badges">${allBadges.join('')}</div>`);
    }

    if (cur.stat_rolls && cur.stat_rolls.length) {
      parts.push(`<div class="section-lbl">Core Stats (Tap to Roll)</div><div class="stat-roll-grid">${
        cur.stat_rolls.map(sr =>
          `<button class="stat-roll-btn" data-formula="${escapeHtml(sr.formula)}" data-label="${escapeHtml(sr.roll_label)}">` +
          `<span class="k">${escapeHtml(sr.label)}</span><span class="v">${escapeHtml(sr.val)}</span></button>`
        ).join('')
      }</div>`);
    } else if (cur.stats && cur.stats.length) {
      parts.push(`<div class="section-lbl">Attributes</div><div class="stats-grid">${
        cur.stats.map(st => `<div class="stat-chip"><div class="k">${escapeHtml(st.label)}</div><div class="v">${escapeHtml(st.val)}</div></div>`).join('')
      }</div>`);
    }

    if (cur.contagion_weapons && cur.contagion_weapons.length) {
      parts.push(`<div class="section-lbl">2-Step Combat Weapons</div><div class="weapon-list">${
        cur.contagion_weapons.map(w => {
          const modTag = w.dmg_mod ? (w.dmg_mod > 0 ? ` +${w.dmg_mod}` : ` ${w.dmg_mod}`) : '';
          return (
            `<div class="weapon-card">` +
            `<div class="weapon-head"><strong>${escapeHtml(w.slot)}: ${escapeHtml(w.name)}</strong><span>${escapeHtml(w.weapon_class)}${escapeHtml(modTag)}</span></div>` +
            `<div class="weapon-actions">` +
            `<button class="wbtn wbtn-hit" data-formula="${escapeHtml(w.hit_formula)}" data-label="${escapeHtml(w.name)} Hit">1. Hit (${escapeHtml(w.hit_formula)})</button>` +
            `<button class="wbtn wbtn-dmg" data-wclass="${escapeHtml(w.weapon_class)}" data-mod="${escapeHtml(w.dmg_mod || 0)}" data-label="${escapeHtml(w.name)} DMG">2. DMG (d20)</button>` +
            `</div></div>`
          );
        }).join('')
      }</div>`);
    }

    const ammoEntries = Object.entries(cur.ammo || {});
    if (ammoEntries.length) {
      parts.push(`<div class="section-lbl">Ammo</div><div class="ammo-strip">${
        ammoEntries.map(([ak, av]) => `<div class="ammo-chip"><span>${escapeHtml(ak)}</span><strong>${escapeHtml(av)}</strong></div>`).join('')
      }</div>`);
    }

    if (cur.macros && cur.macros.length) {
      parts.push(`<div class="section-lbl">Weapons &amp; Roll Macros</div><div class="macro-list">${
        cur.macros.map(m => `<button class="macro-btn" data-formula="${escapeHtml(m.formula)}" data-label="${escapeHtml(m.name)}"><span>${escapeHtml(m.name)}</span><code>${escapeHtml(m.formula)}</code></button>`).join('')
      }</div>`);
    }

    if (cur.inventory && cur.inventory.length) {
      parts.push(`<div class="section-lbl">Carried Gear</div><div class="gear-list">${
        cur.inventory.map(it =>
          `<div class="gear-chip"><span>${escapeHtml(it.name)}</span><small>${escapeHtml(it.size)}${it.condition ? ' · ' + escapeHtml(it.condition) : ''}</small></div>`
        ).join('')
      }</div>`);
    }

    if (cur.notes) {
      parts.push(`<div class="section-lbl">Character Notes</div><div class="shared-notes">${escapeHtml(cur.notes)}</div>`);
    }
    sheetBody.innerHTML = parts.join('') || '<div class="empty-msg">No character sheet fields saved on this token yet.</div>';
    sheetBody.querySelectorAll('.macro-btn, .stat-roll-btn, .wbtn-hit').forEach(btn => {
      btn.addEventListener('click', () => {
        if (ws && ws.readyState === 1) {
          ws.send(JSON.stringify({ type: 'roll_dice', formula: btn.dataset.formula, label: btn.dataset.label }));
        }
      });
    });
    sheetBody.querySelectorAll('.wbtn-dmg').forEach(btn => {
      btn.addEventListener('click', () => {
        if (ws && ws.readyState === 1) {
          ws.send(JSON.stringify({
            type: 'roll_contagion_damage',
            weapon_class: btn.dataset.wclass,
            flat_bonus: parseInt(btn.dataset.mod || '0', 10) || 0,
            label: btn.dataset.label,
          }));
        }
      });
    });
  }

  function renderRulesTab() {
    const ref = (state && state.ruleset_ref) || {};
    const blocks = [`<div class="section-lbl">${escapeHtml(ref.name || 'Active Ruleset')}</div>`];
    (ref.quick_rules || []).forEach(r => {
      blocks.push(`<div class="rule-card"><strong>${escapeHtml(r.title)}:</strong> ${escapeHtml(r.text)}</div>`);
    });
    if ((ref.conditions || []).length) {
      blocks.push('<div class="section-lbl">Conditions</div>');
      ref.conditions.forEach(c => {
        blocks.push(`<div class="rule-card"><strong>${escapeHtml(c.name)}:</strong> ${escapeHtml(c.effect)}</div>`);
      });
    }
    rulesBody.innerHTML = blocks.join('');
  }

  let lastRollsKey = '';
  let lastNotesKey = '';
  let lastSheetsKey = '';
  let lastRulesKey = '';
  let renderPending = false;

  function scheduleRender() {
    if (renderPending) return;
    renderPending = true;
    requestAnimationFrame(() => {
      renderPending = false;
      render();
    });
  }

  function syncHud() {
    if (!state || !state.meta) return;
    const m = state.meta;
    hudClock.textContent = m.clock || 'InfinityGrid';
    hudFloor.classList.toggle('hidden', !m.floor || m.floor === '1F');
    hudFloor.textContent = `Floor: ${m.floor || '1F'}`;
    hudIso.classList.toggle('hidden', !(state.iso && state.iso.active));
    hudTurn.classList.toggle('hidden', !m.turn);
    hudTurn.textContent = m.turn || '';

    const rolls = state.rolls || [];
    const rollsKey = rolls.length + '|' + (rolls[rolls.length - 1] || '');
    if (rollsKey !== lastRollsKey) {
      lastRollsKey = rollsKey;
      rollLog.innerHTML = rolls.slice().reverse().map(r => `<div class="roll-item">${escapeHtml(r)}</div>`).join('') || '<div class="roll-item">No rolls yet.</div>';
    }
    const notesTxt = state.notes || '(No shared notes yet)';
    if (notesTxt !== lastNotesKey) {
      lastNotesKey = notesTxt;
      sharedNotes.textContent = notesTxt;
    }
    const sheetsKey = JSON.stringify(state.sheets || []) + '|' + selectedSheetId;
    if (sheetsKey !== lastSheetsKey) {
      lastSheetsKey = sheetsKey;
      renderSheetTab();
    }
    const rulesKey = JSON.stringify(state.ruleset_ref || {});
    if (rulesKey !== lastRulesKey) {
      lastRulesKey = rulesKey;
      renderRulesTab();
    }
  }

  function screenToWorld(sx, sy) {
    const cw = canvas.clientWidth || window.innerWidth;
    const ch = canvas.clientHeight || window.innerHeight;
    return {
      x: (sx - cw * 0.5) / cam.zoom + cam.cx,
      y: (sy - ch * 0.5) / cam.zoom + cam.cy,
    };
  }

  function resizeCanvas() {
    const dpr = Math.max(1, window.devicePixelRatio || 1);
    const cw = canvas.clientWidth || window.innerWidth;
    const ch = canvas.clientHeight || window.innerHeight;
    canvas.width = Math.round(cw * dpr);
    canvas.height = Math.round(ch * dpr);
    if (followGM && state && state.camera) fitCameraRect(state.camera);
    render();
  }

  function drawPoly(targetCtx, pts) {
    if (!pts || pts.length < 3) return;
    targetCtx.beginPath();
    targetCtx.moveTo(pts[0][0], pts[0][1]);
    for (let i = 1; i < pts.length; i++) targetCtx.lineTo(pts[i][0], pts[i][1]);
    targetCtx.closePath();
    targetCtx.fill();
  }

  // ---- Mirror GM Isometric 2.5D Encounter View natively on the browser canvas!
  function renderIso(cw, ch) {
    const iso = state.iso;
    const n = iso.n;
    const verts = iso.verts;
    const mats = iso.mats;
    const mMeta = state.meta;
    const upf = mMeta.units_per_ft || 6;
    ctx.fillStyle = mMeta.night ? '#0a1020' : '#0c111c';
    ctx.fillRect(0, 0, cw, ch);

    const tw = Math.min(cw / (n + 2.2), (ch * 1.45) / (n + 2.5), 42) * (iso.zoom || 1);
    const th = tw * 0.52;
    const ftZ = tw * 0.068;
    const ox = cw * 0.5, oy = ch * 0.23;

    const rotPt = (x, y) => {
      if (iso.rot === 1) return [n - y, x];
      if (iso.rot === 2) return [n - x, n - y];
      if (iso.rot === 3) return [y, n - x];
      return [x, y];
    };
    const proj = (gx, gy, z) => {
      const [rx, ry] = rotPt(gx, gy);
      return {
        x: ox + (rx - ry) * (tw * 0.5),
        y: oy + (rx + ry) * (th * 0.5) - (z - iso.base_min_ft) * ftZ,
      };
    };

    const order = [];
    for (let j = 0; j < n; j++) {
      for (let i = 0; i < n; i++) {
        const [rx, ry] = rotPt(i + 0.5, j + 0.5);
        order.push([rx + ry, i, j]);
      }
    }
    order.sort((a, b) => a[0] - b[0]);

    const matRGB = {
      water: [46, 122, 204], bank: [136, 120, 82],
      road: [74, 80, 92], road_paved: [74, 80, 92], road_cobble: [142, 132, 114], road_dirt: [138, 110, 74],
      bridge: [152, 108, 64], cliff: [114, 96, 82], stone: [132, 138, 146],
      snow: [216, 226, 238], grass: [82, 136, 66], park_grass: [122, 180, 88],
      town_turf: [104, 114, 72], forest: [56, 112, 62], farmland: [176, 158, 86], sand: [204, 186, 132],
    };

    for (const [, gx, gy] of order) {
      const h00 = verts[gy][gx], h10 = verts[gy][gx + 1], h11 = verts[gy + 1][gx + 1], h01 = verts[gy + 1][gx];
      const p00 = proj(gx, gy, h00), p10 = proj(gx + 1, gy, h10), p11 = proj(gx + 1, gy + 1, h11), p01 = proj(gx, gy + 1, h01);
      const sx = ((h10 - h00) + (h11 - h01)) * 0.5;
      const sy = ((h01 - h00) + (h11 - h10)) * 0.5;
      const ndotl = Math.max(0.55, Math.min(1.25, (1.0 - (sx + sy) * 0.05)));
      const [r, g, b] = matRGB[mats[gy][gx]] || matRGB.grass;
      ctx.beginPath();
      ctx.moveTo(p00.x, p00.y); ctx.lineTo(p10.x, p10.y); ctx.lineTo(p11.x, p11.y); ctx.lineTo(p01.x, p01.y);
      ctx.closePath();
      ctx.fillStyle = `rgb(${Math.round(r * ndotl)},${Math.round(g * ndotl)},${Math.round(b * ndotl)})`;
      ctx.fill();
      ctx.strokeStyle = 'rgba(15,23,42,0.22)'; ctx.lineWidth = 0.7; ctx.stroke();
    }

    // Tokens in Iso view
    for (const tk of (state.tokens || [])) {
      const cell = mMeta.cell || 30;
      const cxU = tk.x + (tk.size || 1) * cell * 0.5;
      const cyU = tk.y + (tk.size || 1) * cell * 0.5;
      const gx = (cxU / upf) / 5 - iso.origin_gx;
      const gy = (cyU / upf) / 5 - iso.origin_gy;
      if (gx < -0.5 || gx > n + 0.5 || gy < -0.5 || gy > n + 0.5) continue;
      const ix = Math.max(0, Math.min(n, Math.floor(gx)));
      const iy = Math.max(0, Math.min(n, Math.floor(gy)));
      const gz = verts[iy][ix];
      const alt = tk.altitude_ft || 0;
      const gp = proj(gx, gy, gz);
      const tp = proj(gx, gy, gz + alt);
      if (alt >= 1) {
        ctx.strokeStyle = '#fb923c'; ctx.setLineDash([3, 3]); ctx.lineWidth = 1.6;
        ctx.beginPath(); ctx.moveTo(gp.x, gp.y); ctx.lineTo(tp.x, tp.y); ctx.stroke();
        ctx.setLineDash([]);
      }
      ctx.beginPath(); ctx.arc(tp.x, tp.y - 10, 10, 0, Math.PI * 2);
      ctx.fillStyle = tk.color || '#3b82f6'; ctx.fill();
      ctx.strokeStyle = '#fff'; ctx.lineWidth = 2; ctx.stroke();
      ctx.fillStyle = '#fff'; ctx.font = 'bold 10px sans-serif'; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
      ctx.fillText(tk.initials || '?', tp.x, tp.y - 10);
    }

    // Synced 3D Ruler from GM Iso View
    if (iso.ruler_a && iso.ruler_b) {
      const [ax, ay, az] = iso.ruler_a;
      const [bx, by, bz] = iso.ruler_b;
      const pa = proj(ax + 0.5, ay + 0.5, az);
      const pb = proj(bx + 0.5, by + 0.5, bz);
      const pc = proj(bx + 0.5, by + 0.5, az);
      const xy = Math.hypot((bx - ax) * 5, (by - ay) * 5);
      const dz = bz - az;
      const d3 = Math.hypot(xy, dz);
      ctx.strokeStyle = 'rgba(56,189,248,0.8)'; ctx.setLineDash([4, 4]); ctx.lineWidth = 1.8;
      ctx.beginPath(); ctx.moveTo(pa.x, pa.y - 6); ctx.lineTo(pc.x, pc.y - 6); ctx.stroke();
      ctx.strokeStyle = '#fbbf24'; ctx.beginPath(); ctx.moveTo(pc.x, pc.y - 6); ctx.lineTo(pb.x, pb.y - 6); ctx.stroke();
      ctx.setLineDash([]);
      ctx.strokeStyle = '#38bdf8'; ctx.lineWidth = 2.6;
      ctx.beginPath(); ctx.moveTo(pa.x, pa.y - 6); ctx.lineTo(pb.x, pb.y - 6); ctx.stroke();
      const mx = (pa.x + pb.x) * 0.5, my = (pa.y + pb.y) * 0.5 - 16;
      const lbl = `3D: ${Math.round(d3)} ft (Z ${dz >= 0 ? '+' : ''}${Math.round(dz)} ft)`;
      ctx.font = 'bold 12px sans-serif';
      const lw = ctx.measureText(lbl).width + 14;
      ctx.fillStyle = 'rgba(15,23,42,0.92)'; ctx.fillRect(mx - lw * 0.5, my - 10, lw, 20);
      ctx.strokeStyle = '#38bdf8'; ctx.lineWidth = 1.2; ctx.strokeRect(mx - lw * 0.5, my - 10, lw, 20);
      ctx.fillStyle = '#f8fafc'; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
      ctx.fillText(lbl, mx, my);
    }
  }

  function render() {
    const dpr = Math.max(1, window.devicePixelRatio || 1);
    const cw = canvas.clientWidth || window.innerWidth;
    const ch = canvas.clientHeight || window.innerHeight;
    if (!state) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    if (state.iso && state.iso.active) {
      renderIso(cw, ch);
      return;
    }

    const m = state.meta;
    ctx.fillStyle = m.world_bg || (m.dark ? '#1b1f27' : '#f4efe4');
    ctx.fillRect(0, 0, cw, ch);

    ctx.save();
    ctx.translate(cw * 0.5, ch * 0.5);
    ctx.scale(cam.zoom, cam.zoom);
    ctx.translate(-cam.cx, -cam.cy);

    // 1. World Rivers & Painted Terrain Zones
    for (const rv of (state.rivers || [])) {
      if (!rv.pts || rv.pts.length < 2) continue;
      ctx.lineCap = 'round'; ctx.lineJoin = 'round';
      ctx.strokeStyle = '#3b82c4'; ctx.lineWidth = rv.width || 90;
      ctx.beginPath(); ctx.moveTo(rv.pts[0][0], rv.pts[0][1]);
      for (let i = 1; i < rv.pts.length; i++) ctx.lineTo(rv.pts[i][0], rv.pts[i][1]);
      ctx.stroke();
    }
    for (const tr of (state.terrains || [])) {
      if (!tr.pts || tr.pts.length < 2) continue;
      ctx.save();
      ctx.globalAlpha = 0.72;
      if (tr.mode === 'rect' && tr.pts.length >= 3) {
        ctx.fillStyle = tr.color || '#4d7c4f';
        drawPoly(ctx, tr.pts);
      } else {
        ctx.strokeStyle = tr.color || '#4d7c4f';
        ctx.lineCap = 'round'; ctx.lineJoin = 'round';
        ctx.lineWidth = tr.width || 90;
        ctx.beginPath(); ctx.moveTo(tr.pts[0][0], tr.pts[0][1]);
        for (let i = 1; i < tr.pts.length; i++) ctx.lineTo(tr.pts[i][0], tr.pts[i][1]);
        ctx.stroke();
      }
      ctx.restore();
    }

    // 2. Tactical Grid
    const cell = m.cell || 30;
    const stepPx = cell * cam.zoom;
    if (m.grid_type !== 'none' && stepPx >= 6) {
      const vl = cam.cx - (cw * 0.5) / cam.zoom, vr = cam.cx + (cw * 0.5) / cam.zoom;
      const vt = cam.cy - (ch * 0.5) / cam.zoom, vb = cam.cy + (ch * 0.5) / cam.zoom;
      ctx.lineWidth = 1 / cam.zoom;
      ctx.strokeStyle = m.dark ? 'rgba(255,255,255,0.09)' : 'rgba(90,70,40,0.16)';
      ctx.beginPath();
      for (let x = Math.floor(vl / cell) * cell; x <= vr; x += cell) { ctx.moveTo(x, vt); ctx.lineTo(x, vb); }
      for (let y = Math.floor(vt / cell) * cell; y <= vb; y += cell) { ctx.moveTo(vl, y); ctx.lineTo(vr, y); }
      ctx.stroke();
    }

    // 3. Roads
    for (const r of (state.roads || [])) {
      if (!r.pts || r.pts.length < 2) continue;
      ctx.lineCap = 'round'; ctx.lineJoin = 'round';
      ctx.strokeStyle = r.style === 'Dirt' ? '#6d5843' : '#3b4252';
      ctx.lineWidth = r.width || 60;
      ctx.beginPath(); ctx.moveTo(r.pts[0][0], r.pts[0][1]);
      for (let i = 1; i < r.pts.length; i++) ctx.lineTo(r.pts[i][0], r.pts[i][1]);
      ctx.stroke();
    }

    // 4. Hazards
    for (const hz of (state.hazards || [])) {
      const s = hz.size || cell * 2;
      ctx.fillStyle = hz.kind === 'fire' ? 'rgba(249,115,22,0.34)' : 'rgba(132,204,22,0.30)';
      ctx.strokeStyle = hz.kind === 'fire' ? '#f97316' : '#84cc16';
      ctx.lineWidth = 2 / cam.zoom;
      ctx.beginPath(); ctx.arc(hz.x + s * 0.5, hz.y + s * 0.5, s * 0.5, 0, Math.PI * 2);
      ctx.fill(); ctx.stroke();
    }

    // 5. Buildings
    for (const b of (state.buildings || [])) {
      ctx.save();
      ctx.translate(b.x + b.w * 0.5, b.y + b.h * 0.5);
      if (b.angle) ctx.rotate((b.angle * Math.PI) / 180);
      ctx.translate(-b.w * 0.5, -b.h * 0.5);
      ctx.fillStyle = b.open ? '#3b2f26' : (b.color || '#64748b');
      ctx.fillRect(0, 0, b.w, b.h);
      ctx.strokeStyle = '#1e2430'; ctx.lineWidth = 3 / cam.zoom; ctx.strokeRect(0, 0, b.w, b.h);
      if (b.label && !b.open && b.w * cam.zoom > 36) {
        ctx.fillStyle = '#ffffff';
        ctx.font = `bold ${Math.max(10, 12 / cam.zoom)}px sans-serif`;
        ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
        ctx.fillText(b.label, b.w * 0.5, b.h * 0.5);
      }
      if (b.status_tag && b.w * cam.zoom > 34) {
        if (b.status_tag === 'Looted') {
          ctx.fillStyle = 'rgba(15, 23, 42, 0.38)';
          ctx.fillRect(0, 0, b.w, b.h);
        }
        const stCol = b.status_tag === 'Safehouse' ? '#10b981' : (b.status_tag === 'Barricaded' ? '#f59e0b' : (b.status_tag === 'Cleared' ? '#38bdf8' : '#94a3b8'));
        ctx.fillStyle = stCol;
        ctx.font = `bold ${Math.max(8, 9 / cam.zoom)}px sans-serif`;
        ctx.textAlign = 'center'; ctx.textBaseline = 'bottom';
        ctx.fillText(String(b.status_tag).toUpperCase(), b.w * 0.5, b.h - 4 / cam.zoom);
      }
      ctx.restore();
    }

    // 6. Props, Fences, Doors/Walls, Strokes
    for (const pr of (state.props || [])) {
      ctx.save();
      ctx.translate(pr.x + pr.w * 0.5, pr.y + pr.h * 0.5);
      if (pr.rot) ctx.rotate((pr.rot * Math.PI) / 180);
      const isTree = String(pr.kind || '').toLowerCase().includes('tree');
      ctx.fillStyle = isTree ? 'rgba(34,94,46,0.9)' : '#8b5e34';
      if (isTree) { ctx.beginPath(); ctx.arc(0, 0, Math.min(pr.w, pr.h) * 0.45, 0, Math.PI * 2); ctx.fill(); }
      else { ctx.fillRect(-pr.w * 0.45, -pr.h * 0.45, pr.w * 0.9, pr.h * 0.9); }
      ctx.restore();
    }
    for (const f of (state.fences || [])) {
      if (!f.pts || f.pts.length < 2) continue;
      ctx.strokeStyle = '#8b6b4a'; ctx.lineWidth = 4 / cam.zoom;
      ctx.beginPath(); ctx.moveTo(f.pts[0][0], f.pts[0][1]);
      for (let i = 1; i < f.pts.length; i++) ctx.lineTo(f.pts[i][0], f.pts[i][1]);
      ctx.stroke();
    }
    for (const d of (state.doors || [])) {
      if (!d.pts || d.pts.length < 2) continue;
      ctx.lineCap = 'round';
      ctx.strokeStyle = d.is_door ? (d.is_open ? '#fde68a' : '#f59e0b') : (d.interactive ? '#38bdf8' : '#60a5fa');
      ctx.lineWidth = (d.is_open ? 2.5 : 5.5) / cam.zoom;
      ctx.beginPath(); ctx.moveTo(d.pts[0][0], d.pts[0][1]);
      for (let i = 1; i < d.pts.length; i++) ctx.lineTo(d.pts[i][0], d.pts[i][1]);
      ctx.stroke();
    }
    for (const st of (state.strokes || [])) {
      if (!st.pts || st.pts.length < 2) continue;
      ctx.strokeStyle = st.color || '#e2e8f0'; ctx.lineWidth = st.width || 3;
      ctx.beginPath(); ctx.moveTo(st.pts[0][0], st.pts[0][1]);
      for (let i = 1; i < st.pts.length; i++) ctx.lineTo(st.pts[i][0], st.pts[i][1]);
      ctx.stroke();
    }

    // 7. Tokens
    const statusCols = m.status_colors || {};
    for (const tk of (state.tokens || [])) {
      const sz = (tk.size || 1) * cell;
      const cx = tk.x + sz * 0.5, cy = tk.y + sz * 0.5;
      const r = Math.max(sz * 0.44, 15 / cam.zoom);
      ctx.save();
      ctx.beginPath(); ctx.arc(cx, cy, r, 0, Math.PI * 2);
      ctx.fillStyle = tk.color || '#3b82f6'; ctx.fill();
      ctx.lineWidth = (tk.player ? 2.8 : 2) / cam.zoom;
      ctx.strokeStyle = tk.player ? '#f8fafc' : '#111827'; ctx.stroke();
      ctx.fillStyle = '#ffffff';
      ctx.font = `bold ${Math.max(10, r * 0.85)}px sans-serif`;
      ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
      ctx.fillText(tk.initials || '?', cx, cy);
      (tk.statuses || []).slice(0, 5).forEach((sn, idx) => {
        const a = -Math.PI * 0.25 + idx * 0.52;
        ctx.beginPath(); ctx.arc(cx + Math.cos(a) * r, cy + Math.sin(a) * r, 4 / cam.zoom, 0, Math.PI * 2);
        ctx.fillStyle = statusCols[sn] || '#ffffff'; ctx.fill();
      });
      if (tk.name) {
        ctx.font = `bold ${11 / cam.zoom}px sans-serif`;
        ctx.fillStyle = 'rgba(255,255,255,0.92)';
        ctx.fillText(tk.name, cx, cy + r + 11 / cam.zoom);
      }
      if (tk.altitude_ft && Math.abs(tk.altitude_ft) >= 1) {
        ctx.font = `bold ${10 / cam.zoom}px monospace`;
        ctx.fillStyle = '#fde68a';
        ctx.fillText(`+${Math.round(tk.altitude_ft)}ft`, cx, cy - r - 8 / cam.zoom);
      }
      ctx.restore();
    }

    // 8. Public Pins + Night Mode + Dynamic Lights
    for (const pin of (state.pins || [])) {
      ctx.fillStyle = pin.color || '#38bdf8';
      ctx.beginPath(); ctx.arc(pin.x, pin.y, 8 / cam.zoom, 0, Math.PI * 2); ctx.fill();
      ctx.fillStyle = '#f8fafc'; ctx.font = `bold ${11 / cam.zoom}px sans-serif`; ctx.textAlign = 'center';
      ctx.fillText(pin.title, pin.x, pin.y - 13 / cam.zoom);
    }
    if (m.night) {
      const vl = cam.cx - (cw * 0.6) / cam.zoom, vt = cam.cy - (ch * 0.6) / cam.zoom;
      ctx.fillStyle = 'rgba(10, 20, 70, 0.48)';
      ctx.fillRect(vl, vt, (cw * 1.2) / cam.zoom, (ch * 1.2) / cam.zoom);
    }
    for (const lt of ((state.vision && state.vision.lights) || [])) {
      if (!lt.poly || lt.poly.length < 3) continue;
      const grad = ctx.createRadialGradient(lt.cx, lt.cy, 2, lt.cx, lt.cy, lt.r || 120);
      grad.addColorStop(0, m.night ? 'rgba(254,240,138,0.34)' : 'rgba(254,240,138,0.18)');
      grad.addColorStop(1, 'rgba(254,240,138,0)');
      ctx.fillStyle = grad; drawPoly(ctx, lt.poly);
    }
    ctx.restore();

    // 9. Exact destination-out Fog of War
    if (m.fog_on) {
      const fog = m.fog_alpha || 140;
      const mem = Math.round(fog * 150 / 255);
      const top = Math.round(255 * (1 - (1 - fog / 255) / Math.max(0.01, (1 - mem / 255))));
      if (fogCanvas.width !== cw || fogCanvas.height !== ch) {
        fogCanvas.width = cw; fogCanvas.height = ch;
        fogTopCanvas.width = cw; fogTopCanvas.height = ch;
      }
      const showPolys = (state.vision && state.vision.show) || [];
      const expPolys = (state.vision && state.vision.explored) || [];
      const paintFog = (fctx, alpha, holes) => {
        fctx.setTransform(1, 0, 0, 1, 0, 0);
        fctx.globalCompositeOperation = 'source-over';
        fctx.clearRect(0, 0, cw, ch);
        fctx.fillStyle = `rgba(5, 6, 10, ${alpha / 255})`;
        fctx.fillRect(0, 0, cw, ch);
        if (holes.length) {
          fctx.globalCompositeOperation = 'destination-out';
          fctx.fillStyle = '#000';
          fctx.translate(cw * 0.5, ch * 0.5);
          fctx.scale(cam.zoom, cam.zoom);
          fctx.translate(-cam.cx, -cam.cy);
          for (const poly of holes) drawPoly(fctx, poly);
        }
      };
      if (m.remember) {
        paintFog(fogCtx, mem, showPolys);
        paintFog(fogTopCtx, top, expPolys.concat(showPolys));
        ctx.drawImage(fogCanvas, 0, 0);
        ctx.drawImage(fogTopCanvas, 0, 0);
      } else {
        paintFog(fogCtx, fog, showPolys);
        ctx.drawImage(fogCanvas, 0, 0);
      }
    }

    // 10. Overlays (Chalk, AoE Template, DM Ruler, Local Player Ruler, Laser Pointer, Pings)
    ctx.save();
    ctx.translate(cw * 0.5, ch * 0.5);
    ctx.scale(cam.zoom, cam.zoom);
    ctx.translate(-cam.cx, -cam.cy);

    const ov = state.overlays || {};
    const allChalk = (ov.chalk || []).concat(localChalk ? [{ color: '#facc15', width: 3, pts: localChalk }] : []);
    for (const chSt of allChalk) {
      if (!chSt.pts || chSt.pts.length < 2) continue;
      ctx.strokeStyle = chSt.color || '#facc15';
      ctx.lineWidth = (chSt.width || 3) / cam.zoom;
      ctx.lineCap = 'round'; ctx.lineJoin = 'round';
      ctx.beginPath(); ctx.moveTo(chSt.pts[0][0], chSt.pts[0][1]);
      for (let i = 1; i < chSt.pts.length; i++) ctx.lineTo(chSt.pts[i][0], chSt.pts[i][1]);
      ctx.stroke();
    }

    if (ov.template) {
      const tp = ov.template;
      const rU = (tp.size_ft || 20) * (m.units_per_ft || 6);
      ctx.save();
      ctx.fillStyle = 'rgba(239, 68, 68, 0.25)';
      ctx.strokeStyle = tp.color || '#ef4444';
      ctx.lineWidth = 2.4 / cam.zoom;
      if (tp.shape === 'Cube' || tp.shape === 'Square') {
        ctx.fillRect(tp.x1 - rU * 0.5, tp.y1 - rU * 0.5, rU, rU);
        ctx.strokeRect(tp.x1 - rU * 0.5, tp.y1 - rU * 0.5, rU, rU);
      } else if (tp.shape === 'Cone') {
        const ang = Math.atan2(tp.y2 - tp.y1, tp.x2 - tp.x1);
        ctx.beginPath();
        ctx.moveTo(tp.x1, tp.y1);
        ctx.arc(tp.x1, tp.y1, rU, ang - 0.46, ang + 0.46);
        ctx.closePath();
        ctx.fill(); ctx.stroke();
      } else if (tp.shape === 'Line') {
        ctx.lineWidth = Math.max(5 * (m.units_per_ft || 6), 12 / cam.zoom);
        ctx.strokeStyle = 'rgba(239, 68, 68, 0.35)';
        ctx.beginPath(); ctx.moveTo(tp.x1, tp.y1); ctx.lineTo(tp.x2, tp.y2); ctx.stroke();
      } else {
        ctx.beginPath(); ctx.arc(tp.x1, tp.y1, rU, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
      }
      ctx.restore();
    }

    const drawRulerLine = (x1, y1, x2, y2, col) => {
      ctx.strokeStyle = col; ctx.lineWidth = 3 / cam.zoom;
      ctx.setLineDash([8 / cam.zoom, 6 / cam.zoom]);
      ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
      ctx.setLineDash([]);
      const upf = m.units_per_ft || 6;
      const distFt = Math.hypot(x2 - x1, y2 - y1) / upf;
      const lbl = m.unit === 'inches' ? `${(distFt / 5).toFixed(1)}"` : `${Math.round(distFt)} ft`;
      const mx = (x1 + x2) * 0.5, my = (y1 + y2) * 0.5 - 14 / cam.zoom;
      ctx.font = `bold ${12 / cam.zoom}px sans-serif`;
      ctx.fillStyle = '#0f172a';
      ctx.textAlign = 'center';
      ctx.fillText(lbl, mx + 1 / cam.zoom, my + 1 / cam.zoom);
      ctx.fillStyle = col;
      ctx.fillText(lbl, mx, my);
    };
    if (ov.ruler) drawRulerLine(ov.ruler[0], ov.ruler[1], ov.ruler[2], ov.ruler[3], '#f59e0b');
    if (localRuler) drawRulerLine(localRuler.x1, localRuler.y1, localRuler.x2, localRuler.y2, '#38bdf8');

    if (ov.pointer) {
      const [px, py] = ov.pointer;
      ctx.fillStyle = 'rgba(239, 68, 68, 0.88)';
      ctx.beginPath(); ctx.arc(px, py, 8 / cam.zoom, 0, Math.PI * 2); ctx.fill();
    }

    const now = performance.now();
    pings = pings.filter(pg => now - pg.t0 < 2200);
    for (const pg of pings) {
      const t = (now - pg.t0) / 2200;
      const rad = (10 + t * 55) / cam.zoom;
      ctx.strokeStyle = pg.color; ctx.globalAlpha = Math.max(0, 1 - t);
      ctx.lineWidth = 3 / cam.zoom;
      ctx.beginPath(); ctx.arc(pg.x, pg.y, rad, 0, Math.PI * 2); ctx.stroke();
      ctx.globalAlpha = 1;
    }
    ctx.restore();

    if (pings.length > 0) requestAnimationFrame(render);
  }

  // ---- UI Events
  btnJoin.addEventListener('click', () => connect(inpName.value.trim() || 'Player', inpPass.value));
  inpPass.addEventListener('keydown', e => { if (e.key === 'Enter') btnJoin.click(); });
  inpName.addEventListener('keydown', e => { if (e.key === 'Enter') inpPass.focus(); });

  function jumpToGmCamera() {
    if (state && (state.gm_camera || state.camera)) {
      fitCameraRect(state.gm_camera || state.camera);
      scheduleRender();
    }
    if (ws && ws.readyState === 1) {
      ws.send(JSON.stringify({ type: 'jump_to_gm' }));
    }
  }

  btnGoGm.addEventListener('click', () => {
    jumpToGmCamera();
    showToast('Jumped to GM screen location.');
  });

  btnFollow.addEventListener('click', () => {
    followGM = !followGM;
    btnFollow.classList.toggle('active', followGM);
    if (followGM) {
      jumpToGmCamera();
      showToast('Following GM camera.');
    } else {
      showToast("Free Camera — click 'Follow GM' or 'Go to GM' to return.");
    }
  });

  window.addEventListener('keydown', e => {
    if (e.target && ['INPUT', 'TEXTAREA', 'SELECT'].includes(e.target.tagName)) return;
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key === 'g' || e.key === 'G') {
      jumpToGmCamera();
      showToast('Jumped to GM screen location.');
    } else if (e.key === 'f' || e.key === 'F') {
      btnFollow.click();
    }
  });
  toolPan.addEventListener('click', () => setTool('pan'));
  toolRuler.addEventListener('click', () => setTool('ruler'));
  toolPing.addEventListener('click', () => setTool('ping'));
  toolMove.addEventListener('click', () => setTool('move'));
  toolDoor.addEventListener('click', () => setTool('door'));
  toolChalk.addEventListener('click', () => setTool('chalk'));

  document.getElementById('btn-drawer').addEventListener('click', () => drawer.classList.toggle('hidden'));
  document.getElementById('btn-close-drawer').addEventListener('click', () => drawer.classList.add('hidden'));

  document.querySelectorAll('.drawer .tab-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      const target = btn.dataset.tab;
      if (!target) return;
      document.querySelectorAll('.drawer .tab-btn').forEach(b => b.classList.toggle('active', b === btn));
      ['sheet', 'feed', 'rules'].forEach(k => {
        document.getElementById(`tab-${k}`).classList.toggle('hidden', k !== target);
      });
    });
  });

  // ---- Remote Character Creator Modal (LAN / UPnP / Online Relay)
  const creatorModal = document.getElementById('creator-modal');
  const ccSystem = document.getElementById('cc-system');
  const ccName = document.getElementById('cc-name');
  const ccInitials = document.getElementById('cc-initials');
  const ccColor = document.getElementById('cc-color');
  const ccTabGuided = document.getElementById('cc-tab-guided');
  const ccTabBlank = document.getElementById('cc-tab-blank');
  const ccGuidedBody = document.getElementById('cc-guided-body');
  const ccBlankBody = document.getElementById('cc-blank-body');
  const ccErr = document.getElementById('cc-err');
  const btnCcSubmit = document.getElementById('btn-cc-submit');

  let creatorOptions = null;
  let creatorPendingOpen = false;
  let ccMode = 'guided';
  let ccManualInitials = false;
  let ccState = {};

  function autoInitials(name) {
    const parts = String(name || '').trim().split(/\s+/).filter(Boolean);
    if (!parts.length) return '';
    if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
    return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
  }

  function closeCreatorModal() {
    creatorModal.classList.add('hidden');
    ccErr.classList.add('hidden');
  }

  function openCreatorModal() {
    if (!ws || ws.readyState !== 1) {
      showToast('Not connected to session yet.');
      return;
    }
    ccManualInitials = false;
    ccName.value = (session && session.name) ? session.name : '';
    ccInitials.value = autoInitials(ccName.value);
    ccErr.classList.add('hidden');
    btnCcSubmit.disabled = false;
    btnCcSubmit.textContent = 'Submit to GM for Approval';
    if (creatorOptions && creatorOptions.systems && creatorOptions.systems.length) {
      renderCreatorModal();
      // Also silently refresh options in case GM switched rulesets
      ws.send(JSON.stringify({ type: 'get_creator_options' }));
    } else {
      creatorPendingOpen = true;
      creatorModal.classList.remove('hidden');
      ccGuidedBody.innerHTML = '<div class="empty-msg">Loading TTRPG ruleset options from GM…</div>';
      ws.send(JSON.stringify({ type: 'get_creator_options' }));
    }
  }

  function getSelectedSysEntry() {
    const list = (creatorOptions && creatorOptions.systems) || [];
    return list.find(s => s.name === ccSystem.value) || list[0] || { name: 'Contagion', layout: 'contagion', options: {} };
  }

  function setCreatorMode(mode) {
    ccMode = mode;
    ccTabGuided.classList.toggle('active', mode === 'guided');
    ccTabBlank.classList.toggle('active', mode === 'blank');
    ccGuidedBody.classList.toggle('hidden', mode !== 'guided');
    ccBlankBody.classList.toggle('hidden', mode !== 'blank');
  }

  function renderCreatorModal() {
    const opts = creatorOptions || { active_system: 'Contagion', systems: [] };
    const systems = opts.systems || [];
    const activeSys = (state && state.meta && state.meta.ruleset) || opts.active_system || (systems[0] && systems[0].name) || 'Contagion';
    ccSystem.innerHTML = systems.map(s =>
      `<option value="${escapeHtml(s.name)}" ${s.name === activeSys ? 'selected' : ''}>${escapeHtml(s.name)}</option>`
    ).join('');
    setCreatorMode('guided');
    renderCreatorSystemPage();
    creatorModal.classList.remove('hidden');
  }

  function initContagionStats(jobObj) {
    const prim = new Set((jobObj && jobObj.primary_stats) || []);
    return {
      brawn: prim.has('brawn') ? 3 : 1,
      agility: prim.has('agility') ? 3 : 1,
      wits: prim.has('wits') ? 3 : 1,
      grit: prim.has('grit') ? 3 : 1,
    };
  }

  function renderCreatorSystemPage() {
    const entry = getSelectedSysEntry();
    const layout = entry.layout || 'generic';
    const o = entry.options || {};

    if (layout === 'contagion') {
      const jobs = o.jobs || [];
      const backpacks = o.backpacks || ['None', 'Small Daypack (3×3)', 'Hiking Pack (4×4)', 'Military Ruck (6×4 · Brawn +1)'];
      const curJob = jobs.find(j => j.name === ccState.job) || jobs[0] || { name: 'Survivor', bonus: '', primary_stats: [], tier_locations: [], tier_gear: [], starting_gear: [] };
      if (ccState._layout !== 'contagion' || !ccState.stats) {
        ccState = {
          _layout: 'contagion',
          job: curJob.name,
          tier_index: 1,
          backpack_index: 0,
          stats: initContagionStats(curJob),
        };
      }
      const activeJob = jobs.find(j => j.name === ccState.job) || curJob;
      const prim = new Set(activeJob.primary_stats || []);
      const tIdx = ccState.tier_index ?? 1;
      const locTxt = (activeJob.tier_locations && activeJob.tier_locations[tIdx]) || 'Unknown';
      const gearArr = (activeJob.tier_gear && activeJob.tier_gear[tIdx]) || activeJob.starting_gear || [];
      const gearTxt = gearArr.join(', ') || 'Basic supplies';

      let spent = 0;
      ['brawn', 'agility', 'wits', 'grit'].forEach(k => {
        const base = prim.has(k) ? 1 : 0;
        spent += Math.max(0, (ccState.stats[k] || 0) - base);
      });
      const rem = 6 - spent;
      const br = ccState.stats.brawn || 0;
      const ag = ccState.stats.agility || 0;
      const ptsCls = rem === 0 ? '' : (rem > 0 ? 'warn' : 'over');

      ccGuidedBody.innerHTML =
        `<label class="c-field"><span>Job Background</span>` +
        `<select id="cc-cg-job">${jobs.map(j => `<option value="${escapeHtml(j.name)}" ${j.name === activeJob.name ? 'selected' : ''}>${escapeHtml(j.name)}</option>`).join('')}</select></label>` +
        `<div class="cc-preview-box">` +
        `<div class="cc-preview-perk"><strong>Job Perk:</strong> ${escapeHtml(activeJob.bonus || '—')}</div>` +
        `<div class="cc-preview-gear"><strong>Start:</strong> ${escapeHtml(locTxt)} &nbsp;|&nbsp; <strong>Gear:</strong> ${escapeHtml(gearTxt)}</div>` +
        `</div>` +
        `<label class="c-field"><span>Starting Tier</span><div class="cc-inline-row">` +
        `<select id="cc-cg-tier">` +
        ['Tier 1: Poor', 'Tier 2: Standard', 'Tier 3: Prepared', 'Tier 4: Specialist'].map((lbl, i) => `<option value="${i}" ${i === tIdx ? 'selected' : ''}>${lbl}</option>`).join('') +
        `</select><button id="cc-cg-roll-tier" class="hud-btn" type="button">Roll 1d4</button></div></label>` +
        `<label class="c-field"><span>Backpack</span><select id="cc-cg-pack">` +
        backpacks.map((bp, i) => `<option value="${i}" ${i === (ccState.backpack_index || 0) ? 'selected' : ''}>${escapeHtml(bp)}</option>`).join('') +
        `</select></label>` +
        `<div class="section-lbl">Core Stats (Job +1 to 2 Primary + 6 Free Pts, Cap +4)</div>` +
        `<div class="cc-points-bar ${ptsCls}">Free Points Remaining: ${rem} / 6 &nbsp;|&nbsp; Max HP: ${10 + 2 * br} &nbsp;|&nbsp; Move: ${5 + Math.floor(ag / 2)} sq</div>` +
        `<div class="cc-stat-grid">` +
        [['brawn', 'Brawn'], ['agility', 'Agility'], ['wits', 'Wits'], ['grit', 'Grit']].map(([k, lb]) =>
          `<div class="cc-stepper"><span class="cc-stepper-lbl">${lb}${prim.has(k) ? '<small>★+1</small>' : ''}</span>` +
          `<div class="cc-stepper-ctrl">` +
          `<button class="cc-step-btn" data-stat="${k}" data-delta="-1" type="button">−</button>` +
          `<span class="cc-stepper-val">+${ccState.stats[k]}</span>` +
          `<button class="cc-step-btn" data-stat="${k}" data-delta="1" type="button">+</button>` +
          `</div></div>`
        ).join('') +
        `</div>` +
        `<button id="cc-cg-reset" class="hud-btn" type="button">Reset to Job Primary (+1/+1) + Balanced 6 Pts</button>`;

      document.getElementById('cc-cg-job').addEventListener('change', e => {
        ccState.job = e.target.value;
        const nj = jobs.find(j => j.name === ccState.job) || curJob;
        ccState.stats = initContagionStats(nj);
        renderCreatorSystemPage();
      });
      document.getElementById('cc-cg-tier').addEventListener('change', e => {
        ccState.tier_index = parseInt(e.target.value, 10) || 0;
        renderCreatorSystemPage();
      });
      document.getElementById('cc-cg-roll-tier').addEventListener('click', () => {
        ccState.tier_index = Math.floor(Math.random() * 4);
        renderCreatorSystemPage();
      });
      document.getElementById('cc-cg-pack').addEventListener('change', e => {
        ccState.backpack_index = parseInt(e.target.value, 10) || 0;
      });
      ccGuidedBody.querySelectorAll('.cc-step-btn').forEach(btn => {
        btn.addEventListener('click', () => {
          const k = btn.dataset.stat;
          const d = parseInt(btn.dataset.delta, 10) || 0;
          ccState.stats[k] = Math.max(0, Math.min(4, (ccState.stats[k] || 0) + d));
          renderCreatorSystemPage();
        });
      });
      document.getElementById('cc-cg-reset').addEventListener('click', () => {
        ccState.stats = initContagionStats(activeJob);
        renderCreatorSystemPage();
      });
      return;
    }

    if (layout === 'dnd5e') {
      const classes = (o.classes || []).map(c => c.name);
      const bgs = o.backgrounds || ['Folk Hero'];
      if (ccState._layout !== 'dnd5e') {
        ccState = {
          _layout: 'dnd5e',
          class_name: classes[0] || 'Fighter',
          background: bgs[0] || 'Folk Hero',
          level: 1,
          abilities: { str: 15, dex: 14, con: 13, int: 12, wis: 10, cha: 8 },
        };
      }
      ccGuidedBody.innerHTML =
        `<div class="cc-stat-grid">` +
        `<label class="c-field"><span>Class</span><select id="cc-d5-cls">${(classes.length ? classes : ['Fighter']).map(c => `<option ${c === ccState.class_name ? 'selected' : ''}>${escapeHtml(c)}</option>`).join('')}</select></label>` +
        `<label class="c-field"><span>Background</span><select id="cc-d5-bg">${bgs.map(b => `<option ${b === ccState.background ? 'selected' : ''}>${escapeHtml(b)}</option>`).join('')}</select></label>` +
        `</div>` +
        `<label class="c-field"><span>Level</span><input id="cc-d5-lvl" type="number" min="1" max="20" value="${ccState.level}" /></label>` +
        `<div class="section-lbl">Ability Scores</div>` +
        `<div class="cc-stat-grid-3">` +
        [['str', 'STR'], ['dex', 'DEX'], ['con', 'CON'], ['int', 'INT'], ['wis', 'WIS'], ['cha', 'CHA']].map(([k, lb]) =>
          `<label class="c-field"><span>${lb}</span><input type="number" min="3" max="20" data-ab="${k}" value="${ccState.abilities[k]}" /></label>`
        ).join('') +
        `</div>` +
        `<div class="cc-inline-row"><button id="cc-d5-std" class="hud-btn flex-1" type="button">Standard Array (15–8)</button>` +
        `<button id="cc-d5-roll" class="hud-btn flex-1" type="button">Roll 4d6 Drop Lowest</button></div>`;
      document.getElementById('cc-d5-cls').addEventListener('change', e => { ccState.class_name = e.target.value; });
      document.getElementById('cc-d5-bg').addEventListener('change', e => { ccState.background = e.target.value; });
      document.getElementById('cc-d5-lvl').addEventListener('change', e => { ccState.level = Math.max(1, Math.min(20, parseInt(e.target.value, 10) || 1)); });
      ccGuidedBody.querySelectorAll('[data-ab]').forEach(inp => {
        inp.addEventListener('change', () => { ccState.abilities[inp.dataset.ab] = Math.max(3, Math.min(20, parseInt(inp.value, 10) || 10)); });
      });
      document.getElementById('cc-d5-std').addEventListener('click', () => {
        ccState.abilities = { str: 15, dex: 14, con: 13, int: 12, wis: 10, cha: 8 };
        renderCreatorSystemPage();
      });
      document.getElementById('cc-d5-roll').addEventListener('click', () => {
        ['str', 'dex', 'con', 'int', 'wis', 'cha'].forEach(k => {
          const r = [0, 0, 0, 0].map(() => 1 + Math.floor(Math.random() * 6)).sort((a, b) => b - a);
          ccState.abilities[k] = r[0] + r[1] + r[2];
        });
        renderCreatorSystemPage();
      });
      return;
    }

    if (layout === 'opr') {
      const units = o.unit_types || [];
      if (ccState._layout !== 'opr') {
        const u0 = units[0] || { name: 'Infantry Squad', quality: 4, defense: 4, tough: 1, models: 5 };
        ccState = { _layout: 'opr', preset: u0.name, quality: u0.quality, defense: u0.defense, tough: u0.tough, models: u0.models };
      }
      ccGuidedBody.innerHTML =
        `<label class="c-field"><span>Unit Preset</span><select id="cc-opr-pre">${(units.length ? units : [{ name: 'Unit' }]).map(u => `<option value="${escapeHtml(u.name)}" ${u.name === ccState.preset ? 'selected' : ''}>${escapeHtml(u.name)}</option>`).join('')}</select></label>` +
        `<div class="cc-stat-grid">` +
        `<label class="c-field"><span>Quality (+)</span><input id="cc-opr-q" type="number" min="2" max="6" value="${ccState.quality}" /></label>` +
        `<label class="c-field"><span>Defense (+)</span><input id="cc-opr-d" type="number" min="2" max="6" value="${ccState.defense}" /></label>` +
        `<label class="c-field"><span>Tough</span><input id="cc-opr-t" type="number" min="1" max="24" value="${ccState.tough}" /></label>` +
        `<label class="c-field"><span>Models</span><input id="cc-opr-m" type="number" min="1" max="30" value="${ccState.models}" /></label>` +
        `</div>`;
      document.getElementById('cc-opr-pre').addEventListener('change', e => {
        const u = units.find(x => x.name === e.target.value);
        ccState.preset = e.target.value;
        if (u) { ccState.quality = u.quality; ccState.defense = u.defense; ccState.tough = u.tough; ccState.models = u.models; }
        renderCreatorSystemPage();
      });
      document.getElementById('cc-opr-q').addEventListener('change', e => { ccState.quality = parseInt(e.target.value, 10) || 4; });
      document.getElementById('cc-opr-d').addEventListener('change', e => { ccState.defense = parseInt(e.target.value, 10) || 4; });
      document.getElementById('cc-opr-t').addEventListener('change', e => { ccState.tough = parseInt(e.target.value, 10) || 1; });
      document.getElementById('cc-opr-m').addEventListener('change', e => { ccState.models = parseInt(e.target.value, 10) || 5; });
      return;
    }

    if (layout === 'pf2e') {
      const ancs = o.ancestries || [{ name: 'Human', hp: 8, speed: 25 }];
      const clss = o.classes || [{ name: 'Fighter', hp_per_lvl: 10 }];
      if (ccState._layout !== 'pf2e') {
        ccState = { _layout: 'pf2e', ancestry: ancs[0].name, class_name: clss[0].name, level: 1, abilities: { str: 3, dex: 1, con: 1, int: 0, wis: 1, cha: 0 } };
      }
      const aObj = ancs.find(x => x.name === ccState.ancestry) || ancs[0];
      const cObj = clss.find(x => x.name === ccState.class_name) || clss[0];
      const hpPrev = Math.max(1, (aObj.hp || 8) + ccState.level * ((cObj.hp_per_lvl || 10) + (ccState.abilities.con || 0)));
      ccGuidedBody.innerHTML =
        `<div class="cc-stat-grid">` +
        `<label class="c-field"><span>Ancestry</span><select id="cc-pf-anc">${ancs.map(a => `<option ${a.name === ccState.ancestry ? 'selected' : ''}>${escapeHtml(a.name)}</option>`).join('')}</select></label>` +
        `<label class="c-field"><span>Class</span><select id="cc-pf-cls">${clss.map(c => `<option ${c.name === ccState.class_name ? 'selected' : ''}>${escapeHtml(c.name)}</option>`).join('')}</select></label>` +
        `</div>` +
        `<label class="c-field"><span>Level</span><input id="cc-pf-lvl" type="number" min="1" max="20" value="${ccState.level}" /></label>` +
        `<div class="cc-points-bar">Max HP: ${hpPrev} &nbsp;|&nbsp; Speed: ${aObj.speed || 25} ft</div>` +
        `<div class="cc-stat-grid-3">` +
        [['str', 'STR'], ['dex', 'DEX'], ['con', 'CON'], ['int', 'INT'], ['wis', 'WIS'], ['cha', 'CHA']].map(([k, lb]) =>
          `<label class="c-field"><span>${lb}</span><input type="number" min="-1" max="5" data-pf="${k}" value="${ccState.abilities[k]}" /></label>`
        ).join('') +
        `</div>`;
      document.getElementById('cc-pf-anc').addEventListener('change', e => { ccState.ancestry = e.target.value; renderCreatorSystemPage(); });
      document.getElementById('cc-pf-cls').addEventListener('change', e => { ccState.class_name = e.target.value; renderCreatorSystemPage(); });
      document.getElementById('cc-pf-lvl').addEventListener('change', e => { ccState.level = Math.max(1, Math.min(20, parseInt(e.target.value, 10) || 1)); renderCreatorSystemPage(); });
      ccGuidedBody.querySelectorAll('[data-pf]').forEach(inp => {
        inp.addEventListener('change', () => { ccState.abilities[inp.dataset.pf] = Math.max(-1, Math.min(5, parseInt(inp.value, 10) || 0)); renderCreatorSystemPage(); });
      });
      return;
    }

    if (layout === 'brp') {
      const occs = (o.occupations || []).map(x => x.name);
      if (ccState._layout !== 'brp') {
        ccState = {
          _layout: 'brp',
          occupation: occs[0] || 'Private Investigator',
          characteristics: { str: 50, con: 50, siz: 55, dex: 55, app: 50, int: 60, pow: 55, edu: 65 },
        };
      }
      ccGuidedBody.innerHTML =
        `<label class="c-field"><span>Occupation</span><select id="cc-brp-occ">${(occs.length ? occs : ['Private Investigator']).map(nm => `<option ${nm === ccState.occupation ? 'selected' : ''}>${escapeHtml(nm)}</option>`).join('')}</select></label>` +
        `<div class="section-lbl">Characteristics (d100 Scale)</div>` +
        `<div class="cc-stat-grid-4">` +
        [['str', 'STR'], ['con', 'CON'], ['siz', 'SIZ'], ['dex', 'DEX'], ['app', 'APP'], ['int', 'INT'], ['pow', 'POW'], ['edu', 'EDU']].map(([k, lb]) =>
          `<label class="c-field"><span>${lb}</span><input type="number" min="15" max="95" data-brp="${k}" value="${ccState.characteristics[k]}" /></label>`
        ).join('') +
        `</div>` +
        `<button id="cc-brp-roll" class="hud-btn" type="button">Roll Classic BRP (3d6×5 / 2d6+6×5)</button>`;
      document.getElementById('cc-brp-occ').addEventListener('change', e => { ccState.occupation = e.target.value; });
      ccGuidedBody.querySelectorAll('[data-brp]').forEach(inp => {
        inp.addEventListener('change', () => { ccState.characteristics[inp.dataset.brp] = Math.max(15, Math.min(95, parseInt(inp.value, 10) || 50)); });
      });
      document.getElementById('cc-brp-roll').addEventListener('click', () => {
        const d6 = () => 1 + Math.floor(Math.random() * 6);
        ['str', 'con', 'siz', 'dex', 'app', 'int', 'pow', 'edu'].forEach(k => {
          ccState.characteristics[k] = (k === 'siz' || k === 'int' || k === 'edu') ? (d6() + d6() + 6) * 5 : (d6() + d6() + d6()) * 5;
        });
        renderCreatorSystemPage();
      });
      return;
    }

    // Generic fallback
    if (ccState._layout !== 'generic') {
      ccState = { _layout: 'generic', role: 'Hero / Unit', hp_max: 10 };
    }
    ccGuidedBody.innerHTML =
      `<label class="c-field"><span>Class / Role</span><input id="cc-gen-role" type="text" maxlength="40" value="${escapeHtml(ccState.role)}" /></label>` +
      `<label class="c-field"><span>Max HP / Wounds</span><input id="cc-gen-hp" type="number" min="1" max="999" value="${ccState.hp_max}" /></label>`;
    document.getElementById('cc-gen-role').addEventListener('input', e => { ccState.role = e.target.value; });
    document.getElementById('cc-gen-hp').addEventListener('change', e => { ccState.hp_max = Math.max(1, Math.min(999, parseInt(e.target.value, 10) || 10)); });
  }

  document.getElementById('btn-create-char').addEventListener('click', openCreatorModal);
  document.getElementById('btn-drawer-new-char').addEventListener('click', openCreatorModal);
  document.getElementById('btn-close-creator').addEventListener('click', closeCreatorModal);
  document.getElementById('btn-cc-cancel').addEventListener('click', closeCreatorModal);
  creatorModal.addEventListener('click', e => { if (e.target === creatorModal) closeCreatorModal(); });
  ccTabGuided.addEventListener('click', () => setCreatorMode('guided'));
  ccTabBlank.addEventListener('click', () => setCreatorMode('blank'));
  ccSystem.addEventListener('change', () => { ccState = {}; renderCreatorSystemPage(); });
  ccName.addEventListener('input', () => {
    if (!ccManualInitials) ccInitials.value = autoInitials(ccName.value);
  });
  ccInitials.addEventListener('input', () => { ccManualInitials = ccInitials.value.trim().length > 0; });

  btnCcSubmit.addEventListener('click', () => {
    if (!ws || ws.readyState !== 1) {
      ccErr.textContent = 'Not connected to the GM session.';
      ccErr.classList.remove('hidden');
      return;
    }
    const name = ccName.value.trim();
    if (!name) {
      ccErr.textContent = 'Please enter a character name.';
      ccErr.classList.remove('hidden');
      ccName.focus();
      return;
    }
    ccErr.classList.add('hidden');
    const payload = Object.assign({}, ccState, {
      type: 'create_character',
      ruleset: ccSystem.value,
      name,
      initials: ccInitials.value.trim() || autoInitials(name),
      color: ccColor.value || '#3b82f6',
      mode: ccMode,
    });
    delete payload._layout;
    btnCcSubmit.disabled = true;
    btnCcSubmit.textContent = 'Submitting…';
    ws.send(JSON.stringify(payload));
  });

  sheetSelect.addEventListener('change', () => { selectedSheetId = sheetSelect.value; renderSheetTab(); });

  document.querySelectorAll('.dice-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      if (ws && ws.readyState === 1) ws.send(JSON.stringify({ type: 'roll_dice', formula: btn.dataset.die }));
    });
  });
  document.getElementById('btn-roll-custom').addEventListener('click', () => {
    const f = document.getElementById('inp-formula').value.trim();
    if (f && ws && ws.readyState === 1) ws.send(JSON.stringify({ type: 'roll_dice', formula: f }));
  });

  const WEB_ZOOM_MIN = 3e-5;
  const WEB_ZOOM_MAX = 8.0;

  canvas.addEventListener('wheel', e => {
    e.preventDefault();
    let dy = e.deltaY;
    if (e.deltaMode === 1) dy *= 32;
    else if (e.deltaMode === 2) dy *= 320;
    if (!dy) return;
    if (followGM) {
      followGM = false; btnFollow.classList.remove('active');
      showToast("Free Camera — click 'Follow GM' to re-sync.");
    }
    const rect = canvas.getBoundingClientRect();
    const sx = e.clientX - rect.left;
    const sy = e.clientY - rect.top;
    const cw = canvas.clientWidth || window.innerWidth;
    const ch = canvas.clientHeight || window.innerHeight;
    const before = screenToWorld(sx, sy);
    const steps = Math.max(-1.5, Math.min(1.5, -dy / 120));
    const factor = Math.pow(1.18, steps);
    const nextZoom = Math.max(WEB_ZOOM_MIN, Math.min(WEB_ZOOM_MAX, cam.zoom * factor));
    if (Math.abs(nextZoom - cam.zoom) > 1e-12) {
      cam.zoom = nextZoom;
      cam.cx = before.x - (sx - cw * 0.5) / cam.zoom;
      cam.cy = before.y - (sy - ch * 0.5) / cam.zoom;
      scheduleRender();
    }
  }, { passive: false });

  canvas.addEventListener('pointerdown', e => {
    activePointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (activePointers.size === 2) {
      draggingPan = null; localRuler = null; localChalk = null;
      const pts = Array.from(activePointers.values());
      lastPinchDist = Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y);
      return;
    }

    const rect = canvas.getBoundingClientRect();
    const wp = screenToWorld(e.clientX - rect.left, e.clientY - rect.top);

    if (activeTool === 'ruler') {
      localRuler = { x1: wp.x, y1: wp.y, x2: wp.x, y2: wp.y };
      render();
      return;
    }
    if (activeTool === 'chalk') {
      localChalk = [[Math.round(wp.x), Math.round(wp.y)]];
      render();
      return;
    }
    if (activeTool === 'ping' && ws && ws.readyState === 1) {
      ws.send(JSON.stringify({ type: 'ping', x: wp.x, y: wp.y }));
      return;
    }
    if (activeTool === 'door' && state && ws && ws.readyState === 1) {
      for (const d of (state.doors || [])) {
        if (!d.interactive || !d.pts || d.pts.length < 2) continue;
        const mx = (d.pts[0][0] + d.pts[1][0]) * 0.5, my = (d.pts[0][1] + d.pts[1][1]) * 0.5;
        if (Math.hypot(wp.x - mx, wp.y - my) < 28 / cam.zoom) {
          ws.send(JSON.stringify({ type: 'toggle_door', door_id: d.id }));
          return;
        }
      }
      return;
    }
    if (activeTool === 'move' && state) {
      const cell = (state.meta && state.meta.cell) || 30;
      for (const tk of (state.tokens || [])) {
        const sz = (tk.size || 1) * cell;
        const cx = tk.x + sz * 0.5, cy = tk.y + sz * 0.5;
        if (Math.hypot(wp.x - cx, wp.y - cy) <= Math.max(sz * 0.55, 18 / cam.zoom)) {
          draggingToken = { id: tk.id, sz };
          return;
        }
      }
    }
    draggingPan = { x: e.clientX, y: e.clientY, startX: e.clientX, startY: e.clientY, moved: false };
  });

  canvas.addEventListener('pointermove', e => {
    if (activePointers.has(e.pointerId)) {
      activePointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (activePointers.size === 2) {
        const pts = Array.from(activePointers.values());
        const d = Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y);
        if (lastPinchDist && d > 10) {
          followGM = false; btnFollow.classList.remove('active');
          const ratio = Math.max(0.75, Math.min(1.33, d / lastPinchDist));
          cam.zoom = Math.max(WEB_ZOOM_MIN, Math.min(WEB_ZOOM_MAX, cam.zoom * ratio));
          scheduleRender();
        }
        lastPinchDist = d;
        return;
      }
    }

    const rect = canvas.getBoundingClientRect();
    const wp = screenToWorld(e.clientX - rect.left, e.clientY - rect.top);
    if (localRuler) {
      localRuler.x2 = wp.x; localRuler.y2 = wp.y;
      render();
      return;
    }
    if (localChalk) {
      const prev = localChalk[localChalk.length - 1];
      if (Math.hypot(wp.x - prev[0], wp.y - prev[1]) * cam.zoom >= 4) {
        localChalk.push([Math.round(wp.x), Math.round(wp.y)]);
        render();
      }
      return;
    }
    if (draggingPan) {
      const dx = e.clientX - draggingPan.x, dy = e.clientY - draggingPan.y;
      const totalMove = Math.hypot(e.clientX - draggingPan.startX, e.clientY - draggingPan.startY);
      // Require an intentional >=10px drag before detaching Follow GM (prevents accidental 1px click wobbles!)
      if (!draggingPan.moved && totalMove < 10) {
        return;
      }
      if (!draggingPan.moved) {
        draggingPan.moved = true;
        if (followGM) {
          followGM = false; btnFollow.classList.remove('active');
          showToast("Free Camera — click 'Follow GM' to re-sync.");
        }
      }
      draggingPan.x = e.clientX;
      draggingPan.y = e.clientY;
      if (Math.abs(dx) > 0 || Math.abs(dy) > 0) {
        cam.cx -= dx / cam.zoom; cam.cy -= dy / cam.zoom;
        render();
      }
    }
  });

  function endPointer(e) {
    activePointers.delete(e.pointerId);
    if (activePointers.size < 2) lastPinchDist = null;
    if (localRuler) { localRuler = null; render(); }
    if (localChalk) {
      if (localChalk.length >= 2 && ws && ws.readyState === 1) {
        ws.send(JSON.stringify({ type: 'chalk', color: '#facc15', pts: localChalk }));
      }
      localChalk = null;
      render();
    }
    if (draggingToken && ws && ws.readyState === 1) {
      const rect = canvas.getBoundingClientRect();
      const wp = screenToWorld(e.clientX - rect.left, e.clientY - rect.top);
      ws.send(JSON.stringify({
        type: 'move_token',
        token_id: draggingToken.id,
        x: wp.x - draggingToken.sz * 0.5,
        y: wp.y - draggingToken.sz * 0.5,
      }));
      draggingToken = null;
    }
    draggingPan = null;
  }

  window.addEventListener('pointerup', endPointer);
  window.addEventListener('pointercancel', endPointer);
  window.addEventListener('resize', resizeCanvas);

  // Seamless auto-rejoin on tab refresh if sessionStorage holds active session code
  const savedPw = sessionStorage.getItem('ig_session_pw');
  if (savedPw && inpName.value.trim()) {
    inpPass.value = savedPw;
    connect(inpName.value.trim(), savedPw);
  }
})();

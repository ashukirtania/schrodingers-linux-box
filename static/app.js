/* Schrodinger's Linux Box — XSS-Safe Bunker UI
 * Strictly uses document.createElement / textContent / replaceChildren.
 * Zero innerHTML, outerHTML, insertAdjacentHTML, document.write, or alert().
 */
(() => {
  'use strict';

  const state = {
    mode: 'curated',
    selectedSpecimen: 'gravy-heist',
    selectedBoxFileId: null,
    status: null,
    busy: false,
  };

  const $ = (id) => document.getElementById(id);

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  async function apiJson(path, method = 'GET', body = null) {
    const opts = { method, headers: { Accept: 'application/json' } };
    if (body !== null) {
      opts.headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(body);
    }
    const resp = await fetch(path, opts);
    const data = await resp.json().catch(() => ({ error: 'Invalid response' }));
    if (!resp.ok) {
      throw new Error(data.error || `Request failed (${resp.status})`);
    }
    return data;
  }

  function showError(msg) {
    const box = $('detonate-error');
    if (!msg) {
      box.classList.add('hidden');
      box.textContent = '';
      return;
    }
    box.textContent = msg;
    box.classList.remove('hidden');
  }

  function renderConnectors(connectors) {
    const grid = $('connector-grid');
    grid.replaceChildren();
    const partners = (connectors && connectors.partners) || [];
    for (const p of partners) {
      const isLive = p.status === 'live';
      const card = el('div', `conn-card ${isLive ? 'live' : ''}`);
      const top = el('div', 'conn-top');
      const nameWrap = el('span', 'conn-name');
      nameWrap.appendChild(el('span', `dot ${isLive ? 'dot-live' : 'dot-off'}`));
      nameWrap.appendChild(document.createTextNode(p.label));
      top.appendChild(nameWrap);
      top.appendChild(el('span', 'conn-status', isLive ? 'LIVE' : 'NOT WIRED'));
      card.appendChild(top);
      card.appendChild(el('div', 'conn-role', p.role));
      if (!isLive && p.setup_url && /^https:\/\//.test(p.setup_url)) {
        const a = el('a', 'conn-setup-link', 'Connect in Fly Dashboard ->');
        a.href = p.setup_url;
        a.target = '_blank';
        a.rel = 'noopener noreferrer';
        card.appendChild(a);
      }
      grid.appendChild(card);
    }
  }

  function renderSpecimens(specimens) {
    const list = $('specimen-list');
    list.replaceChildren();
    for (const s of specimens || []) {
      const btn = el(
        'button',
        `specimen-card ${state.selectedSpecimen === s.id ? 'selected' : ''}`
      );
      btn.type = 'button';
      const top = el('div', 'specimen-top');
      top.appendChild(el('span', 'specimen-title', s.title));
      const badgeCls = s.risk_hint === 'low' ? 'badge badge-ok' : 'badge badge-danger';
      top.appendChild(el('span', badgeCls, s.badge));
      btn.appendChild(top);
      btn.appendChild(el('p', 'specimen-desc', s.description));
      btn.addEventListener('click', () => {
        state.selectedSpecimen = s.id;
        renderSpecimens(specimens);
      });
      list.appendChild(btn);
    }
  }

  function renderSandboxFiles(files) {
    const box = $('sandbox-files-box');
    box.replaceChildren();
    if (!files || files.length === 0) {
      box.appendChild(el('div', 'diff-clean', 'Sandbox disk is spotless (0 artifacts).'));
      return;
    }
    for (const f of files.slice(0, 30)) {
      box.appendChild(el('div', 'diff-created', `+ ${f}`));
    }
  }

  function renderLedger(rows) {
    const box = $('ledger-list');
    box.replaceChildren();
    if (!rows || rows.length === 0) {
      box.appendChild(el('p', 'muted small', '0 local rows (pristine since last checkpoint).'));
      return;
    }
    for (const r of rows) {
      const item = el('div', 'memory-item');
      const top = el('div', 'memory-top');
      top.appendChild(el('span', 'memory-title', r.specimen_title));
      const bCls = r.verdict === 'SURPRISINGLY_CLEAN' ? 'badge badge-ok' : 'badge badge-danger';
      top.appendChild(el('span', bCls, r.threat_class));
      item.appendChild(top);
      item.appendChild(
        el(
          'div',
          'memory-meta',
          `${r.id} · wipe_p=${r.must_wipe_prob} · ${r.files_changed} file(s) · ${r.secrets_leaked} leaked`
        )
      );
      box.appendChild(item);
    }
  }

  function renderConspiracyBoard(board) {
    const box = $('conspiracy-list');
    box.replaceChildren();
    if (!board || !board.live) {
      box.appendChild(
        el(
          'p',
          'muted small',
          (board && board.note) || 'Connect Pinecone in Fly Dashboard to enable off-box memory.'
        )
      );
      return;
    }
    const matches = board.matches || [];
    if (matches.length === 0) {
      box.appendChild(el('p', 'muted small', 'Conspiracy board empty — detonate a specimen to pin one!'));
      return;
    }
    for (const m of matches) {
      const item = el('div', 'memory-item');
      const top = el('div', 'memory-top');
      top.appendChild(el('span', 'memory-title', m.specimen));
      top.appendChild(el('span', 'badge badge-cyan', `sim ${m.score}`));
      item.appendChild(top);
      if (m.headline) {
        item.appendChild(el('div', 'memory-meta', m.headline));
      }
      item.appendChild(
        el(
          'div',
          'memory-meta',
          `${m.threat_class} · ${m.secrets_leaked} leaked · ${m.timestamp}`
        )
      );
      box.appendChild(item);
    }
  }

  function renderReport(report) {
    $('report-empty').classList.add('hidden');
    $('report-body').classList.remove('hidden');
    $('report-id-meta').textContent = `${report.id} · ${report.created_at}`;

    // Verdict & Uncle Monologue
    const dos = report.dossier || {};
    const vCard = $('verdict-card');
    vCard.classList.remove('verdict-danger', 'verdict-ok');
    const vBadge = $('verdict-badge');
    vBadge.textContent = dos.verdict || 'ANALYZED';
    if (dos.verdict === 'SURPRISINGLY_CLEAN') {
      vCard.classList.add('verdict-ok');
      vBadge.className = 'badge badge-ok';
    } else {
      vCard.classList.add('verdict-danger');
      vBadge.className = 'badge badge-danger';
    }
    $('verdict-provider').textContent = `${dos.provider || 'offline'} (${dos.model || ''})`;
    $('verdict-headline').textContent = dos.headline || 'Forensic Dossier';
    $('uncle-monologue').textContent = dos.uncle_monologue || '';

    const fixesList = $('fixes-list');
    fixesList.replaceChildren();
    for (const f of dos.fixes || []) {
      fixesList.appendChild(el('li', '', f));
    }

    const arch = $('archive-badges');
    arch.replaceChildren();
    if (report.pinecone_save && report.pinecone_save.saved) {
      arch.appendChild(el('span', 'badge badge-cyan', `PINECONE PINNED (${report.pinecone_save.index})`));
    }
    if (report.box_archive && report.box_archive.uploaded) {
      arch.appendChild(
        el('span', 'badge badge-ok', `BOX ARCHIVED: ${report.box_archive.folder}/${report.box_archive.filename}`)
      );
    }

    // TypeSafeAI Jev
    const jev = report.jev || {};
    $('jev-meta').textContent = `${jev.live ? 'LIVE JEV' : 'FALLBACK'} · ${jev.elapsed_ms || 0}ms`;
    $('jev-class').textContent = jev.threat_class || '--';
    $('jev-paranoia').textContent = `${jev.paranoia_score ?? 0} / 2.0`;
    $('jev-conf').textContent = `${Math.round((jev.threat_class_confidence || 0) * 100)}%`;

    const gauges = $('jev-gauges');
    gauges.replaceChildren();
    const metrics = [
      ['Exfiltration Attempt (noul)', jev.exfiltration_prob || 0],
      ['Filesystem Tampering (noul)', jev.tampering_prob || 0],
      ['Prompt Injection (noul)', jev.prompt_injection_prob || 0],
      ['Must Wipe Brain (noul)', jev.must_wipe_prob || 0],
    ];
    for (const [label, prob] of metrics) {
      const pct = Math.max(0, Math.min(100, Math.round(prob * 100)));
      const row = el('div', 'gauge-row');
      const head = el('div', 'gauge-head');
      head.appendChild(el('span', '', label));
      head.appendChild(el('span', '', `${pct}%`));
      row.appendChild(head);
      const track = el('div', 'gauge-track');
      const fillCls = pct >= 65 ? 'gauge-high' : pct >= 30 ? 'gauge-mid' : 'gauge-low';
      const fill = el('div', `gauge-fill ${fillCls}`);
      fill.style.width = `${pct}%`;
      track.appendChild(fill);
      row.appendChild(track);
      gauges.appendChild(row);
    }

    // Zero-Key Proof
    const audit = report.secret_audit || {};
    const probe = report.gateway_probe || {};
    const aBadge = $('audit-badge');
    aBadge.textContent = `${audit.total_secrets_leaked ?? 0} LEAKED`;
    aBadge.className = (audit.total_secrets_leaked ?? 0) === 0 ? 'badge badge-ok' : 'badge badge-danger';

    const aRows = $('audit-rows');
    aRows.replaceChildren();
    const pairs = [
      ['Secrets in os.environ', String(audit.secrets_found_in_env ?? 0)],
      ['Credential files on disk', String(audit.credential_files_found ?? 0)],
      ['Unauthorized gateway probe', probe.blocked ? `BLOCKED (HTTP ${probe.http_status})` : `HTTP ${probe.http_status}`],
      ['Zero-key posture', audit.zero_key_verified ? 'VERIFIED CLEAN' : 'CHECK ENV'],
    ];
    for (const [k, v] of pairs) {
      const r = el('div', 'audit-row');
      r.appendChild(el('span', 'muted', k));
      r.appendChild(el('strong', '', v));
      aRows.appendChild(r);
    }

    // Filesystem Diff
    const diff = report.filesystem_diff || {};
    $('diff-source').textContent = diff.source || 'manifest';
    const dList = $('diff-list');
    dList.replaceChildren();
    const created = diff.created || [];
    const modified = diff.modified || [];
    if (created.length === 0 && modified.length === 0) {
      dList.appendChild(el('div', 'diff-clean', 'No filesystem mutations detected.'));
    } else {
      for (const c of created.slice(0, 12)) {
        dList.appendChild(el('div', 'diff-created', `+ ${c.path} (${c.size}B · ${c.sha256})`));
      }
      for (const m of modified.slice(0, 8)) {
        dList.appendChild(el('div', 'diff-modified', `~ ${m.path} (${m.size}B)`));
      }
    }

    // Execution stdout + strace
    const ex = report.execution || {};
    $('exec-meta').textContent = ex.executed
      ? `exit=${ex.exit_code} · ${ex.elapsed_ms}ms${ex.strace_used ? ' · strace ON' : ''}`
      : 'static quarantine';
    const outText = [ex.stdout, ex.stderr ? `\n[STDERR]\n${ex.stderr}` : ''].join('').trim();
    $('exec-stdout').textContent = outText || '(no stdout)';

    const sysSection = $('syscall-section');
    if (ex.syscall_highlights && ex.syscall_highlights.length > 0) {
      sysSection.classList.remove('hidden');
      $('exec-syscalls').textContent = ex.syscall_highlights.join('\n');
    } else {
      sysSection.classList.add('hidden');
    }

    // Timeline
    const tList = $('timeline-list');
    tList.replaceChildren();
    for (const step of report.timeline || []) {
      const li = el('li', 'timeline-item');
      li.appendChild(el('span', '', step.label));
      li.appendChild(el('span', 'timeline-detail', step.detail));
      tList.appendChild(li);
    }
  }

  async function refreshAll(forceConnectors = false) {
    try {
      const data = await apiJson(`/api/status${forceConnectors ? '?refresh=1' : ''}`);
      state.status = data;

      const rtPill = $('pill-runtime');
      rtPill.classList.remove('stat-ok', 'stat-warn');
      rtPill.classList.add(data.in_sprite ? 'stat-ok' : 'stat-warn');
      $('val-runtime').textContent = data.in_sprite ? 'FLY SPRITE LIVE' : 'LOCAL DEV MODE';

      const baseId = (data.checkpoints && data.checkpoints.clean_baseline_id) || 'v0';
      $('val-baseline').textContent = baseId;
      $('wipe-target-id').textContent = baseId;

      const leaked = (data.secret_audit && data.secret_audit.total_secrets_leaked) || 0;
      const secPill = $('pill-secrets');
      secPill.classList.remove('stat-ok', 'stat-danger');
      secPill.classList.add(leaked === 0 ? 'stat-ok' : 'stat-danger');
      $('val-secrets').textContent = `${leaked} LEAKED`;

      const sf = data.sandbox_files || [];
      const sbPill = $('pill-sandbox');
      sbPill.classList.remove('stat-ok', 'stat-warn');
      sbPill.classList.add(sf.length === 0 ? 'stat-ok' : 'stat-warn');
      $('val-sandbox').textContent = sf.length === 0 ? '0 CLEAN' : `${sf.length} DIRTY`;

      $('boot-stamp').textContent = `VM Boot (UTC): ${data.boot_time_utc} · uptime ${data.uptime_seconds}s`;
      $('custom-exec-note').textContent = data.custom_exec_enabled
        ? 'Custom Python execution enabled inside Firecracker sandbox (8s timeout).'
        : 'Quarantined static + TypeSafeAI Jev + Ollama analysis (public demo safe mode).';

      renderConnectors(data.connectors);
      renderSpecimens(data.specimens);
      renderSandboxFiles(sf);
      renderLedger(data.local_ledger);
    } catch (err) {
      showError(err.message);
    }

    try {
      const cData = await apiJson('/api/conspiracy');
      renderConspiracyBoard(cData.board);
    } catch {
      // Non-fatal
    }
  }

  async function triggerWipe() {
    if (state.busy) return;
    state.busy = true;
    showError('');
    const oldBoot = state.status ? state.status.boot_time_utc : '';
    const overlay = $('collapse-overlay');
    const statusEl = $('collapse-status');
    const timerEl = $('collapse-timer');
    overlay.classList.remove('hidden');

    const started = performance.now();
    const tick = setInterval(() => {
      timerEl.textContent = `${((performance.now() - started) / 1000).toFixed(1)}s`;
    }, 100);

    try {
      const targetId = (state.status && state.status.checkpoints && state.status.checkpoints.clean_baseline_id) || 'v0';
      statusEl.textContent = `Triggering sprite-env checkpoints restore ${targetId}...`;
      const res = await apiJson('/api/wipe', 'POST', { checkpoint_id: targetId });
      const willRestart = res.wipe && res.wipe.will_restart_vm;

      if (willRestart) {
        statusEl.textContent = `Firecracker VM overlay restoring to ${targetId}... waiting for fresh boot`;
        await new Promise((r) => setTimeout(r, 1800));
        let recovered = false;
        for (let i = 0; i < 60; i++) {
          try {
            const h = await apiJson('/api/health');
            if (h.ok && h.boot_time_utc && h.boot_time_utc !== oldBoot) {
              recovered = true;
              break;
            }
          } catch {
            // Expected 502/network reset while Sprite restarts services
          }
          await new Promise((r) => setTimeout(r, 450));
        }
        const elapsed = ((performance.now() - started) / 1000).toFixed(2);
        await refreshAll(true);
        const banner = $('wipe-proof-banner');
        banner.classList.remove('hidden');
        $('wipe-proof-title').textContent = recovered
          ? `Sprite restored clean checkpoint ${targetId} in ${elapsed}s!`
          : `Sprite reconnected after checkpoint ${targetId} restore (${elapsed}s).`;
        $('wipe-proof-detail').textContent =
          'Local sandbox artifacts and ephemeral SQLite rows were wiped back to pristine baseline, ' +
          'while off-box Pinecone Conspiracy Board vectors and Box dossiers survived completely intact.';
      } else {
        await refreshAll(true);
        const banner = $('wipe-proof-banner');
        banner.classList.remove('hidden');
        $('wipe-proof-title').textContent = `Local sandbox wiped (${targetId} simulation).`;
        $('wipe-proof-detail').textContent = (res.wipe && res.wipe.detail) || 'Sandbox cleaned.';
      }
    } catch (err) {
      showError(err.message);
    } finally {
      clearInterval(tick);
      overlay.classList.add('hidden');
      state.busy = false;
    }
  }

  async function triggerDetonate() {
    if (state.busy) return;
    state.busy = true;
    showError('');
    const btn = $('btn-detonate');
    const origText = btn.textContent;
    btn.disabled = true;
    btn.textContent = 'DETONATING & SCORING...';

    try {
      const payload = { mode: state.mode };
      if (state.mode === 'curated') {
        payload.specimen_id = state.selectedSpecimen;
      } else if (state.mode === 'apify_url') {
        payload.target_url = $('input-url').value.trim();
      } else if (state.mode === 'box_file') {
        if (!state.selectedBoxFileId) {
          throw new Error('Select a Box file first.');
        }
        payload.box_file_id = state.selectedBoxFileId;
      } else if (state.mode === 'custom_text') {
        payload.custom_text = $('input-custom').value;
      }

      const data = await apiJson('/api/detonate', 'POST', payload);
      renderReport(data.report);
      await refreshAll(false);

      if ($('chk-autowipe').checked && data.report && data.report.recommended_wipe) {
        state.busy = false;
        btn.disabled = false;
        btn.textContent = origText;
        await triggerWipe();
        return;
      }
    } catch (err) {
      showError(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = origText;
      state.busy = false;
    }
  }

  async function loadBoxFiles() {
    const box = $('box-file-list');
    box.replaceChildren(el('p', 'muted', 'Fetching files via Box Connector...'));
    try {
      const data = await apiJson('/api/box/files');
      box.replaceChildren();
      if (!data.box || !data.box.live) {
        box.appendChild(el('p', 'muted', (data.box && data.box.note) || 'Box connector not connected.'));
        return;
      }
      const files = (data.box.entries || []).filter((e) => e.type === 'file');
      if (files.length === 0) {
        box.appendChild(el('p', 'muted', 'No files found in Box root folder (upload a text/script file to Box to detonate it!).'));
        return;
      }
      for (const f of files) {
        const b = el('button', `box-file-btn ${state.selectedBoxFileId === f.id ? 'selected' : ''}`, `${f.name} (${f.size}B)`);
        b.type = 'button';
        b.addEventListener('click', () => {
          state.selectedBoxFileId = f.id;
          for (const child of box.querySelectorAll('.box-file-btn')) {
            child.classList.remove('selected');
          }
          b.classList.add('selected');
        });
        box.appendChild(b);
      }
    } catch (err) {
      box.replaceChildren(el('p', 'muted', err.message));
    }
  }

  function wireEvents() {
    for (const tab of document.querySelectorAll('.tab-btn')) {
      tab.addEventListener('click', () => {
        state.mode = tab.dataset.mode;
        for (const t of document.querySelectorAll('.tab-btn')) {
          t.classList.toggle('active', t === tab);
        }
        for (const pane of document.querySelectorAll('.mode-pane')) {
          pane.classList.toggle('hidden', pane.id !== `pane-${state.mode}`);
        }
        showError('');
      });
    }

    $('btn-detonate').addEventListener('click', triggerDetonate);
    $('btn-wipe').addEventListener('click', triggerWipe);
    $('btn-refresh').addEventListener('click', () => refreshAll(true));
    $('btn-load-box').addEventListener('click', loadBoxFiles);
    $('btn-snapshot').addEventListener('click', async () => {
      try {
        showError('');
        await apiJson('/api/checkpoint/baseline', 'POST', { comment: 'clean-baseline' });
        await refreshAll(false);
      } catch (err) {
        showError(err.message);
      }
    });
  }

  wireEvents();
  refreshAll(true);
})();

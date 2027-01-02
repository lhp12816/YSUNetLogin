/* YSUNetLogin v1.2.2 — 前端交互逻辑（WebView2 + pywebview 桥接） */
(function () {
  'use strict';

  // ------------------------------------------------------------------ 图标
  const ICONS = {
    login: '<path d="M10 4H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h4"/><path d="M10 12h10"/><path d="M16 8l4 4-4 4"/>',
    status: '<path d="M2.5 9a15 15 0 0 1 19 0"/><path d="M5.5 12.3a10.5 10.5 0 0 1 13 0"/><path d="M8.6 15.6a6 6 0 0 1 6.8 0"/><circle cx="12" cy="19" r="1.1" fill="currentColor" stroke="none"/>',
    device: '<rect x="2.5" y="4" width="19" height="13" rx="2"/><path d="M8 20h8"/><path d="M12 17v3"/>',
    account: '<circle cx="12" cy="8" r="3.6"/><path d="M4.5 20c1-3.6 4-5.4 7.5-5.4S18.5 16.4 19.5 20"/>',
    settings: '<path d="M4 6h9"/><circle cx="16" cy="6" r="2.2"/><path d="M20 12h-9"/><circle cx="8" cy="12" r="2.2"/><path d="M4 18h9"/><circle cx="16" cy="18" r="2.2"/>',
    about: '<circle cx="12" cy="12" r="9.2"/><path d="M12 11v5.5"/><circle cx="12" cy="7.8" r="1" fill="currentColor" stroke="none"/>',
    globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18"/><path d="M12 3c2.6 2.5 4 5.6 4 9s-1.4 6.5-4 9c-2.6-2.5-4-5.6-4-9s1.4-6.5 4-9z"/>',
    shield: '<path d="M12 3l7.5 3v5.5c0 4.6-3 8.2-7.5 9.8-4.5-1.6-7.5-5.2-7.5-9.8V6L12 3z"/>',
    pin: '<path d="M12 21s7-6.1 7-11a7 7 0 1 0-14 0c0 4.9 7 11 7 11z"/><circle cx="12" cy="10" r="2.6"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5.2l3.4 2"/>',
    refresh: '<path d="M20 11a8 8 0 0 0-14.3-4.9L4 8"/><path d="M4 4v4h4"/><path d="M4 13a8 8 0 0 0 14.3 4.9L20 16"/><path d="M20 20v-4h-4"/>',
    power: '<path d="M12 3v9"/><path d="M6.3 6.8a8 8 0 1 0 11.4 0"/>',
    lock: '<rect x="5" y="10.5" width="14" height="10" rx="2.5"/><path d="M8 10.5V8a4 4 0 0 1 8 0v2.5"/>',
    trash: '<path d="M4 7h16"/><path d="M9.5 7V4.8h5V7"/><path d="M6.5 7l.9 12.2h9.2L17.5 7"/><path d="M10 11v5"/><path d="M14 11v5"/>',
    check: '<path d="M5 12.5l4.5 4.5L19 7"/>',
    alert: '<path d="M12 4v10"/><circle cx="12" cy="18" r="1.2" fill="currentColor" stroke="none"/>',
    spark: '<path d="M12 3l2 6 6 2-6 2-2 6-2-6-6-2 6-2 2-6z"/>',
    external: '<path d="M14 4h6v6"/><path d="M20 4l-9 9"/><path d="M18 14v4a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4"/>',
    eye: '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="3"/>',
    eyeoff: '<path d="M4 4l16 16"/><path d="M9.9 5.8A9.6 9.6 0 0 1 12 5.5c6 0 9.5 6.5 9.5 6.5a17 17 0 0 1-2.6 3.4"/><path d="M6.3 7.3A16.6 16.6 0 0 0 2.5 12S6 18.5 12 18.5c1.2 0 2.3-.25 3.3-.65"/><path d="M9.9 9.9a3 3 0 0 0 4.2 4.2"/>',
    chevron: '<path d="M6 9l6 6 6-6"/>',
    heart: '<path d="M3 12h4l2.5-6 5 12 2.5-6H21"/>',
    wifi: '<path d="M2.5 9a15 15 0 0 1 19 0"/><path d="M5.5 12.3a10.5 10.5 0 0 1 13 0"/><path d="M8.6 15.6a6 6 0 0 1 6.8 0"/><circle cx="12" cy="19" r="1.1" fill="currentColor" stroke="none"/>',
    save: '<path d="M5 4h11l3 3v13H5z"/><path d="M8 4v5h7V4"/><rect x="8" y="13" width="8" height="4"/>',
    play: '<path d="M7 5l12 7-12 7z"/>'
  };
  const icon = (name) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name] || ICONS.about}</svg>`;
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s === null || s === undefined ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const hexToRgb = (hex) => { const h = String(hex || '#3AA7EA').replace('#', ''); if (h.length !== 6) return '58,167,234'; return [0, 2, 4].map((i) => parseInt(h.substr(i, 2), 16)).join(','); };
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  const SERVICE_LIST = ['校园网', '中国联通', '中国电信', '中国移动'];
  const DEVICE_GROUPS = [
    ['身份信息', 'account', ['用户名', 'IP 地址', 'IPv6 地址', 'MAC 地址', '服务']],
    ['接入信息', 'pin', ['接入位置', '登录时间', '接入设备 MAC', '访客用户', 'WiFi 名称', '无线接入点 MAC']],
    ['网络参数', 'globe', ['登录方式', 'VLAN ID', '登录服务器 IP', '欢迎语']]
  ];

  // ------------------------------------------------------------------ 状态
  const S = {
    version: '1.2.2', cfg: {}, accents: [], hasPassword: false, hasReconnectPassword: false,
    savedAccounts: [],
    online: null, sdata: {}, serr: '', wifi: '', internet: null, internetChecking: false,
    monitor: { enabled: false, interval: 5, next_check_at: 0, running: false, auto_login: false },
    logs: [], device: null, account: null, startupEnabled: false, configDir: '',
    page: 'login', busyLogin: false, loginService: '校园网', rcService: '校园网',
    wifiInfo: { ssid: '', profiles: [], preferred: '', link: {} }, otherDevices: null, otherLoading: false,
    traffic: { ok: false, snapshot: {}, usage: {}, error: '', settings: {}, alert_state: {}, account: {} },
    daemon: null
  };
  let deviceLoading = false, accountLoading = false, booted = false;
  let daemonPending = null; // { action, job, deadline } 等待提权子进程回传安装/卸载结果

  async function call(name, ...args) {
    try {
      return await window.pywebview.api[name](...args);
    } catch (err) {
      console.error('API error:', name, err);
      return { ok: false, message: String((err && err.message) || err) };
    }
  }

  // ------------------------------------------------------------------ 图标水合
  function hydrateIcons(root) {
    (root || document).querySelectorAll('[data-icon]').forEach((el) => {
      el.innerHTML = icon(el.dataset.icon);
    });
  }

  // ------------------------------------------------------------------ 主题
  function applyTheme() {
    const appearance = S.cfg.appearance || 'dark';
    const prefersDark = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches;
    const dark = appearance === 'dark' || (appearance === 'system' && prefersDark);
    document.body.dataset.theme = dark ? 'dark' : 'light';
    const a = S.accents.find((x) => x.id === (S.cfg.accent || 'ysu')) || S.accents[0] ||
      { dark: '#3AA7EA', light: '#1B87C9', pair_dark: '#22D3EE', pair_light: '#3FC7D9' };
    const c1 = dark ? a.dark : a.light;
    const c2 = dark ? (a.pair_dark || a.dark) : (a.pair_light || a.light);
    // 注意：styles.css 中 --accent 系列变量定义在 body 上，内联样式必须写到 body 才能覆盖
    const root = document.body.style;
    root.setProperty('--accent', c1);
    root.setProperty('--accent2', c2);
    root.setProperty('--accent-rgb', hexToRgb(c1));
    root.setProperty('--accent2-rgb', hexToRgb(c2));
  }
  if (window.matchMedia) {
    try {
      window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => {
        if ((S.cfg.appearance || 'dark') === 'system') { applyTheme(); renderAccents(); }
      });
    } catch (e) { /* ignore */ }
  }

  // ------------------------------------------------------------------ Toast / Modal
  function toast(message, kind) {
    kind = kind || 'info';
    const box = $('toasts');
    const spec = { success: ['check', 'good'], error: ['alert', 'bad'], warning: ['alert', 'warn'], info: ['about', ''] };
    const pair = spec[kind] || spec.info;
    const el = document.createElement('div');
    el.className = 'toast ' + kind;
    el.innerHTML = `<span class="ico-badge sm ${pair[1]}">${icon(pair[0])}</span><div class="msg">${esc(message)}</div><span class="tbar"></span>`;
    box.appendChild(el);
    while (box.children.length > 3) box.removeChild(box.firstElementChild);
    const remove = () => {
      if (!el.parentNode) return;
      el.classList.add('out');
      setTimeout(() => { if (el.parentNode) el.parentNode.removeChild(el); }, 300);
    };
    const timer = setTimeout(remove, 3400);
    el.addEventListener('click', () => { clearTimeout(timer); remove(); });
  }

  function openModal(opts) {
    return new Promise((resolve) => {
      const root = $('modalRoot');
      const buttons = opts.buttons || [];
      root.innerHTML = `<div class="modal" role="dialog" aria-modal="true">
        <div class="modal-head"><span class="ico-badge lg ${opts.tone || ''}">${icon(opts.icon || 'about')}</span><h3>${esc(opts.title || '')}</h3></div>
        <div class="modal-body">${opts.html || ''}</div>
        <div class="modal-foot">${buttons.map((b, i) => `<button class="btn ${b.cls || 'btn-ghost'}" data-i="${i}">${esc(b.label)}</button>`).join('')}</div>
      </div>`;
      root.classList.add('show');
      const onKey = (e) => {
        if (e.key === 'Escape') { cleanup(opts.cancelValue); }
        else if (e.key === 'Enter' && opts.enterIndex !== undefined && buttons[opts.enterIndex]) {
          e.preventDefault();
          const btn = root.querySelector(`.modal-foot .btn[data-i="${opts.enterIndex}"]`);
          if (btn) btn.click();
        }
      };
      const cleanup = (val) => {
        root.classList.remove('show');
        root.onclick = null;
        document.removeEventListener('keydown', onKey);
        resolve(val);
      };
      root.querySelectorAll('.modal-foot .btn').forEach((btn) => {
        btn.addEventListener('click', () => {
          const b = buttons[+btn.dataset.i];
          if (!b) return;
          if (b.onClick) {
            const r = b.onClick(root);
            if (r && typeof r.then === 'function') {
              btn.disabled = true;
              r.then((v) => { btn.disabled = false; if (v === false) return; cleanup(v === undefined || v === true ? true : v); });
              return;
            }
            if (r === false) return;
            if (r !== undefined && r !== true) { cleanup(r); return; }
          }
          cleanup(b.value);
        });
      });
      root.onclick = (e) => { if (e.target === root) cleanup(opts.cancelValue); };
      document.addEventListener('keydown', onKey);
      const inp = root.querySelector('input');
      if (inp) setTimeout(() => { try { inp.focus(); inp.select(); } catch (e) { /* */ } }, 70);
      if (opts.onOpen) opts.onOpen(root);
    });
  }

  async function confirmDialog(title, message, okText, danger) {
    const v = await openModal({
      title, icon: danger ? 'alert' : 'about', tone: danger ? 'bad' : '',
      html: `<div>${esc(message)}</div>`,
      buttons: [{ label: '取消', cls: 'btn-ghost', value: false }, { label: okText || '确定', cls: danger ? 'btn-soft-danger' : 'btn-primary', value: true }],
      enterIndex: 1, cancelValue: false
    });
    return v === true;
  }

  // ------------------------------------------------------------------ 日志
  function appendLogDom(e) {
    const box = $('logBox');
    if (!box) return;
    const line = document.createElement('div');
    line.className = 'log-line ' + (e.kind || 'info');
    line.innerHTML = `<span class="t">${esc(e.t)}</span><span class="m">${esc(e.msg)}</span>`;
    box.appendChild(line);
    while (box.children.length > 300) box.removeChild(box.firstElementChild);
    box.scrollTop = box.scrollHeight;
  }
  function pushLog(e) {
    S.logs.push(e);
    if (S.logs.length > 300) S.logs.shift();
    appendLogDom(e);
    const bar = $('barMsg'); if (bar) bar.textContent = e.msg;
    const bd = $('barDot'); if (bd) bd.className = 'bar-dot ' + (e.kind || 'info');
  }
  function renderLogs() {
    const box = $('logBox');
    if (!box) return;
    box.innerHTML = '';
    S.logs.forEach((e) => appendLogDom(e));
  }

  // ------------------------------------------------------------------ 渲染
  function renderBarRight() {
    const it = S.internet;
    const net = S.internetChecking ? '外网检测中' : (it && it.ok ? '外网正常' : (it ? '外网不可达' : '外网未检测'));
    $('barRight').textContent = `${net} · v${S.version}`;
  }

  function renderLoginButtons() {
    const loginBtn = $('loginBtn'), outBtn = $('logoutBtn');
    if (!loginBtn) return;
    const label = loginBtn.querySelector('.btn-label');
    if (S.busyLogin) {
      loginBtn.className = 'btn btn-primary btn-lg loading'; loginBtn.disabled = true; label.textContent = '登录中…';
      outBtn.disabled = true; return;
    }
    if (S.online === true) {
      loginBtn.className = 'btn btn-success btn-lg'; loginBtn.disabled = true; label.textContent = '已连接 ✓';
      outBtn.disabled = false;
    } else {
      loginBtn.className = 'btn btn-primary btn-lg'; loginBtn.disabled = false; label.textContent = '立即登录';
      outBtn.disabled = true;
    }
  }

  function renderLoginHint() {
    const hint = $('savedPwdHint'), user = $('loginUser'), pwd = $('loginPwd');
    if (!hint || !user || !pwd) return;
    const val = user.value.trim();
    const currentSaved = S.hasPassword && S.cfg.save_password && val === (S.cfg.username || '') && !!S.cfg.username;
    const accSaved = (S.savedAccounts || []).some((a) => a.username === val && a.has_password);
    const saved = (currentSaved || accSaved) && pwd.value.length === 0 && !!val;
    hint.classList.toggle('hidden', !saved);
  }

  // ------------------------------------------------------------ 多账号保存与切换
  let savedAccountsSig = '';
  function closeSavedAccountsMenu() {
    const wrap = $('savedAccountWrap'), btn = $('savedAccountBtn');
    if (!wrap || !wrap.classList.contains('open')) return;
    wrap.classList.remove('open');
    if (btn) btn.setAttribute('aria-expanded', 'false');
  }

  function toggleSavedAccountsMenu(open) {
    const wrap = $('savedAccountWrap'), btn = $('savedAccountBtn');
    if (!wrap || !btn) return;
    const show = open === undefined ? !wrap.classList.contains('open') : !!open;
    // 无已保存账号时不展开空菜单（避免出现只有内边距的细条弹层）
    if (show && !wrap.querySelector('.select-option')) return;
    wrap.classList.toggle('open', show);
    btn.setAttribute('aria-expanded', show ? 'true' : 'false');
    if (show) {
      const first = wrap.querySelector('.select-option.active') || wrap.querySelector('.select-option');
      if (first) setTimeout(() => { try { first.focus({ preventScroll: true }); } catch (e) { first.focus(); } }, 30);
    }
  }

  function renderSavedAccounts() {
    const field = $('savedAccountsField'), wrap = $('savedAccountWrap');
    const valueEl = $('savedAccountValue'), menu = $('savedAccountMenu');
    if (!field || !wrap || !valueEl || !menu) return;
    const accs = S.savedAccounts || [];
    field.classList.toggle('hidden', !accs.length);
    if (!accs.length) {
      closeSavedAccountsMenu();
      if (savedAccountsSig !== '' || menu.childElementCount) {
        savedAccountsSig = '';
        menu.innerHTML = '';
      }
    }
    const current = ($('loginUser') && $('loginUser').value.trim()) || '';
    const match = accs.find((a) => a.username === current);
    const selected = match ? match.username : '';
    const sig = accs.map((a) => `${a.username}|${a.service || ''}|${a.has_password ? 1 : 0}`).join('\n');
    if (sig !== savedAccountsSig) {
      savedAccountsSig = sig;
      menu.innerHTML =
        `<button type="button" class="select-option" role="option" data-username=""><span class="so-title">手动输入 / 新账号</span><span class="so-meta">不套用已保存账号，直接输入</span></button>` +
        accs.map((a) => `<button type="button" class="select-option" role="option" data-username="${esc(a.username)}">` +
          `<span class="so-title">${esc(a.username)}</span>` +
          `<span class="so-meta">${esc(a.service || '校园网')} · ${a.has_password ? '密码已保存' : '未保存密码'}</span></button>`).join('');
    }
    menu.querySelectorAll('.select-option').forEach((el) => {
      const active = (el.dataset.username || '') === selected;
      el.classList.toggle('active', active);
      el.setAttribute('aria-selected', active ? 'true' : 'false');
    });
    valueEl.textContent = match ? `${match.username} · ${match.service || '校园网'}` : '手动输入 / 新账号';
  }

  function selectSavedAccount(username) {
    const acc = (S.savedAccounts || []).find((a) => a.username === username);
    if (!acc) return;
    $('loginUser').value = acc.username;
    $('loginPwd').value = '';
    S.loginService = acc.service || '校园网';
    renderChips($('serviceChips'), SERVICE_LIST, S.loginService, (v) => { S.loginService = v; });
    renderSavedAccounts();
    renderLoginHint();
    // 后端按该已保存账号查询官方流量；完成后更新流量页（无需先重新登录网络）
    if (acc.has_password) {
      S.trafficLoading = true;
      call('select_account', acc.username).then((res) => {
        S.trafficLoading = false;
        if (res) {
          S.traffic = Object.assign({}, S.traffic, res);
          renderTraffic();
          if (S.page === 'traffic' && res.message) toast(res.message, res.ok ? 'success' : 'warning');
        }
      });
    }
  }

  function previewDropPoints(text) {
    const out = new Set();
    String(text || '').split(/[\s,，;；、]+/).forEach((tok) => {
      const m = /^(\d{1,2})[:：](\d{1,2})$/.exec(tok.trim());
      if (!m) return;
      const h = parseInt(m[1], 10), mi = parseInt(m[2], 10);
      if (h >= 0 && h < 24 && mi >= 0 && mi < 60) out.add(String(h).padStart(2, '0') + ':' + String(mi).padStart(2, '0'));
    });
    return Array.from(out).sort();
  }

  function updateDropHint() {
    const el = $('dropHint'); if (!el) return;
    const pts = previewDropPoints($('dropPoints') ? $('dropPoints').value : '');
    const w = parseInt(($('dropWindow') || {}).value, 10), f = parseInt(($('dropFast') || {}).value, 10);
    const wmin = isNaN(w) ? 10 : w, fsec = isNaN(f) ? 15 : f;
    if (!pts.length || wmin <= 0) {
      el.textContent = '未启用掉线前后加密检测（时间点为空，或前后范围为 0 分钟）。修改后请点击「保存重连设置」。';
      return;
    }
    el.textContent = `已识别 ${pts.length} 个时间点：${pts.join('、')}；前后 ±${wmin} 分钟内每 ${fsec} 秒检查一次。修改后请点击「保存重连设置」。`;
  }

  function renderShell() {
    const online = S.online, d = S.sdata || {};
    const ip = d.ip || '—', loc = d.location || '—', svc = d.service_name || '—';
    const infoPending = online === true && !(d.username || d.ip);
    // 侧边栏
    $('sideDot').className = 'status-dot ' + (online === true ? 'good' : online === false ? 'bad' : 'warn');
    $('sideText').textContent = online === true ? '已连接' : online === false ? '未登录' : '检测中';
    $('sideSub').textContent = online === true ? (infoPending ? '正在同步连接信息…' : `${ip} · ${loc}`) : (S.serr ? '状态查询异常：' + S.serr : '点击登录以接入校园网');
    const nb = $('navBadge');
    if (online === true) { nb.style.display = 'inline-block'; nb.className = 'nav-badge'; nb.textContent = '在线'; }
    else if (online === false) { nb.style.display = 'inline-block'; nb.className = 'nav-badge off'; nb.textContent = '离线'; }
    else nb.style.display = 'none';
    // 顶部状态胶囊
    const tp = $('topPill');
    tp.className = 'top-pill ' + (online === true ? 'good' : online === false ? 'bad' : 'unknown');
    tp.querySelector('.status-dot').className = 'status-dot ' + (online === true ? 'good' : online === false ? 'bad' : 'warn');
    $('topPillText').textContent = online === true ? (infoPending ? '已连接 · 同步中…' : `已连接 · ${ip}`) : online === false ? '未连接校园网' : '正在检测状态…';
    // Hero
    const pill = $('heroPill'), pillText = $('heroPillText');
    if (online === true) {
      pill.className = 'hero-pill'; pillText.textContent = '已连接';
      $('heroTitle').textContent = '网络已连接';
      $('heroSub').textContent = infoPending ? '已连接，正在同步账号与接入信息…' : ([ip, loc, svc].filter((x) => x && x !== '—').join(' · ') || '已通过校园网统一身份认证');
    } else if (online === false) {
      pill.className = 'hero-pill off'; pillText.textContent = '未连接';
      $('heroTitle').textContent = '尚未登录校园网';
      $('heroSub').textContent = S.serr ? '状态查询异常：' + S.serr : '连接可用 WiFi 或校园网有线后，输入学号与密码登录';
    } else {
      pill.className = 'hero-pill checking'; pillText.textContent = '检测中';
      $('heroTitle').textContent = '正在检测网络状态…';
      $('heroSub').textContent = '请稍候，正在获取当前连接信息';
    }
    // 连接概览
    $('ovIp').textContent = online === true ? ip : '—';
    $('ovService').textContent = online === true ? svc : '—';
    $('ovLocation').textContent = online === true ? loc : '—';
    $('ovTime').textContent = online === true ? (d.login_time || '—') : '—';
    renderWifiNow();
    $('deviceLogout').disabled = online !== true;
    renderLoginButtons(); renderLoginHint(); renderBarRight();
  }

  function renderStatus() {
    const online = S.online, d = S.sdata || {};
    const pulse = $('statusPulse'), big = $('statusBigText'), hint = $('statusHint');
    if (online === true) {
      pulse.className = 'pulse'; big.className = 'status-title good'; big.textContent = '已连接';
      hint.textContent = `接入位置：${d.location || '—'} · 运营商：${d.service_name || '—'}`;
    } else if (online === false) {
      pulse.className = 'pulse off'; big.className = 'status-title bad'; big.textContent = '未连接';
      hint.textContent = S.serr ? '查询异常：' + S.serr : '当前设备未接入校园网，请连接可用 WiFi 或校园网有线后重试';
    } else {
      pulse.className = 'pulse unknown'; big.className = 'status-title unknown'; big.textContent = '检测中…';
      hint.textContent = '正在查询认证状态';
    }
    const tiles = [
      ['account', '账号', online === true ? (d.username || '—') : '—', false],
      ['shield', '运营商', online === true ? (d.service_name || '—') : '—', false],
      ['globe', 'IP 地址', online === true ? (d.ip || '—') : '—', false],
      ['clock', '登录时间', online === true ? (d.login_time || '—') : '—', false],
      ['pin', '接入位置', online === true ? (d.location || '—') : '—', false],
      ['wifi', '本机 WiFi', S.wifi || '未连接', !S.wifi]
    ];
    $('statusTiles').innerHTML = tiles.map(([ic, cap, val, muted]) =>
      `<div class="tile"><div class="tile-cap"><span class="ico-badge sm">${icon(ic)}</span>${esc(cap)}</div>` +
      `<div class="tile-val ${muted ? 'muted' : ''}">${esc(val)}</div></div>`).join('');
    const nv = $('netValue'), ns = $('netSub'), lv = $('latencyValue');
    const it = S.internet;
    if (S.internetChecking) {
      nv.textContent = '检测中…'; nv.className = 'stat-val muted'; ns.textContent = '正在检测外网连接'; lv.textContent = '—'; lv.className = 'stat-val muted';
    } else if (it && it.ok) {
      nv.textContent = '连通'; nv.className = 'stat-val good'; ns.textContent = it.detail || '外网正常';
      lv.textContent = (it.latency_ms || 0) + ' ms'; lv.className = 'stat-val';
    } else if (it) {
      nv.textContent = '不可达'; nv.className = 'stat-val bad'; ns.textContent = it.detail || '外网不可达';
      lv.textContent = '—'; lv.className = 'stat-val muted';
    } else {
      nv.textContent = '未检测'; nv.className = 'stat-val muted'; ns.textContent = '点击「检测外网」测试';
      lv.textContent = '—'; lv.className = 'stat-val muted';
    }
    renderBarRight();
  }

  function setT(id, text) {
    const el = $(id);
    if (!el || el._lastText === text) return;
    el._lastText = text;
    el.textContent = text;
  }

  function tick() {
    if (document.hidden) return;
    const m = S.monitor || {};
    const daemonOn = !!(S.daemon && S.daemon.running);
    let text = '';
    if (m.running) text = '正在检测网络状态…';
    else if (m.enabled && daemonOn) text = '后台自动重连运行中';
    else if (m.enabled && m.next_check_at > 0) {
      const remain = Math.max(0, Math.round(m.next_check_at - Date.now() / 1000));
      const mm = String(Math.floor(remain / 60)).padStart(2, '0'), ss = String(remain % 60).padStart(2, '0');
      text = remain > 0 ? `${mm}:${ss} 后检测` : '即将检测网络状态…';
    }
    const fast = !!(m.enabled && m.in_fast_window);
    setT('sideCountdownText', text ? ('自动重连 · ' + (fast ? '加密检测 · ' : '') + text) : '');
    setT('topMonitorText', fast ? ('加密检测 · ' + text) : text);
    let noteText;
    if (m.running) noteText = '正在检测并尝试恢复网络…';
    else if (!m.enabled) noteText = daemonOn ? '自动重连未启用（后台自动重连仍在运行）' : '自动重连未启用';
    else noteText = `已启用 · ${fast ? `掉线前后加密检测（每 ${m.drop_fast_seconds || 15} 秒检查一次）· ` : ''}${daemonOn ? '由后台服务自动重连' : (text || '等待下次检查')}`;
    const note = $('reconnectNote');
    if (note && note._lastText !== noteText) { note._lastText = noteText; note.textContent = noteText; }
    const runBtn = $('reconnectRunNow');
    if (runBtn) {
      const running = !!m.running;
      if (runBtn._lastRunning !== running) {
        runBtn._lastRunning = running;
        runBtn.disabled = running;
        runBtn.classList.toggle('loading', running);
      }
    }
  }

  function renderMonitor() {
    const m = S.monitor || {};
    $('sideCountdown').classList.toggle('show', !!(m.enabled || m.running));
    $('topMonitor').classList.toggle('show', !!(m.enabled || m.running));
    tick();
  }

  function emptyState(iconName, title, sub) {
    return `<div class="empty"><span class="ico-badge muted">${icon(iconName)}</span><div class="empty-title">${esc(title)}</div>${sub ? `<div class="empty-sub">${esc(sub)}</div>` : ''}</div>`;
  }
  function skeletonBlock() {
    let rows = '';
    for (let i = 0; i < 4; i++) rows += `<div class="skeleton" style="height:58px;margin-bottom:10px"></div>`;
    return rows;
  }

  function renderDevice() {
    const body = $('deviceBody'), st = $('deviceStatus');
    if (!body) return;
    const data = S.device;
    if (!data) { st.textContent = '正在加载设备信息…'; st.className = 'card-status'; body.innerHTML = skeletonBlock(); return; }
    if (data['提示']) { st.textContent = ''; st.className = 'card-status'; body.innerHTML = emptyState('device', data['提示'], '请确认已登录校园网后重试'); return; }
    let html = '', count = 0;
    for (const [title, ic, keys] of DEVICE_GROUPS) {
      const fields = keys.filter((k) => data[k] !== undefined && data[k] !== null && data[k] !== '').map((k) => [k, String(data[k])]);
      if (!fields.length) continue;
      count += fields.length;
      html += `<div class="group"><div class="group-head"><span class="ico-badge sm">${icon(ic)}</span>${esc(title)}</div><div class="group-grid">` +
        fields.map(([k, v]) => `<div class="gfield"><div class="k">${esc(k)}</div><div class="v">${esc(v)}</div></div>`).join('') + '</div></div>';
    }
    if (!count) { st.textContent = ''; st.className = 'card-status'; body.innerHTML = emptyState('device', '未获取到设备字段', '请稍后重试，或确认已连接到校园网'); return; }
    st.textContent = `已更新 · 共 ${count} 项设备信息`; st.className = 'card-status good';
    body.innerHTML = `<div class="device-groups">${html}</div>`;
  }

  function renderAccount() {
    const body = $('accountBody'), st = $('accountStatus');
    if (!body) return;
    const data = S.account;
    if (!data) { st.textContent = '正在加载账户信息…'; st.className = 'card-status'; body.innerHTML = skeletonBlock(); return; }
    if (data['提示']) { st.textContent = ''; st.className = 'card-status'; body.innerHTML = emptyState('account', data['提示'], '账户信息需要在已登录校园网的状态下查询'); return; }
    const skip = new Set(['goLink', 'nosenseEnable', 'allowMab', 'portalSuccessMode', 'accountInfo']);
    const map = { name: ['account', '姓名'], service: ['shield', '运营商'] };
    const tiles = [];
    for (const [k, v] of Object.entries(data)) {
      if (skip.has(k) || v === null || v === '' || typeof v === 'object') continue;
      const pair = map[k] || ['about', k];
      tiles.push(`<div class="tile"><div class="tile-cap"><span class="ico-badge sm">${icon(pair[0])}</span>${esc(pair[1])}</div><div class="tile-val">${esc(String(v))}</div></div>`);
    }
    let html = '';
    if (tiles.length) html += `<div class="tiles" style="grid-template-columns:repeat(${Math.min(Math.max(tiles.length, 1), 3)},minmax(0,1fr))">${tiles.join('')}</div>`;
    const rows = (data.accountInfo || []).filter((r) => r && r.title && r.content !== undefined && r.content !== null && r.content !== '');
    if (rows.length) {
      html += `<div class="section-title"><h3>套餐与用量</h3><span>数据来自校园网自助服务</span></div><div class="detail-list">` +
        rows.map((r) => `<div class="detail-row"><span class="k">${esc(r.title)}</span><span class="v">${esc(String(r.content))}</span>` +
          (r.link ? `<button class="btn btn-ghost btn-sm" data-url="${esc(r.link)}">${icon('external')}打开详情</button>` : '') + '</div>').join('') + '</div>';
    }
    if (!html) html = emptyState('account', '暂无账户信息', '');
    st.textContent = '账户信息已更新'; st.className = 'card-status good';
    body.innerHTML = html;
    body.querySelectorAll('[data-url]').forEach((b) => b.addEventListener('click', () => openUrl(b.dataset.url)));
  }

  function renderChips(container, values, current, onChange) {
    if (!container) return;
    container.innerHTML = values.map((v) => `<button class="chip ${v === current ? 'active' : ''}" type="button" data-v="${esc(v)}">${esc(v)}</button>`).join('');
    container.onclick = (ev) => {
      const btn = ev.target.closest('.chip');
      if (!btn) return;
      const val = btn.dataset.v;
      container.querySelectorAll('.chip').forEach((c) => c.classList.toggle('active', c === btn));
      onChange(val);
    };
  }

  function renderAccents() {
    const row = $('accentRow');
    if (!row) return;
    const dark = document.body.dataset.theme === 'dark';
    const current = S.cfg.accent || 'ysu';
    row.innerHTML = S.accents.map((a) => {
      const c1 = dark ? a.dark : a.light;
      const c2 = dark ? (a.pair_dark || a.dark) : (a.pair_light || a.light);
      return `<button class="swatch ${a.id === current ? 'active' : ''}" type="button" data-accent="${esc(a.id)}" title="${esc(a.label)}">` +
        `<span class="swatch-dot" style="background:linear-gradient(135deg,${esc(c1)},${esc(c2)})">${icon('check')}</span><span>${esc(a.label)}</span></button>`;
    }).join('');
    row.querySelectorAll('.swatch').forEach((b) => b.addEventListener('click', () => pickAccent(b.dataset.accent)));
  }

  async function pickAccent(id) {
    S.cfg.accent = id;
    applyTheme(); renderAccents();
    await call('set_accent', id);
  }

  // ------------------------------------------------------------ 流量用量
  function fmtMb(mb) {
    const v = Number(mb || 0);
    if (v >= 1024 * 1024) return (v / 1048576).toFixed(2) + ' TB';
    if (v >= 1024) { const gb = v / 1024; return (gb < 10 ? gb.toFixed(2) : gb.toFixed(1)) + ' GB'; }
    return v >= 1 ? Math.round(v) + ' MB' : v.toFixed(2) + ' MB';
  }
  function fmtTs(ts) { return ts ? new Date(ts * 1000).toLocaleString() : '—'; }

  let usageTab = 'today';

  function renderUsageChart() {
    const t = S.traffic || {}, usage = t.usage || {};
    const chart = ((usage.charts || {})[usageTab]) || { series: [], range: '', note: '' };
    const totals = ((usage.totals || {})[usageTab]) || { total_mb: 0, campus_mb: 0 };
    document.querySelectorAll('#usageTabs .seg-btn').forEach((b) => b.classList.toggle('active', b.dataset.usage === usageTab));
    const series = chart.series || [];
    const max = Math.max(1, ...series.map((x) => Math.max(0, Number(x.total || x.campus || 0))));
    if ($('usageRange')) $('usageRange').textContent = chart.range || '—';
    if ($('usageTotal')) $('usageTotal').textContent = fmtMb(totals.total_mb || 0);
    if ($('usageCampus')) $('usageCampus').textContent = fmtMb(totals.campus_mb || totals.total_mb || 0);
    if ($('usagePeak')) $('usagePeak').textContent = '峰值 ' + fmtMb(max);
    if ($('usageFootNote')) {
      let footNote = chart.note || '';
      const snap = t.snapshot || {};
      const snapTotal = Number(snap.total_mb || 0);
      const snapUsed = Number(snap.used_mb || 0);
      const monthTotal = Number(((usage.totals || {}).month || {}).total_mb || 0);
      if (snapTotal > 0 && monthTotal > snapTotal + 1) {
        footNote += '；本月明细合计 ' + fmtMb(monthTotal) + '（含加油包/套餐外流量），总览卡为套餐内额度 ' + fmtMb(snapTotal);
      } else if (usageTab === 'month' && snapUsed > monthTotal + 1024) {
        const recN = Number(usage.records_total || usage.records || 0);
        footNote += '；官方总览的已用流量 ' + fmtMb(snapUsed) + ' 是实时累计值（包含尚未结算的本次上网），比明细多 '
          + fmtMb(snapUsed - monthTotal) + '（已结算 ' + recN + ' 条记录）';
      }
      $('usageFootNote').textContent = footNote;
    }
    const bars = $('usageBars');
    if (bars) {
      bars.className = 'usage-bars' + (usageTab === 'today' ? '' : ' tight');
      const sparse = usageTab === 'month';  // 本月每天：只标出 1、5、10… 日，避免挤在一起
      bars.innerHTML = series.map((x, idx) => {
        const v = Math.max(0, Number(x.total || x.campus || 0));
        const h = v > 0 ? Math.max(3, Math.round(v / max * 100)) : 0;
        const tip = (x.tip || x.label || '') + '：校园网流量 ' + fmtMb(v);
        const showLabel = !sparse || idx === 0 || idx === series.length - 1 || (idx + 1) % 5 === 0 || x.current;
        return '<div class="ubar' + (x.current ? ' current' : '') + (x.future ? ' future' : '') + (v > 0 ? ' has' : '') + '" title="' + esc(tip) + '">' +
          '<div class="ubar-stack"><i class="c" style="height:' + h + '%"></i></div>' +
          '<span class="ubar-label' + (showLabel ? '' : ' off') + '">' + esc(x.label || '') + '</span></div>';
      }).join('');
    }
  }

  function renderTraffic() {
    const t = S.traffic || {}, snap = t.snapshot || {}, st = t.settings || {};
    const ok = !!snap.ok;
    const scope = $('trafficScope');
    if (scope) {
      scope.textContent = snap.scope_label || '校园网流量';
      scope.className = 'traffic-scope campus';
    }
    if ($('trafficPlan')) $('trafficPlan').textContent = ok ? (snap.plan || '—') : '尚未获取官方数据';
    const pill = $('trafficStatePill');
    if (pill) {
      const leftMb = Number(snap.left_mb || 0), leftPct = Number(snap.left_percent || 0);
      if (ok && leftMb <= 0.5) { pill.textContent = '套餐内流量已用完'; pill.className = 'traffic-state bad'; }
      else if (ok && leftPct > 0 && leftPct <= 10) { pill.textContent = '剩余不足 ' + leftPct.toFixed(1) + '%'; pill.className = 'traffic-state warn'; }
      else { pill.textContent = ''; pill.className = 'traffic-state hidden'; }
    }
    const meta = $('trafficMeta');
    if (meta) {
      const parts = [];
      if (t.account && t.account.username) parts.push('账号 ' + t.account.username);
      if (t.account && t.account.service) parts.push('登录服务 ' + t.account.service);
      if (ok && snap.ts) parts.push('更新 ' + fmtTs(snap.ts));
      meta.textContent = parts.join(' · ') || '—';
    }
    if ($('trafficRemain')) $('trafficRemain').textContent = ok ? fmtMb(snap.left_mb) : '—';
    if ($('trafficUsed')) $('trafficUsed').textContent = ok ? fmtMb(snap.used_mb) : '—';
    if ($('trafficTotal')) $('trafficTotal').textContent = ok ? fmtMb(snap.total_mb) : '—';
    if ($('trafficBalance')) $('trafficBalance').textContent = ok ? (snap.balance_text || '—') : '—';
    if ($('trafficCycle')) $('trafficCycle').textContent = ok ? ((snap.cycle || '—') + (snap.days_left ? '（剩 ' + snap.days_left + ' 天）' : '')) : '—';
    const pctVal = ok ? Math.max(0, Math.min(100, Number(snap.used_percent || 0))) : 0;
    if ($('trafficPct')) $('trafficPct').textContent = ok ? pctVal.toFixed(1) + '%' : '—';
    const ring = $('trafficRing');
    if (ring) {
      const col = pctVal >= 90 ? '#F87171' : pctVal >= 70 ? '#F6B84B' : 'var(--accent)';
      ring.style.background = 'conic-gradient(' + col + ' ' + pctVal + '%, var(--glass-3) 0)';
      ring.className = 'gauge-ring' + (pctVal >= 90 ? ' bad' : pctVal >= 70 ? ' warn' : '');
    }
    const fill = $('trafficBarFill');
    if (fill) {
      fill.style.width = pctVal + '%';
      fill.className = pctVal >= 90 ? 'bad' : pctVal >= 70 ? 'warn' : '';
    }
    const note = $('trafficNote');
    if (note) {
      if (t.error) { note.textContent = '官方流量查询失败：' + t.error; note.className = 'traffic-note bad'; }
      else if (!ok) { note.textContent = '正在获取官方流量数据…（需要已保存可用的账号密码；请确认已连接校园网）'; note.className = 'traffic-note'; }
      else {
        const exhausted = Number(snap.left_mb || 0) <= 0.5 && Number(snap.total_mb || 0) > 0;
        note.textContent = [exhausted ? '套餐内流量已用完，继续上网将优先消耗套餐外流量或加油包' : '',
          snap.scope_note, snap.rule ? '计费规则：' + snap.rule : '', snap.policy ? '套餐标识：' + snap.policy : '']
          .filter(Boolean).join(' · ');
        note.className = exhausted ? 'traffic-note bad' : 'traffic-note';
      }
    }
    const buckets = $('trafficBuckets');
    if (buckets) {
      const rows = [];
      (snap.buckets || []).forEach((b) => {
        rows.push('<div class="tb-row"><div class="tb-name"><b>' + esc(b.name || '') + '</b><span>' + esc(b.item || '') + '</span></div>' +
          '<div class="tb-val">剩余 ' + esc(fmtMb(b.left_mb)) + ' / ' + esc(fmtMb(b.total_mb)) + ' · 已用 ' + esc(Number(b.percent || 0).toFixed(1)) + '%</div></div>');
      });
      (snap.beyond || []).forEach((b) => {
        rows.push('<div class="tb-row"><div class="tb-name"><b>套餐外可用</b><span>' + esc(b.label || '') + '</span></div>' +
          '<div class="tb-val">' + esc(b.left_text || fmtMb(b.left_mb)) + (b.total_text ? ' / ' + esc(b.total_text) : '') + '</div></div>');
      });
      buckets.innerHTML = rows.join('');
    }
    const pkg = $('trafficPackages');
    if (pkg) {
      if ($('pkgBalance')) $('pkgBalance').textContent = ok ? ('余额 ' + (snap.balance_text || '—')) : '官方自助服务';
      const list = snap.packages || [];
      if (!ok) pkg.innerHTML = '<div class="pkg-empty">获取官方数据后可查看可用加油包</div>';
      else if (!list.length) pkg.innerHTML = '<div class="pkg-empty">当前账号没有可用的流量加油包</div>';
      else pkg.innerHTML = list.map((p) => {
        const limit = (p.can_purchase !== undefined && p.can_purchase !== null && p.can_purchase !== '') ? Number(p.can_purchase) : null;
        const exhausted = limit === 0;
        const disabled = exhausted || !p.affordable;
        const reason = exhausted ? '本周期次数已用完' : (!p.affordable ? '余额不足' : '');
        const limitText = p.limit === -1 ? '不限购买次数' : (limit !== null ? ('本周期可购 ' + limit + ' 次') : '次数以官方为准');
        return '<div class="pkg-row"><div class="pkg-main"><div class="pkg-name">' + esc(p.name || '流量加油包') +
          ' <span class="pkg-size">' + esc(p.size_text || '') + '</span></div><div class="pkg-sub">费用 ' + esc(p.fee_text || '') +
          ' · ' + esc(limitText) + (reason ? ' · ' + esc(reason) : '') + '</div></div>' +
          '<button class="btn btn-outline btn-sm pkg-use" data-pkg="' + esc(p.uuid || '') + '"' + (disabled ? ' disabled' : '') + '>' + icon('play') + '使用</button></div>';
      }).join('');
    }
    renderUsageChart();
    if ($('trafficAlertEnabled')) $('trafficAlertEnabled').checked = !!st.alert_enabled;
    if ($('trafficTiers') && document.activeElement !== $('trafficTiers')) $('trafficTiers').value = st.tiers || '20%,10%,5%';
    const ivSel = $('trafficInterval');
    if (ivSel) {
      const mins = String(Math.max(3, Math.round((Number(st.interval) || 600) / 60)));
      if (!Array.prototype.some.call(ivSel.options, (o) => o.value === mins)) {
        const o = document.createElement('option'); o.value = mins; o.textContent = '每 ' + mins + ' 分钟'; ivSel.appendChild(o);
      }
      ivSel.value = mins;
    }
    const an = $('trafficAlertNote');
    if (an) {
      const a = t.alert_state || {};
      let txt = '本地提醒（界面提示 + 托盘气泡，不对外发送）';
      if ((a.alerted || []).length) txt += ' · 本周期已提醒：' + a.alerted.join('、');
      if ((a.last || []).length) { const l = a.last[a.last.length - 1]; txt += ' · 最近提醒：' + (l.tier || '') + '（' + fmtTs(l.at) + '）'; }
      an.textContent = txt;
    }
  }

  async function loadTraffic() {
    const res = await call('get_traffic');
    if (res) { S.traffic = Object.assign({}, S.traffic, res); renderTraffic(); }
  }

  async function refreshTraffic() {
    const btn = $('trafficRefreshBtn');
    if (btn) { btn.classList.add('loading'); btn.disabled = true; }
    const res = await call('refresh_traffic');
    if (btn) { btn.classList.remove('loading'); btn.disabled = false; }
    if (res) { S.traffic = Object.assign({}, S.traffic, res); renderTraffic(); }
    toast((res && res.message) || '官方流量数据已更新', res && res.ok ? 'success' : 'warning');
  }

  async function saveTrafficSettings() {
    const res = await call('save_traffic_settings', {
      enabled: $('trafficAlertEnabled').checked,
      tiers: $('trafficTiers').value.trim(),
      interval: parseInt($('trafficInterval').value, 10) || 10
    });
    if (res) { S.traffic = Object.assign({}, S.traffic, res); renderTraffic(); }
    toast((res && res.message) || (res && res.ok ? '流量预警设置已保存' : '保存失败'), res && res.ok ? 'success' : 'error');
  }

  async function useTrafficPackage(uuid) {
    const t = S.traffic || {}, snap = t.snapshot || {};
    const p = (snap.packages || []).find((x) => x.uuid === uuid) || {};
    const html = '<div style="line-height:1.95">将通过<b>燕山大学校园网自助服务</b>官方接口使用流量加油包：</div>' +
      '<div class="detail-list" style="margin:10px 0"><div class="detail-row"><span class="k">名称</span><span class="v">' + esc(p.name || '流量加油包') + '</span></div>' +
      '<div class="detail-row"><span class="k">加油量</span><span class="v">' + esc(p.size_text || '—') + '</span></div>' +
      '<div class="detail-row"><span class="k">费用</span><span class="v">' + esc(p.fee_text || '—') + '（当前余额 ' + esc(snap.balance_text || '—') + '）</span></div></div>' +
      '<div style="font-size:12px;color:var(--muted);line-height:1.7">费用将从账户余额扣除，流量立即生效且当月有效、月底清零，不会顺延至下月；操作不可撤销。</div>';
    const v = await openModal({
      title: '使用流量加油包', icon: 'alert', tone: 'bad', html,
      buttons: [{ label: '取消', cls: 'btn-ghost', value: false }, { label: '确认使用', cls: 'btn-soft-danger', value: true }],
      enterIndex: 1, cancelValue: false
    });
    if (v !== true) return;
    const btns = Array.prototype.slice.call(document.querySelectorAll('#trafficPackages .pkg-use'));
    btns.forEach((b) => { b.disabled = true; });
    const btn = document.querySelector('[data-pkg="' + uuid + '"]');
    if (btn) btn.classList.add('loading');
    try {
      const res = await call('use_traffic_package', uuid);
      if (res) { S.traffic = Object.assign({}, S.traffic, res); renderTraffic(); }
      toast((res && res.message) || '操作失败', res && res.ok ? 'success' : 'error');
    } finally {
      if (btn) btn.classList.remove('loading');
    }
  }

  function fillSettings() {
    const c = S.cfg || {};
    document.querySelectorAll('#appearanceSeg .seg-btn').forEach((b) => b.classList.toggle('active', b.dataset.value === (c.appearance || 'dark')));
    renderAccents();
    $('autoWifi').checked = !!c.auto_wifi;
    $('reconnectEnabled').checked = !!c.auto_reconnect_enabled;
    $('reconnectInterval').value = c.auto_reconnect_interval || 5;
    const useSaved = c.auto_reconnect_use_saved_account !== false;
    $('rcSaved').checked = useSaved; $('rcCustom').checked = !useSaved;
    $('rcCustomBox').classList.toggle('show', !useSaved);
    $('rcUser').value = c.auto_reconnect_username || '';
    $('rcPwd').value = '';
    $('rcPwd').placeholder = S.hasReconnectPassword ? '已保存密码（留空表示不修改）' : '指定密码';
    S.rcService = c.auto_reconnect_service || '校园网';
    // 旧版本保存的账号：配置用户名称为空时自动带入最近保存的账号与运营商，避免升级后看起来“账号密码没了”
    let loginUser = c.username || '';
    let loginSvc = c.service || '校园网';
    let fallbackSaved = null;
    if (!loginUser) {
      fallbackSaved = (S.savedAccounts || []).find((a) => a && a.username) || null;
      if (fallbackSaved) { loginUser = fallbackSaved.username; loginSvc = fallbackSaved.service || loginSvc; }
    }
    S.loginService = loginSvc;
    renderChips($('rcServiceChips'), SERVICE_LIST, S.rcService, (v) => { S.rcService = v; });
    renderChips($('serviceChips'), SERVICE_LIST, S.loginService, (v) => { S.loginService = v; });
    if (!S.manualLogin && document.activeElement !== $('loginUser') && !$('loginUser').value) $('loginUser').value = loginUser;
    $('savePwd').checked = !!(c.save_password || (fallbackSaved && fallbackSaved.has_password));
    $('autoLogin').checked = !!c.auto_login;
    $('startupSwitch').checked = !!S.startupEnabled;
    $('minimizeTraySwitch').checked = !!c.minimize_to_tray;
    $('dropPoints').value = c.drop_points || '';
    $('dropWindow').value = (c.drop_window_minutes === undefined || c.drop_window_minutes === null) ? 10 : c.drop_window_minutes;
    $('dropFast').value = (c.drop_fast_seconds === undefined || c.drop_fast_seconds === null) ? 15 : c.drop_fast_seconds;
    updateDropHint();
    $('cfgDirText').textContent = (S.configDir ? S.configDir + '\\gui_config.json' : '~/.ysunetlogin/gui_config.json');
    $('sideVersion').textContent = 'v' + S.version;
    $('aboutVersion').textContent = 'v' + S.version + ' · 极光玻璃界面';
    renderWifiSettings();
    renderLoginHint(); renderMonitor();
  }

  function applyState(st) {
    if (!st) return;
    if ('online' in st && st.online !== undefined) S.online = st.online;
    if ('data' in st) S.sdata = st.data || {};
    if ('error' in st) S.serr = st.error || '';
    if ('wifi' in st) S.wifi = st.wifi || '';
    if ('internet' in st) S.internet = st.internet;
  }

  // ------------------------------------------------------------------ 动作
  let infoRetryTimer = 0, infoRetryCount = 0;
  function ensureStatusInfo() {
    const d = S.sdata || {};
    if (!(S.online === true && !(d.username || d.ip))) { infoRetryCount = 0; return; }
    if (infoRetryTimer || infoRetryCount >= 3) return;
    infoRetryCount += 1;
    infoRetryTimer = setTimeout(async () => {
      infoRetryTimer = 0;
      await refreshStatus(true);
      ensureStatusInfo();
    }, 1000);
  }

  async function refreshStatus(auto) {
    const btn = $('statusRefresh'), hero = $('heroRefresh');
    if (!auto) { if (btn) btn.classList.add('loading'); if (hero) hero.classList.add('spinning'); }
    const res = await call('refresh_status', !!auto);
    if (btn) btn.classList.remove('loading');
    if (hero) hero.classList.remove('spinning');
    if (res && res.state) { applyState(res.state); renderShell(); renderStatus(); }
    ensureStatusInfo();
  }

  async function doLogin(captcha) {
    if (S.busyLogin) return;
    const username = $('loginUser').value.trim(), password = $('loginPwd').value;
    const service = S.loginService || '校园网';
    if (!username) { toast('请输入学号或工号', 'warning'); $('loginUser').focus(); return; }
    const savedPwdReady = !!(S.hasPassword && S.cfg.save_password && username === (S.cfg.username || '')) ||
      (S.savedAccounts || []).some((a) => a.username === username && a.has_password);
    if (!password && !savedPwdReady) {
      toast('请输入密码', 'warning'); $('loginPwd').focus(); return;
    }
    S.busyLogin = true; renderLoginButtons();
    const savePwd = $('savePwd').checked, autoLogin = $('autoLogin').checked;
    const res = await call('login', username, password, service, savePwd, autoLogin, captcha || null);
    S.busyLogin = false;
    if (res && res.captcha && !captcha) {
      renderLoginButtons();
      openCaptchaModal(async (code) => { if (code) await doLogin(code); });
      return;
    }
    if (res && res.state) applyState(res.state);
    if (res && res.has_password !== undefined) S.hasPassword = !!res.has_password;
    if (res && res.saved_accounts) S.savedAccounts = res.saved_accounts;
    if (res && res.ok) {
      S.cfg.username = username; S.cfg.service = service; S.cfg.save_password = savePwd; S.cfg.auto_login = autoLogin;
      $('loginPwd').value = '';
      toast(res.message || '登录成功', 'success');
    } else {
      toast((res && res.message) || '登录失败', 'error');
    }
    renderSavedAccounts(); renderShell(); renderStatus(); renderLoginHint();
  }

  function openCaptchaModal(callback) {
    openModal({
      title: '安全验证', icon: 'shield', tone: 'warn',
      html: `<div>本次登录触发了安全验证，请输入验证码后继续登录。</div><input id="captchaInput" class="input" placeholder="请输入验证码" maxlength="16" autocomplete="off">`,
      buttons: [
        { label: '取消', cls: 'btn-ghost', value: null },
        {
          label: '验证并登录', cls: 'btn-primary',
          onClick: (root) => { const v = (root.querySelector('#captchaInput').value || '').trim(); if (!v) return false; return v; }
        }
      ],
      enterIndex: 1, cancelValue: null
    }).then((code) => { if (code) callback(String(code)); });
  }

  async function doLogout() {
    if (S.online !== true) { toast('当前尚未登录校园网', 'info'); return; }
    if (!(await confirmDialog('确认下线', '确定要退出当前校园网的登录状态吗？', '退出登录', true))) return;
    const btn = $('logoutBtn'); if (btn) { btn.disabled = true; btn.classList.add('loading'); }
    const res = await call('logout');
    if (btn) { btn.classList.remove('loading'); btn.disabled = false; }
    if (res && res.state) applyState(res.state);
    if (res && res.ok) {
      S.device = null; S.account = null; S.otherDevices = { '提示': '当前未登录，无其他在线设备' };
      renderDevice(); renderAccount(); renderOtherDevices();
      toast(res.message || '已退出校园网登录', 'success');
    } else toast((res && res.message) || '下线失败', 'error');
    renderShell(); renderStatus(); renderLoginHint();
  }

  async function checkInternet() {
    if (S.internetChecking) return;
    S.internetChecking = true; renderStatus();
    const btn = $('internetBtn'); if (btn) btn.classList.add('loading');
    const res = await call('check_internet');
    S.internetChecking = false; if (btn) btn.classList.remove('loading');
    if (res && res.state) applyState(res.state);
    renderStatus();
    toast(res && res.ok ? `外网连通正常 · ${res.latency_ms} ms` : '外网不可达，请检查网络', res && res.ok ? 'success' : 'warning');
  }

  function wifiNowText() {
    const link = (S.wifiInfo && S.wifiInfo.link) || {};
    const parts = [];
    parts.push('当前 WiFi：' + (S.wifi || '未连接'));
    if (link.egress === 'ethernet' || (link.wired_ok && link.egress === 'ethernet')) parts.push('有线在线');
    return parts.join(' · ');
  }

  function renderWifiNow() {
    const el = $('wifiNow');
    if (el) el.textContent = wifiNowText();
  }

  function renderWifiSettings() {
    const snap = S.wifiInfo || {};
    const profiles = Array.isArray(snap.profiles) ? snap.profiles : [];
    const preferred = (S.cfg && S.cfg.wifi_preferred_ssid) || snap.preferred || '';
    const prefSel = $('wifiPreferred');
    if (prefSel) {
      const keep = document.activeElement === prefSel ? prefSel.value : null;
      prefSel.innerHTML = `<option value="">自动选择（当前 / 已保存最优）</option>` +
        profiles.map((p) => `<option value="${esc(p)}">${esc(p)}</option>`).join('');
      const val = keep !== null ? keep : preferred;
      prefSel.value = profiles.indexOf(val) >= 0 ? val : '';
    }
    const sel = $('wifiSelect');
    if (sel) {
      const keep = document.activeElement === sel ? sel.value : null;
      const cur = keep || S.wifi || preferred || '';
      sel.innerHTML = profiles.length
        ? profiles.map((p) => `<option value="${esc(p)}">${esc(p)}${p === S.wifi ? '（当前）' : ''}</option>`).join('')
        : `<option value="">未找到已保存的 WiFi</option>`;
      if (cur && profiles.indexOf(cur) >= 0) sel.value = cur;
      else if (profiles.length) sel.value = profiles[0];
    }
    renderWifiNow();
  }

  async function loadWifi() {
    const res = await call('get_wifi');
    if (!res) return;
    S.wifiInfo = { ssid: res.ssid || '', profiles: res.profiles || [], preferred: res.preferred || '', link: res.link || {} };
    if (res.ssid !== undefined) S.wifi = res.ssid || '';
    renderShell(); renderStatus(); renderWifiSettings();
  }

  async function connectWifi(ssid) {
    const target = typeof ssid === 'string' ? ssid.trim() : '';
    const btn = $('wifiConnectBtn'), quick = $('quickWifi');
    [btn, quick].forEach((b) => { if (b) b.classList.add('loading'); });
    const res = await call('connect_wifi', target || null);
    [btn, quick].forEach((b) => { if (b) b.classList.remove('loading'); });
    if (res) {
      if (res.ssid !== undefined) S.wifi = res.ssid || '';
      if (Array.isArray(res.profiles)) S.wifiInfo = { ssid: res.ssid || '', profiles: res.profiles, preferred: res.preferred || '', link: res.link || {} };
      if (res.preferred !== undefined && S.cfg) S.cfg.wifi_preferred_ssid = res.preferred;
      toast(res.ok ? ('WiFi：' + res.message) : ('WiFi 连接失败：' + res.message), res.ok ? 'success' : 'error');
    }
    renderShell(); renderStatus(); renderWifiSettings();
  }

  // ------------------------------------------------------------ 其他在线设备
  function renderOtherDevices() {
    const body = $('otherDevicesBody'), st = $('otherDevicesStatus'), btn = $('kickOthersBtn');
    if (!body || !st) return;
    const data = S.otherDevices;
    if (data === null) {
      st.textContent = '正在获取在线设备列表…'; st.className = 'card-status';
      body.innerHTML = skeletonBlock(); if (btn) btn.disabled = true; return;
    }
    const list = Array.isArray(data.devices) ? data.devices : [];
    const others = list.filter((d) => !d.is_current);
    if (data['提示']) {
      st.textContent = ''; st.className = 'card-status';
      body.innerHTML = emptyState('device', data['提示'], '在线设备列表需要在已登录校园网的状态下查询');
      if (btn) btn.disabled = true; return;
    }
    if (!others.length) {
      st.textContent = '当前没有其他在线设备'; st.className = 'card-status';
      body.innerHTML = `<div class="detail-list"><div class="detail-row"><span class="k">在线终端</span><span class="v">仅本机在线（${esc((list.find((d) => d.is_current) || {}).name || '当前设备')}）</span></div></div>`;
      if (btn) btn.disabled = true; return;
    }
    st.textContent = `其他在线设备 · ${others.length} 台`; st.className = 'card-status good';
    if (btn) btn.disabled = false;
    body.innerHTML = `<div class="detail-list">` + others.map((d) =>
      `<div class="detail-row" style="align-items:center;gap:12px">` +
      `<span class="k" style="min-width:96px"><b>${esc(d.name)}</b><br><span style="font-size:11.5px;color:var(--muted)">${esc(d.type)}${d.is_current ? ' · 本机' : ''}</span></span>` +
      `<span class="v" style="flex:1;line-height:1.7">IP：${esc(d.ip)}<br><span style="font-size:11.5px;color:var(--muted)">MAC：${esc(d.mac)} · 接入：${esc(d.access_time)} · 在线 ${esc(d.duration)}</span></span>` +
      (d.is_current ? `<span class="pill">本机</span>` : `<button class="btn btn-soft-danger btn-sm" data-kick="${esc(d.uuid)}" data-name="${esc(d.name)}"><span data-icon="power"></span>下线</button>`) +
      `</div>`).join('') + `</div>`;
    hydrateIcons(body);
    body.querySelectorAll('[data-kick]').forEach((b) => b.addEventListener('click', () => kickDevice(b.dataset.kick, b.dataset.name)));
  }

  async function loadOtherDevices(force) {
    if (S.otherLoading) return;
    if (!force && S.otherDevices && !S.otherDevices['提示']) { renderOtherDevices(); return; }
    S.otherLoading = true;
    if (!S.otherDevices) renderOtherDevices();
    const btn = $('otherDevicesRefresh'); if (btn) btn.classList.add('loading');
    const res = await call('refresh_other_devices');
    S.otherLoading = false; if (btn) btn.classList.remove('loading');
    S.otherDevices = res && res.devices ? res : { '提示': (res && res.message) || '在线设备列表获取失败' };
    renderOtherDevices();
  }

  async function kickDevice(uuid, name) {
    if (!uuid) return;
    if (!(await confirmDialog('下线其他设备', `确定要下线「${name || '该设备'}」吗？该设备将立即断开校园网连接。`, '确认下线', true))) return;
    const res = await call('kick_device', uuid);
    if (res && res.ok) {
      S.otherDevices = { devices: res.devices || [] };
      toast(res.message || '已下线该设备', 'success');
    } else {
      toast((res && res.message) || '下线失败', 'error');
    }
    renderOtherDevices();
    loadOtherDevices(true);
  }

  async function kickOthers() {
    const others = ((S.otherDevices && S.otherDevices.devices) || []).filter((d) => !d.is_current);
    if (!others.length) { toast('当前没有其他在线设备', 'info'); return; }
    if (!(await confirmDialog('下线其他设备', `确定要下线全部 ${others.length} 台其他在线设备吗？本机不会受影响。`, '全部下线', true))) return;
    const res = await call('kick_other_devices');
    if (res && res.ok) {
      S.otherDevices = { devices: res.devices || [] };
      toast(res.message || '已下线其他设备', 'success');
    } else {
      toast((res && res.message) || '下线失败', 'error');
    }
    renderOtherDevices();
    loadOtherDevices(true);
  }

  // ------------------------------------------------------------ 无人值守守护
  function renderDaemon() {
    const info = S.daemon || {};
    const pill = $('daemonPill'), desc = $('daemonDesc'), installBtn = $('daemonInstallBtn'), uninstallBtn = $('daemonUninstallBtn'), refreshBtn = $('daemonRefreshBtn');
    if (!pill || !desc) return;
    const st = info.status || {};
    let label = '未安装', tone = 'off';
    let text = '后台自动重连未安装；当前只在打开本窗口时自动检查与重连（关闭窗口后停止）。建议安装后台自动重连，实现关闭窗口后无人值守。';
    if (daemonPending) {
      label = '等待管理员确认…'; tone = 'warn';
      text = (daemonPending.action === 'install' ? '已发起安装请求：' : '已发起卸载请求：') +
        '请在系统弹出的确认窗口中点“是”（若窗口没出现，请看任务栏闪烁的盾牌图标）。完成后这里会自动显示结果并刷新状态。';
    } else if (info.orphan_running) {
      label = '残留进程'; tone = 'warn';
      text = '检测到后台服务仍在运行，但开机启动任务已不存在（通常是旧版本留下的）。请点击「卸载后台自动重连」清理，或重新安装覆盖。';
    } else if (info.running) {
      label = '运行中'; tone = 'good';
      const state = st.online ? '已联网' : (st.probe_state === 'no_link' ? '没有网络连接' : '尚未登录校园网');
      text = `后台自动重连运行中 · ${state} · 当前网络：${st.egress === 'wifi' ? ('WiFi ' + (st.wifi_ssid || '')) : (st.egress === 'ethernet' ? '有线' : '无')}` +
        (st.message ? ` · ${st.message}` : '') + (st.consecutive_failures ? ` · 连续失败 ${st.consecutive_failures} 次` : '');
      if (info.config_ok === false) text += ' · 后台没有可用的账号密码：请点击「安装并启用后台自动重连」重新保存';
    } else if (info.installed) {
      label = '已安装未运行'; tone = 'warn';
      if (info.partial) {
        text = '检测到残留的自动检查任务（主服务不存在）；请点击「安装并启用后台自动重连」重新安装，或点击「卸载后台自动重连」清理。';
      } else if (info.alive) {
        text = '开机任务和后台服务都存在，但最近运行状态还没更新（可能正在启动或卡住）；请稍等几秒后刷新，后台会在 5 分钟内自动处理。';
      } else {
        text = '开机任务已安装，但后台服务没有在运行（可能被系统停止，或刚安装还没启动）；点击「安装并启用后台自动重连」可以重新启动，后台也会在 5 分钟内尝试启动。';
      }
    }
    pill.textContent = label; pill.className = 'pill ' + tone;
    desc.textContent = text;
    const pending = !!daemonPending;
    if (installBtn) installBtn.disabled = pending || !!(info.running && info.installed && info.config_ok !== false);
    if (uninstallBtn) uninstallBtn.disabled = pending || !(info.installed || info.orphan_running);
    if (refreshBtn) refreshBtn.disabled = pending;
  }

  async function loadDaemon() {
    if (daemonPending) return;
    const res = await call('daemon_status');
    if (res && res.daemon) { S.daemon = res.daemon; renderDaemon(); }
  }

  function startDaemonPending(action, jobId, message) {
    daemonPending = { action, job: jobId, deadline: Date.now() + 150000 };
    renderDaemon();
    if (message) toast(message, 'info');
    setTimeout(pollDaemonAction, 700);
  }

  async function pollDaemonAction() {
    if (!daemonPending) return;
    const cur = daemonPending;
    const res = await call('daemon_action', cur.job);
    if (daemonPending !== cur) return;
    if (res && res.state === 'done') {
      daemonPending = null;
      toast(res.message || (res.ok ? '操作完成' : '操作失败'), res.ok ? 'success' : 'error');
      await loadDaemon();
      if (res.ok && res.action === 'uninstall') refreshStatus(true);
      return;
    }
    if (Date.now() > cur.deadline) {
      daemonPending = null;
      toast('未收到执行结果：可能已取消管理员授权或操作超时，请点击「刷新状态」确认当前状态', 'warning');
      renderDaemon();
      loadDaemon();
      return;
    }
    setTimeout(pollDaemonAction, 800);
  }

  async function installDaemon() {
    const res = await call('install_daemon');
    if (!res || !res.ok) {
      toast((res && res.message) || '安装失败', 'error');
      if (res && res.daemon) { S.daemon = res.daemon; renderDaemon(); }
      return;
    }
    if (res.daemon) { S.daemon = res.daemon; }
    if (res.pending && res.job_id) {
      startDaemonPending('install', res.job_id, res.message);
    } else {
      renderDaemon();
      toast(res.message || '后台自动重连服务已安装并正在运行', 'success');
      loadDaemon();
    }
  }

  async function uninstallDaemon() {
    if (!(await confirmDialog('卸载后台自动重连', '卸载后会移除开机自启任务，结束后台服务并清除其中保存的加密账号密码；之后断网自动重连只在打开本窗口时生效。确定继续吗？', '确认卸载', true))) return;
    const res = await call('uninstall_daemon');
    if (!res || !res.ok) {
      toast((res && res.message) || '卸载失败', 'error');
      if (res && res.daemon) { S.daemon = res.daemon; renderDaemon(); }
      return;
    }
    if (res.daemon) { S.daemon = res.daemon; }
    if (res.pending && res.job_id) {
      startDaemonPending('uninstall', res.job_id, res.message);
    } else {
      renderDaemon();
      toast(res.message || '后台自动重连当前未安装，无需卸载', 'info');
      loadDaemon();
    }
  }

  async function loadDevice() {
    if (deviceLoading) return;
    deviceLoading = true;
    S.device = null; renderDevice();
    const btn = $('deviceRefresh'); if (btn) btn.classList.add('loading');
    const res = await call('refresh_device');
    deviceLoading = false; if (btn) btn.classList.remove('loading');
    S.device = (res && res.data) || { '提示': '获取失败' };
    renderDevice();
    if (res && !res.ok && res.message && S.device && !S.device['提示']) toast(res.message, 'error');
    loadOtherDevices(true);
  }

  async function loadAccount() {
    if (accountLoading) return;
    accountLoading = true;
    S.account = null; renderAccount();
    const btn = $('accountRefresh'); if (btn) btn.classList.add('loading');
    const res = await call('refresh_account');
    accountLoading = false; if (btn) btn.classList.remove('loading');
    S.account = (res && res.data) || { '提示': '获取失败' };
    renderAccount();
  }

  async function saveReconnect(silent) {
    const intervalRaw = parseInt($('reconnectInterval').value, 10);
    const wRaw = parseInt($('dropWindow').value, 10), fRaw = parseInt($('dropFast').value, 10);
    const payload = {
      enabled: $('reconnectEnabled').checked,
      interval: isNaN(intervalRaw) ? 5 : intervalRaw,
      use_saved: $('rcSaved').checked,
      username: $('rcUser').value.trim(),
      service: S.rcService,
      drop_points: $('dropPoints').value,
      drop_window_minutes: isNaN(wRaw) ? 10 : wRaw,
      drop_fast_seconds: isNaN(fRaw) ? 15 : fRaw
    };
    const pwd = $('rcPwd').value;
    if (pwd) payload.password = pwd;
    const res = await call('save_reconnect', payload);
    if (res && res.ok) {
      S.cfg = Object.assign(S.cfg, res.config || {});
      S.monitor = res.monitor || S.monitor;
      S.hasReconnectPassword = !!res.has_reconnect_password;
      $('rcPwd').value = '';
      $('rcPwd').placeholder = S.hasReconnectPassword ? '已保存密码（留空表示不修改）' : '指定密码';
      $('reconnectInterval').value = S.cfg.auto_reconnect_interval;
      $('dropPoints').value = S.cfg.drop_points || '';
      $('dropWindow').value = S.cfg.drop_window_minutes;
      $('dropFast').value = S.cfg.drop_fast_seconds;
      updateDropHint();
      renderMonitor();
      if (!silent) {
        const pts = previewDropPoints(S.cfg.drop_points || '');
        const extra = (pts.length && S.cfg.drop_window_minutes > 0)
          ? `；掉线前后加密检测：${pts.length} 个时间点，前后 ±${S.cfg.drop_window_minutes} 分钟，每 ${S.cfg.drop_fast_seconds} 秒检查一次`
          : '；掉线前后加密检测未启用';
        toast(`自动重连设置已保存（${S.cfg.auto_reconnect_enabled ? '已启用' : '已关闭'}，每 ${S.cfg.auto_reconnect_interval} 分钟检测${extra}）`, 'success');
      }
    } else {
      toast('保存失败：' + ((res && res.message) || '未知错误'), 'error');
    }
    return res;
  }

  async function runMonitorNow() {
    const res = await call('run_monitor_now');
    if (res && res.started) toast('已开始检测当前网络状态…', 'info');
    else toast((res && res.message) || '无法启动检测', 'warning');
  }

  async function showAccountForm() {
    const html = `
      <div class="field"><label for="accFormUser">学号 / 工号</label>
        <input id="accFormUser" class="input" type="text" placeholder="请输入学号或工号" maxlength="32" autocomplete="off" spellcheck="false"></div>
      <div class="field"><label for="accFormPwd">密码</label>
        <input id="accFormPwd" class="input" type="password" placeholder="请输入密码" maxlength="64" autocomplete="off">
        <div class="field-hint" style="color:var(--muted)">仅保存在这台电脑本机，使用 Windows 系统加密；保存过程不联网，未连接校园网也可以保存</div></div>
      <div class="field"><label for="accFormService">网络运营商</label>
        <select id="accFormService" class="input select">${SERVICE_LIST.map((v) => `<option value="${esc(v)}">${esc(v)}</option>`).join('')}</select></div>`;
    return await openModal({
      title: '添加账号', icon: 'account', html,
      buttons: [
        { label: '取消', cls: 'btn-ghost', value: false },
        {
          label: '保存账号', cls: 'btn-primary',
          onClick: async (root) => {
            const username = root.querySelector('#accFormUser').value.trim();
            const password = root.querySelector('#accFormPwd').value;
            const service = root.querySelector('#accFormService').value;
            if (!username) { toast('请输入学号或工号', 'warning'); return false; }
            if (!password) { toast('请输入密码', 'warning'); return false; }
            const res = await call('save_account', username, password, service);
            if (res && res.ok) {
              if (res.accounts) { S.savedAccounts = res.accounts; renderSavedAccounts(); }
              if (res.has_password !== undefined) S.hasPassword = !!res.has_password;
              toast(res.message || '账号已保存', 'success');
              return true;
            }
            toast((res && res.message) || '保存失败', 'error');
            return false;
          }
        }
      ],
      enterIndex: 1, cancelValue: false
    });
  }

  async function showSavedAccount() {
    const [info, list] = await Promise.all([call('get_saved_account', false), call('list_saved_accounts')]);
    if (!info) return;
    const accounts = (list && list.accounts) || info.accounts || [];
    S.savedAccounts = accounts; renderSavedAccounts();
    let html = '';
    if (info.username) {
      html += `<div class="kv-label">当前账号</div><div class="kv-value">${esc(info.username)}</div>` +
        `<div class="kv-label">网络运营商</div><div class="kv-value">${esc(info.service || '—')}</div>` +
        `<div class="kv-label">密码</div><div class="kv-value" id="savedPwdVal">${info.has_password ? '●●●●●●●●●●' : '未保存密码（仅保存了账号）'}</div>` +
        `<div class="kv-label">自动登录</div><div class="kv-value">${info.auto_login ? '已开启' : '未开启'}</div>`;
    } else {
      html += `<div style="padding:2px 0 2px;color:var(--muted)">当前未保存活动账号</div>`;
    }
    html += `<div class="acc-sep"><span>已保存的账号（${accounts.length}）</span><small>点击「使用」可切换并回到登录中心</small></div>`;
    if (!accounts.length) {
      html += `<div style="padding:4px 0 2px;color:var(--muted);line-height:1.7">暂无已保存账号。点击下方「添加账号」即可保存（无需连接校园网）；也可在登录中心勾选「记住密码」后登录。</div>`;
    } else {
      html += `<div class="acc-list">` + accounts.map((a) =>
        `<div class="acc-row"><div><div class="acc-name">${esc(a.username)}</div><div class="acc-sub">${esc(a.service || '校园网')} · ${a.has_password ? '密码已保存' : '未保存密码'}</div></div>` +
        `<div class="acc-actions"><button class="btn btn-outline btn-sm" data-acc-use="${esc(a.username)}">使用</button>` +
        `<button class="btn btn-soft-danger btn-sm" data-acc-del="${esc(a.username)}">删除</button></div></div>`).join('') + `</div>`;
    }
    html += `<div style="margin-top:12px;font-size:12px;color:var(--muted);line-height:1.6">所有账号密码都保存在本机，使用 Windows 系统加密（只有这台电脑上的当前用户能解密），不保存明文。</div>`;
    const buttons = [{ label: '添加账号', cls: 'btn-outline', value: 'add' }];
    if (info.username && info.has_password) {
      buttons.push({
        label: '显示当前密码', cls: 'btn-outline',
        onClick: async (root) => {
          const r = await call('get_saved_account', true);
          const el = root.querySelector('#savedPwdVal');
          if (el) el.textContent = (r && r.password) ? r.password : '（无法读取密码）';
          return false;
        }
      });
    }
    buttons.push({ label: '关闭', cls: 'btn-primary', value: true });
    const action = await openModal({
      title: '已保存的账号', icon: 'account', html, buttons, cancelValue: true,
      onOpen: (root) => {
        root.querySelectorAll('[data-acc-use]').forEach((b) => b.addEventListener('click', () => {
          const uname = b.getAttribute('data-acc-use');
          const acc = accounts.find((a) => a.username === uname);
          selectSavedAccount(uname);
          toast(`已选择 ${uname}（${(acc && acc.service) || '校园网'}）：流量用量将切换到该账号；密码留空即可直接登录`, 'info');
          const closeBtn = root.querySelector('.modal-foot .btn-primary');
          if (closeBtn) closeBtn.click();
          setPage('login');
        }));
        root.querySelectorAll('[data-acc-del]').forEach((b) => b.addEventListener('click', async () => {
          const uname = b.getAttribute('data-acc-del');
          const closeBtn = root.querySelector('.modal-foot .btn-primary');
          if (closeBtn) closeBtn.click();
          if (!(await confirmDialog('删除已保存账号', `确定要删除已保存的账号 ${uname} 吗？其密码也会从本机保存的账号密码中移除。`, '确认删除', true))) return;
          const res = await call('delete_saved_account', uname);
          if (res && res.ok) {
            S.savedAccounts = res.accounts || [];
            if (res.has_password !== undefined) S.hasPassword = !!res.has_password;
            if (res.config) S.cfg = Object.assign(S.cfg, res.config);
            renderSavedAccounts(); renderLoginHint();
            toast('已删除保存的账号', 'success');
          } else {
            toast((res && res.message) || '删除失败', 'error');
          }
          showSavedAccount();
        }));
      }
    });
    if (action === 'add' && await showAccountForm()) await showSavedAccount();
  }

  async function saveAccountQuick() {
    const username = $('loginUser').value.trim(), password = $('loginPwd').value;
    if (!username) { toast('请输入学号或工号', 'warning'); $('loginUser').focus(); return; }
    if (!password && !(S.savedAccounts || []).some((a) => a.username === username && a.has_password)) {
      toast('请输入密码', 'warning'); $('loginPwd').focus(); return;
    }
    const res = await call('save_account', username, password, S.loginService || '校园网');
    if (res && res.ok) {
      if (res.accounts) { S.savedAccounts = res.accounts; renderSavedAccounts(); }
      if (res.has_password !== undefined) S.hasPassword = !!res.has_password;
      $('loginPwd').value = '';
      renderLoginHint();
      toast(res.message || '账号已保存', 'success');
    } else {
      toast((res && res.message) || '保存失败', 'error');
    }
  }

  async function clearSaved() {
    if (!(await confirmDialog('清除已保存的密码', '将清除当前记住的密码以及所有已保存账号的密码，确定继续吗？', '确认清除', true))) return;
    const res = await call('clear_saved');
    if (res && res.config) S.cfg = Object.assign(S.cfg, res.config);
    S.hasPassword = false;
    S.savedAccounts = [];
    $('loginUser').value = ''; $('loginPwd').value = '';
    $('savePwd').checked = false; $('autoLogin').checked = false;
    renderSavedAccounts();
    toast('已清除保存的账号和密码', 'success');
    renderShell(); renderLoginHint();
  }

  async function openUrl(url) { if (url) await call('open_path', 'url', url); }

  // ------------------------------------------------------------------ 页面切换
  function setPage(key) {
    if (!document.getElementById('page-' + key)) key = 'login';
    S.page = key;
    document.querySelectorAll('.nav-item').forEach((b) => b.classList.toggle('active', b.dataset.page === key));
    document.querySelectorAll('.page').forEach((p) => p.classList.toggle('active', p.id === 'page-' + key));
    if (key === 'status') refreshStatus(true);
    else if (key === 'device') loadDevice();
    else if (key === 'account') loadAccount();
    else if (key === 'traffic') loadTraffic();
    else if (key === 'settings') { fillSettings(); loadDaemon(); loadWifi(); }
  }

  // ------------------------------------------------------------------ 事件绑定
  function bindStatic() {
    hydrateIcons();
    document.querySelectorAll('.nav-item').forEach((b) => b.addEventListener('click', () => setPage(b.dataset.page)));
    document.querySelectorAll('[data-goto]').forEach((b) => b.addEventListener('click', () => setPage(b.dataset.goto)));
    document.querySelectorAll('[data-url]').forEach((b) => b.addEventListener('click', () => openUrl(b.dataset.url)));

    $('heroRefresh').addEventListener('click', () => refreshStatus(false));
    $('quickRefresh').addEventListener('click', () => refreshStatus(false));
    $('statusRefresh').addEventListener('click', () => refreshStatus(false));
    $('quickWifi').addEventListener('click', () => connectWifi(''));
    $('wifiConnectBtn').addEventListener('click', () => connectWifi(($('wifiSelect') && $('wifiSelect').value) || ''));
    $('wifiRefreshBtn').addEventListener('click', loadWifi);
    $('wifiPreferred').addEventListener('change', async (e) => {
      const res = await call('set_wifi_preferred', e.target.value);
      if (res && res.ok) { S.cfg.wifi_preferred_ssid = res.preferred || ''; toast(res.preferred ? ('首选 WiFi 已设为 ' + res.preferred) : '已设为自动选择 WiFi', 'success'); }
      else { toast((res && res.message) || '保存失败', 'error'); }
      loadWifi();
    });
    $('internetBtn').addEventListener('click', checkInternet);
    $('loginBtn').addEventListener('click', () => doLogin(null));
    $('logoutBtn').addEventListener('click', doLogout);
    $('deviceLogout').addEventListener('click', doLogout);
    $('deviceRefresh').addEventListener('click', loadDevice);
    $('otherDevicesRefresh').addEventListener('click', () => loadOtherDevices(true));
    $('kickOthersBtn').addEventListener('click', kickOthers);
    $('daemonInstallBtn').addEventListener('click', installDaemon);
    $('daemonUninstallBtn').addEventListener('click', uninstallDaemon);
    $('daemonRefreshBtn').addEventListener('click', loadDaemon);
    // 流量用量
    document.querySelectorAll('#usageTabs .seg-btn').forEach((b) => b.addEventListener('click', () => {
      usageTab = b.dataset.usage || 'today';
      renderUsageChart();
    }));
    $('trafficRefreshBtn').addEventListener('click', refreshTraffic);
    $('trafficSaveBtn').addEventListener('click', saveTrafficSettings);
    $('trafficPackages').addEventListener('click', (e) => {
      const btn = e.target.closest('.pkg-use');
      if (!btn || btn.disabled) return;
      useTrafficPackage(btn.getAttribute('data-pkg') || '');
    });
    $('accountRefresh').addEventListener('click', loadAccount);
    $('clearLogs').addEventListener('click', async () => { await call('clear_logs'); S.logs = []; renderLogs(); });

    $('togglePwd').addEventListener('click', () => {
      const inp = $('loginPwd'), btn = $('togglePwd');
      const show = inp.type === 'password';
      inp.type = show ? 'text' : 'password';
      btn.title = show ? '隐藏密码' : '显示密码';
      btn.setAttribute('aria-label', btn.title);
      btn.setAttribute('aria-pressed', show ? 'true' : 'false');
      const ic = btn.querySelector('[data-icon]');
      if (ic) ic.innerHTML = icon(show ? 'eyeoff' : 'eye');
      inp.focus();
    });
    ['loginUser', 'loginPwd'].forEach((id) => $(id).addEventListener('input', renderLoginHint));
    $('loginPwd').addEventListener('keydown', (e) => { if (e.key === 'Enter') doLogin(null); });
    $('loginUser').addEventListener('keydown', (e) => { if (e.key === 'Enter') $('loginPwd').focus(); });

    // 外观
    document.querySelectorAll('#appearanceSeg .seg-btn').forEach((b) => b.addEventListener('click', async () => {
      const val = b.dataset.value;
      if (S.cfg.appearance === val) return;
      S.cfg.appearance = val;
      document.querySelectorAll('#appearanceSeg .seg-btn').forEach((x) => x.classList.toggle('active', x === b));
      applyTheme(); renderAccents();
      await call('set_appearance', val);
    }));
    // 网络
    $('autoWifi').addEventListener('change', async (e) => {
      const res = await call('set_auto_wifi', e.target.checked);
      if (res && res.ok) { S.cfg.auto_wifi = !!res.auto_wifi; toast('掉线自动恢复 WiFi 已' + (res.auto_wifi ? '启用' : '关闭'), 'success'); }
      else { e.target.checked = !e.target.checked; toast('设置保存失败', 'error'); }
    });
    // 自动重连
    $('reconnectEnabled').addEventListener('change', async () => { await saveReconnect(true); });
    document.querySelectorAll('input[name="rcMode"]').forEach((r) => r.addEventListener('change', () => {
      $('rcCustomBox').classList.toggle('show', $('rcCustom').checked);
    }));
    $('reconnectSave').addEventListener('click', async () => { await saveReconnect(false); });
    $('reconnectRunNow').addEventListener('click', runMonitorNow);
    // 系统
    $('startupSwitch').addEventListener('change', async (e) => {
      const res = await call('set_startup', e.target.checked);
      if (res && res.ok) { S.startupEnabled = !!res.enabled; S.cfg.startup_enabled = S.startupEnabled; toast(res.message || '设置已保存', 'success'); }
      else { e.target.checked = res && res.enabled !== undefined ? !!res.enabled : !e.target.checked; toast((res && res.message) || '设置失败', 'error'); }
    });
    $('minimizeTraySwitch').addEventListener('change', async (e) => {
      const res = await call('set_minimize_to_tray', e.target.checked);
      if (res && res.ok) {
        S.cfg = Object.assign(S.cfg, res.config || {});
        S.cfg.minimize_to_tray = !!res.enabled;
        e.target.checked = !!res.enabled;
        toast(res.message || '设置已保存', 'success');
      } else {
        e.target.checked = !!(res && res.enabled);
        toast((res && res.message) || '设置失败', 'error');
      }
    });
    // 掉线时间点高频检测
    ['dropPoints', 'dropWindow', 'dropFast'].forEach((id) => {
      const el = $(id); if (!el) return;
      el.addEventListener('input', updateDropHint);
      el.addEventListener('change', updateDropHint);
    });
    // 已保存账号自定义下拉（替代原生 select，避免 WebView2 原生弹层出现白条/透明遮罩）
    $('savedAccountBtn').addEventListener('click', (e) => { e.stopPropagation(); toggleSavedAccountsMenu(); });
    $('savedAccountBtn').addEventListener('keydown', (e) => {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault(); e.stopPropagation(); toggleSavedAccountsMenu(true);
      }
    });
    $('savedAccountMenu').addEventListener('click', (e) => {
      const opt = e.target.closest('.select-option');
      if (!opt) return;
      const username = opt.dataset.username || '';
      if (username) {
        S.manualLogin = false;
        selectSavedAccount(username);
        toast(`已选择 ${username}：流量用量将切换到该账号，密码留空即可直接登录`, 'info');
        closeSavedAccountsMenu();
        const btn = $('savedAccountBtn'); if (btn) btn.focus();
      } else {
        // 手动输入 / 新账号：清空已带入的学号与密码，避免又被匹配回原账号导致“点了没反应”
        S.manualLogin = true;
        $('loginUser').value = '';
        $('loginPwd').value = '';
        renderSavedAccounts();
        renderLoginHint();
        closeSavedAccountsMenu();
        const user = $('loginUser'); if (user) user.focus();
        toast('已切换为手动输入，请输入学号 / 工号与密码', 'info');
      }
    });
    document.addEventListener('click', (e) => {
      const wrap = $('savedAccountWrap');
      if (wrap && wrap.classList.contains('open') && !wrap.contains(e.target)) closeSavedAccountsMenu();
    });
    // 焦点在任意选项上按 Esc 也能关闭并回到触发按钮；Tab 移出下拉区域自动关闭
    document.addEventListener('keydown', (e) => {
      const wrap = $('savedAccountWrap');
      if (e.key === 'Escape' && wrap && wrap.classList.contains('open')) {
        e.preventDefault();
        closeSavedAccountsMenu();
        const btn = $('savedAccountBtn'); if (btn) btn.focus();
      }
    });
    document.addEventListener('focusin', (e) => {
      const wrap = $('savedAccountWrap');
      if (wrap && wrap.classList.contains('open') && !wrap.contains(e.target)) closeSavedAccountsMenu();
    });
    $('savedAccountWrap').addEventListener('keydown', (e) => {
      if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
      const opts = Array.from($('savedAccountMenu').querySelectorAll('.select-option'));
      if (!opts.length || !$('savedAccountWrap').classList.contains('open')) return;
      const i = opts.indexOf(document.activeElement);
      e.preventDefault();
      const next = e.key === 'ArrowDown' ? Math.min(opts.length - 1, i + 1) : Math.max(0, i < 0 ? 0 : i - 1);
      if (opts[next]) opts[next].focus();
    });
    $('loginUser').addEventListener('input', () => { S.manualLogin = true; renderSavedAccounts(); renderLoginHint(); });
    $('saveAccountBtn').addEventListener('click', saveAccountQuick);
    // 数据
    $('btnSaved').addEventListener('click', showSavedAccount);
    $('btnOpenDir').addEventListener('click', () => call('open_path', 'config'));
    $('btnClearSaved').addEventListener('click', clearSaved);
    // 窗口隐藏/最小化时暂停 CSS 动画；恢复时立即刷新倒计时与守护状态
    document.addEventListener('visibilitychange', () => {
      const hidden = document.hidden;
      document.body.classList.toggle('anim-paused', hidden);
      if (!hidden) { tick(); if (booted) loadDaemon(); }
    });
    document.body.classList.toggle('anim-paused', document.hidden);
    // 标题栏外点击关闭 toast 不需要处理
  }

  // ------------------------------------------------------------------ 事件桥
  window.APP = {
    go(page) { setPage(page); },
    onEvent(ev) {
      if (!ev || !ev.type) return;
      if (ev.type === 'state') {
        applyState(ev.data);
        const wasOnline = S.online;
        renderShell(); renderStatus(); ensureStatusInfo();
        if (wasOnline !== true && S.online === false && S.page !== 'login') { /* state updated */ }
        if (S.online === false && S.device && S.device['提示']) { /* keep */ }
      } else if (ev.type === 'monitor') {
        S.monitor = ev.data || S.monitor;
        renderMonitor();
      } else if (ev.type === 'traffic') {
        S.traffic = Object.assign({}, S.traffic, ev.data || {});
        if (S.page === 'traffic') renderTraffic();
      } else if (ev.type === 'log') {
        pushLog(ev.data);
      } else if (ev.type === 'toast') {
        toast(ev.data && ev.data.message, ev.data && ev.data.kind);
      }
    }
  };

  // ------------------------------------------------------------------ 启动
  let binding = false, initRunning = false, lastError = '';

  async function init() {
    if (booted || initRunning) return;
    initRunning = true;
    try {
      if (!binding) { binding = true; bindStatic(); }
      let boot = null;
      for (let i = 0; i < 50; i++) {
        const ready = window.pywebview && window.pywebview.api && typeof window.pywebview.api.bootstrap === 'function';
        if (ready) {
          try {
            const r = await window.pywebview.api.bootstrap();
            if (r && r.version && r.config) { boot = r; break; }
            lastError = '启动数据异常：' + JSON.stringify(r);
          } catch (e) { lastError = String((e && e.message) || e); }
        } else { lastError = '后台服务尚未就绪，请稍候…'; }
        await sleep(200);
      }
      if (!boot) {
        initRunning = false;
        const m = $('bootMask');
        if (m) m.innerHTML = `<div style="font-size:15px;font-weight:700;color:#EAF2FC">无法连接到后台服务</div><div style="color:#93A4C4;max-width:560px;text-align:center;line-height:1.7">${esc(lastError || '未知错误')}<br>请重新启动 YSUNetLogin；若反复出现请检查是否被杀毒软件拦截。</div>`;
        return;
      }
      S.version = boot.version;
      S.cfg = boot.config || {};
      S.accents = boot.accents || [];
      S.hasPassword = !!boot.has_password;
      S.hasReconnectPassword = !!boot.has_reconnect_password;
      S.savedAccounts = boot.saved_accounts || [];
      S.monitor = boot.monitor || S.monitor;
      S.daemon = boot.daemon || null;
      S.traffic = boot.traffic || S.traffic;
      S.logs = boot.logs || [];
      S.startupEnabled = !!boot.startup_enabled;
      S.configDir = boot.config_dir || '';
      applyState(boot.state || {});
      applyTheme();
      fillSettings();
      renderSavedAccounts();
      renderShell(); renderStatus(); renderDevice(); renderAccount(); renderLogs(); renderMonitor(); renderDaemon();
      renderTraffic();
      hydrateIcons();
      ensureStatusInfo();
      setInterval(tick, 500);
      await sleep(180);
      $('bootMask').classList.add('hide');
      setTimeout(() => { const m = $('bootMask'); if (m && m.parentNode) m.parentNode.removeChild(m); }, 500);
      // 首次进入后刷新一次状态与 WiFi（后台线程已做，这里保证 UI 尽快有数据）
      refreshStatus(true);
      loadWifi();
      setTimeout(loadDaemon, 800);
      setInterval(() => { if (!document.hidden) loadDaemon(); }, 30000);
      setInterval(() => { if (!document.hidden && S.page === 'traffic') loadTraffic(); }, 30000);
      booted = true;
    } catch (err) {
      console.error('init failed', err);
      initRunning = false;
      const m = $('bootMask');
      if (m) m.innerHTML = `<div style="font-size:15px;font-weight:700;color:#EAF2FC">界面初始化失败</div><div style="color:#93A4C4;max-width:560px;text-align:center">${esc(String(err))}</div>`;
    } finally {
      initRunning = false;
    }
  }

  window.addEventListener('pywebviewready', init);
  window.addEventListener('DOMContentLoaded', () => { hydrateIcons(); });
  window.addEventListener('load', () => { setTimeout(init, 250); });
})();

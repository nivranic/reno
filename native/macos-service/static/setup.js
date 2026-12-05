(function () {
  'use strict';

  var code = (location.pathname.split('/').filter(Boolean).pop() || '').toUpperCase();
  var qrEl = document.getElementById('qr');
  var statusEl = document.getElementById('status');
  var codeEl = document.getElementById('code');
  var activateEl = document.getElementById('activate');
  var passkeyEl = document.getElementById('register-passkey');
  var copyEl = document.getElementById('copy-secret');
  var paired = false;

  function setStatus(text, kind) {
    statusEl.textContent = text;
    statusEl.className = 'status' + (kind ? ' ' + kind : '');
  }

  function fail(error) {
    setStatus(error && error.message ? error.message : String(error), 'error');
  }

  function api(path, options) {
    var opts = options || {};
    return fetch(path, {
      method: opts.method || 'GET',
      headers: opts.body ? { 'Content-Type': 'application/json' } : {},
      body: opts.body ? JSON.stringify(opts.body) : undefined,
      credentials: 'same-origin',
      cache: 'no-store'
    }).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (body) {
        if (!res.ok) throw new Error(body.error || ('HTTP ' + res.status));
        return body;
      });
    });
  }

  function renderQr(otpauth) {
    if (typeof qrcode !== 'function') throw new Error('二维码库未加载');
    var qr = qrcode(0, 'M');
    qr.addData(otpauth);
    qr.make();
    var count = qr.getModuleCount();
    var quiet = 4;
    var size = count + quiet * 2;
    var ns = 'http://www.w3.org/2000/svg';
    var svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('viewBox', '0 0 ' + size + ' ' + size);
    svg.setAttribute('role', 'img');
    svg.setAttribute('aria-label', 'Google Authenticator 绑定二维码');
    var bg = document.createElementNS(ns, 'rect');
    bg.setAttribute('width', String(size));
    bg.setAttribute('height', String(size));
    bg.setAttribute('fill', '#ffffff');
    svg.appendChild(bg);
    var path = document.createElementNS(ns, 'path');
    var d = '';
    for (var row = 0; row < count; row++) {
      for (var col = 0; col < count; col++) {
        if (qr.isDark(row, col)) {
          d += 'M' + (col + quiet) + ' ' + (row + quiet) + 'h1v1h-1z';
        }
      }
    }
    path.setAttribute('d', d);
    path.setAttribute('fill', '#000000');
    svg.appendChild(path);
    qrEl.replaceChildren(svg);
  }

  function loadInfo() {
    return api('/api/pair/' + encodeURIComponent(code) + '/info', { method: 'POST', body: {} }).then(function (info) {
      paired = !!info.paired;
      renderQr(info.otpauth);
      var secret = '';
      try {
        secret = new URL(info.otpauth).searchParams.get('secret') || '';
      } catch (_) {}
      var secretEl = document.getElementById('manual-secret');
      if (secretEl) secretEl.textContent = secret;
      if (paired) {
        setStatus('已经完成绑定，可以回到 DSH 页面刷新。', 'ok');
        activateEl.disabled = true;
        passkeyEl.disabled = true;
      } else {
        setStatus('二维码已生成，请扫码后输入验证码。', 'ok');
      }
    }).catch(fail);
  }

  function registerPasskey() {
    if (!window.RemoteMacWebAuthn || !RemoteMacWebAuthn.available()) {
      setStatus('这个浏览器不支持 Passkey，继续用验证码完成绑定即可。', 'warn');
      return;
    }
    passkeyEl.disabled = true;
    setStatus('正在调起系统 Passkey 验证器…', '');
    api('/api/pair/' + encodeURIComponent(code) + '/webauthn/options', { method: 'POST', body: {} })
      .then(function (options) {
        return RemoteMacWebAuthn.create(options);
      })
      .then(function (credential) {
        return api('/api/pair/' + encodeURIComponent(code) + '/webauthn/verify', {
          method: 'POST',
          body: { credential: RemoteMacWebAuthn.serializeRegistration(credential) }
        });
      })
      .then(function () {
        setStatus('Passkey 已注册。再用 Authenticator 的 6 位验证码完成绑定。', 'ok');
      })
      .catch(function (error) {
        setStatus('Passkey 注册失败：' + (error && error.message ? error.message : error), 'error');
      })
      .finally(function () {
        if (!paired) passkeyEl.disabled = false;
      });
  }

  function activate() {
    var value = (codeEl.value || '').replace(/\D/g, '').slice(0, 6);
    codeEl.value = value;
    if (value.length !== 6) {
      setStatus('请输入 6 位验证码', 'error');
      codeEl.focus();
      return;
    }
    activateEl.disabled = true;
    setStatus('正在校验…', '');
    api('/api/pair/' + encodeURIComponent(code) + '/activate', {
      method: 'POST',
      body: { code: value }
    }).then(function () {
      paired = true;
      setStatus('绑定完成。回到 DSH 页面刷新，即可用验证码或 Passkey 解锁。', 'ok');
      passkeyEl.disabled = true;
      activateEl.disabled = true;
    }).catch(function (error) {
      activateEl.disabled = false;
      setStatus(error && error.message ? error.message : String(error), 'error');
    });
  }

  if (copyEl) {
    copyEl.addEventListener('click', function () {
      var secret = document.getElementById('manual-secret').textContent || '';
      if (!secret) return;
      var done = function () { setStatus('密钥已复制。', 'ok'); };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(secret).then(done).catch(function () {
          setStatus('复制失败，请手动选择密钥。', 'error');
        });
      } else {
        setStatus('当前浏览器不允许自动复制，请手动选择密钥。', 'warn');
      }
    });
  }

  codeEl.addEventListener('input', function () {
    var value = codeEl.value.replace(/\D/g, '').slice(0, 6);
    if (codeEl.value !== value) codeEl.value = value;
  });
  codeEl.addEventListener('keydown', function (event) {
    if (event.key === 'Enter') activate();
  });
  activateEl.addEventListener('click', activate);
  passkeyEl.addEventListener('click', registerPasskey);

  loadInfo();
})();

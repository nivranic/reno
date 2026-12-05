(function () {
  'use strict';

  var flowId = new URL(location.href).searchParams.get('flow') || '';
  var button = document.getElementById('go');
  var statusEl = document.getElementById('status');

  function setStatus(text, kind) {
    statusEl.textContent = text;
    statusEl.className = 'status' + (kind ? ' ' + kind : '');
  }

  function post(path, body) {
    return fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {}),
      credentials: 'same-origin',
      cache: 'no-store'
    }).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (data) {
        if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
        return data;
      });
    });
  }

  function run() {
    if (!flowId) {
      setStatus('缺少验证流程参数，请在 DSH 里重新发起。', 'error');
      return;
    }
    if (!window.RemoteMacWebAuthn || !RemoteMacWebAuthn.available()) {
      setStatus('这个浏览器不支持 Passkey，请回到 DSH 用验证码。', 'error');
      return;
    }
    button.disabled = true;
    setStatus('正在调起系统 Passkey 验证器…', '');
    post('/api/passkey/options', { flowId: flowId })
      .then(function (options) {
        return RemoteMacWebAuthn.get(options);
      })
      .then(function (credential) {
        return post('/api/passkey/verify', {
          flowId: flowId,
          credential: RemoteMacWebAuthn.serializeAssertion(credential)
        });
      })
      .then(function () {
        setStatus('验证完成，可以关闭此页回到 DSH。', 'ok');
      })
      .catch(function (error) {
        button.disabled = false;
        setStatus(error && error.message ? error.message : String(error), 'error');
      });
  }

  button.addEventListener('click', run);
})();

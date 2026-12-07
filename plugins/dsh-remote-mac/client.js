window.__ModuleLoader__.load({
  id: '@local/dsh-remote-mac',
  factory(require) {
    'use strict';

    const React = require('react');
    const h = React.createElement;

    const PANEL_ID = 'remote-mac';
    const CONFIG_KEY = 'remote-mac:service-config:v1';
    const DB_NAME = 'remote-mac-service-client';
    const DB_STORE = 'kv';
    const SESSION_ID = 'session';
    const DEFAULT_SERVICE = 'http://localhost:8766';
    const BRIDGE_BASE = 'http://127.0.0.1:8767';
    const BRIDGE_TIMEOUT_MS = 50000;
    const BRIDGE_STATUS_TIMEOUT_MS = 1500;
    const BRIDGE_RETRY_MS = 10000;
    const HEALTH_POLL_MS = 2000;
    const HEALTH_TIMEOUT_MS = 2500;
    const METRICS_POLL_MS = 2500;
    const METRICS_TIMEOUT_MS = 4000;
    const FEATURE_DEVICE = 'device-unlock';
const FEATURE_RESTART_ZCODE = 'restart-zcode';
    const AUTO_UNLOCK_TIMEOUT_MS = 12000;
    const QUIET_REASONS = new Set([
      'not_home',
      'no_baseline',
      'not_enrolled',
      'transport_unknown',
      'not_wifi',
      'collect_failed',
      'collector_unavailable',
      'target_unresolved',
      'service_unsupported',
    ]);
    const EVAL_REASON_TEXT = {
      ssid_unavailable: '读不到 Wi-Fi 名称',
      gateway_mac_unavailable: '读不到网关 MAC',
      baseline_invalid: '家庭网络基线无效',
      ssid_changed: 'Wi-Fi 名称已变',
      gateway_mac_changed: '路由器已变',
      subnet_changed: '网段已变',
    };

    // ---------------------------------------------------------------------
    // Small state store shared by the page and the always-visible sidebar dot
    // ---------------------------------------------------------------------

    const connection = {
      value: { tone: 'grey', label: '未连接', paired: false },
      listeners: new Set(),
      set(next) {
        const value = {
          tone: next.tone || 'grey',
          label: next.label || '未连接',
          paired: !!next.paired,
        };
        if (
          value.tone === connection.value.tone &&
          value.label === connection.value.label &&
          value.paired === connection.value.paired
        ) return;
        connection.value = value;
        connection.listeners.forEach((listener) => listener());
      },
    };

    function useConnection() {
      const [value, setValue] = React.useState(connection.value);
      React.useEffect(() => {
        const listener = () => setValue(connection.value);
        connection.listeners.add(listener);
        listener();
        return () => connection.listeners.delete(listener);
      }, []);
      return value;
    }

    // ---------------------------------------------------------------------
    // Config and service client
    // ---------------------------------------------------------------------

    function normalizeServiceBase(raw) {
      const text = String(raw || '').trim() || DEFAULT_SERVICE;
      let url;
      try {
        url = new URL(text);
      } catch {
        throw new Error('服务地址不是有效 URL');
      }
      if (url.protocol !== 'http:' && url.protocol !== 'https:') {
        throw new Error('服务地址必须是 http:// 或 https://');
      }
      if (!['localhost', '127.0.0.1', '[::1]', '::1'].includes(url.hostname)) {
        throw new Error('服务只应监听本机，地址请使用 localhost 或 127.0.0.1');
      }
      if (url.username || url.password) throw new Error('服务地址不能带用户名或密码');
      if (url.pathname !== '/' || url.search || url.hash) throw new Error('服务地址不要带路径、查询或片段');
      return url.origin;
    }

    function readStoredBase() {
      try {
        const raw = localStorage.getItem(CONFIG_KEY);
        if (!raw) return DEFAULT_SERVICE;
        const parsed = JSON.parse(raw);
        return normalizeServiceBase(parsed && parsed.serviceBase);
      } catch {
        return DEFAULT_SERVICE;
      }
    }

    let serviceBase = readStoredBase();
    let activeSession = null;

    function hasActiveSession() {
      return !!(activeSession && Number(activeSession.expiresAt) * 1000 > Date.now());
    }

    const remoteMetricsStore = {
      value: null,
      listeners: new Set(),
      publish(next) {
        if (remoteMetricsStore.value === next) return;
        remoteMetricsStore.value = next;
        remoteMetricsStore.listeners.forEach((listener) => listener());
      },
    };

    function useRemoteMetrics() {
      const [value, setValue] = React.useState(remoteMetricsStore.value);
      React.useEffect(() => {
        const listener = () => setValue(remoteMetricsStore.value);
        remoteMetricsStore.listeners.add(listener);
        listener();
        return () => remoteMetricsStore.listeners.delete(listener);
      }, []);
      return value;
    }

    function saveServiceBase(raw) {
      const next = normalizeServiceBase(raw);
      serviceBase = next;
      try {
        localStorage.setItem(CONFIG_KEY, JSON.stringify({ serviceBase: next }));
      } catch {
        // A missing preference only means the default comes back on reload.
      }
      return next;
    }

    class ServiceError extends Error {
      constructor(status, message, code) {
        super(message);
        this.name = 'ServiceError';
        this.status = status;
        this.code = code || '';
      }
    }

    async function apiRequest(base, path, options = {}) {
      const headers = {};
      if (options.body !== undefined) headers['Content-Type'] = 'application/json';
      if (options.token) headers.Authorization = 'Bearer ' + options.token;
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), options.timeoutMs || 8000);
      let response;
      try {
        response = await fetch(base + path, {
          method: options.method || 'GET',
          headers,
          body: options.body === undefined ? undefined : JSON.stringify(options.body),
          cache: 'no-store',
          credentials: 'omit',
          signal: options.signal || controller.signal,
        });
      } catch (fetchError) {
        if (fetchError && fetchError.name === 'AbortError') {
          throw new ServiceError(0, '连接 Mac 服务超时；检查 SSH 隧道是否在运行');
        }
        throw new ServiceError(0, '无法连接 Mac 服务；检查 SSH 隧道是否在运行');
      } finally {
        clearTimeout(timer);
      }
      let data = {};
      try {
        data = await response.json();
      } catch {
        data = {};
      }
      if (!response.ok) {
        const message = data && data.error ? String(data.error) : `服务返回 HTTP ${response.status}`;
        throw new ServiceError(response.status, message, data && data.code);
      }
      return data;
    }

    async function bridgeRequest(path, options = {}) {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), options.timeoutMs || BRIDGE_TIMEOUT_MS);
      const headers = { 'X-Remote-Mac-Bridge': '1' };
      if (options.body !== undefined) headers['Content-Type'] = 'application/json';
      let response;
      try {
        response = await fetch(BRIDGE_BASE + path, {
          method: options.method || 'GET',
          headers,
          body: options.body === undefined ? undefined : JSON.stringify(options.body),
          cache: 'no-store',
          credentials: 'omit',
          signal: controller.signal,
        });
      } catch (fetchError) {
        if (fetchError && fetchError.name === 'AbortError') {
          throw new ServiceError(0, '本地连接桥响应超时；查看 bridge.log');
        }
        throw new ServiceError(0, '本地连接桥未运行；请确认已安装开机任务（native/windows-bridge/install.ps1）');
      } finally {
        clearTimeout(timer);
      }
      let data = {};
      try {
        data = await response.json();
      } catch {
        data = {};
      }
      if (!response.ok) {
        throw new ServiceError(
          response.status,
          data.message || data.error || `本地连接桥返回 HTTP ${response.status}`,
          data.reason || data.code
        );
      }
      return data;
    }

    function fetchHealth(base, timeoutMs) {
      return apiRequest(base, '/health', { timeoutMs });
    }

    function messageOf(error) {
      if (error instanceof ServiceError) return error.message;
      if (error && error.message) return String(error.message);
      return String(error);
    }

    function evaluationText(reasons) {
      const list = Array.isArray(reasons) ? reasons : [];
      if (!list.length) return '网络不匹配';
      return list.map((item) => EVAL_REASON_TEXT[item] || item).join('、');
    }

    function reasonText(reason, reasons) {
      switch (reason) {
        case 'not_home':
          return '当前网络不是已标记的家庭网络' +
            (Array.isArray(reasons) && reasons.length ? '（' + evaluationText(reasons) + '）' : '');
        case 'no_baseline':
          return '还没有标记家庭网络；解锁后点“标记当前网络”';
        case 'not_enrolled':
          return '本机尚未启用家庭局域网免密；解锁后可启用';
        case 'transport_unknown':
          return '当前 SSH 隧道不是连接桥启动的，无法确认直连；请用“一键连接”重建';
        case 'not_wifi':
          return '当前出口不是 Wi-Fi；家庭局域网免密只支持无线家庭网络';
        case 'collect_failed':
          return '无法读取当前网络；请确认已连接 Wi-Fi';
        case 'collector_unavailable':
          return '连接桥缺少网络采集模块；请重新运行安装脚本';
        case 'target_unresolved':
          return '无法把 Mac 地址解析为局域网 IPv4；免密只支持 IPv4';
        case 'service_unsupported':
          return 'Mac 服务版本较旧；更新服务后可用';
        case 'bridge_unsupported':
        case 'bridge_unavailable':
          return '本机连接桥版本较旧或未运行；请更新/启动连接桥';
        case 'human_auth_required':
          return '请先用验证码或 Passkey 解锁后再修改';
        case 'session_invalid':
          return 'Mac 会话已失效；请重新验证';
        case 'device_rejected':
          return '本机设备密钥已失效；请先用验证码解锁后重新启用';
        case 'device_revoked':
        case 'device_limit':
          return reason === 'device_limit'
            ? '设备数量已达上限，请先撤销不需要的设备'
            : '设备已撤销；请先解锁后重新启用';
        case 'rate_limited':
          return '尝试次数过多；请稍后再试，或改用验证码/Passkey';
        case 'storage_failed':
          return '本机设备密钥保存或读取失败；检查 %LOCALAPPDATA%\\RemoteMac';
        case 'invalid_baseline':
          return '家庭网络信息无效；请重新标记';
        case 'missing_field':
          return '请求参数不完整';
        case 'bad_response':
          return 'Mac 服务或连接桥返回了无效结果';
        case 'service_unreachable':
          return 'Mac 服务不可达；检查 SSH 隧道是否在运行';
        default:
          return reason ? '家庭局域网免密未生效：' + reason : '家庭局域网免密未生效';
      }
    }

    function authMethodLabel(method) {
      if (method === 'device') return '家庭局域网免密';
      if (method === 'passkey') return 'Passkey';
      if (method === 'totp') return 'Google Authenticator';
      return '未知';
    }

    function formatDeviceTime(seconds) {
      if (!seconds) return '—';
      return new Date(seconds * 1000).toLocaleString('zh-CN');
    }

    function bridgeErrorText(error) {
      if (error instanceof ServiceError) {
        if (error.status === 404) return '服务或连接桥版本较旧；请更新后重试';
        if (error.code === 'human_auth_required') return '请先用验证码或 Passkey 解锁后再修改';
        return error.message;
      }
      return messageOf(error);
    }

    function setConnectionFromHealth(health) {
      const paired = !!(health && health.paired);
      const unlocked = paired && hasActiveSession();
      connection.set({
        tone: paired ? (unlocked ? 'green' : 'amber') : 'grey',
        label: paired
          ? (unlocked ? 'Mac 已连接并解锁' : 'Mac 服务已连接，待验证')
          : 'Mac 服务未绑定',
        paired,
      });
    }

    let healthInFlight = false;
    let bridgeDownUntil = 0;
    let directProbeAfter = 0;

    /**
     * Decide whether the Mac service is worth querying. The local bridge knows
     * whether anything listens on the tunnel port, so asking it first keeps an
     * offline Mac from producing a refused-connection entry on every poll.
     */
    /**
     * The bridge only reports the tunnel it owns (localhost:8766); a customized
     * service base keeps the previous direct probing.
     */
    function bridgeCoversService() {
      try {
        const url = new URL(serviceBase);
        return (url.hostname === 'localhost' || url.hostname === '127.0.0.1') && url.port === '8766';
      } catch {
        return false;
      }
    }

    async function serviceReachable() {
      if (!bridgeCoversService()) return true;
      const now = Date.now();
      if (now >= bridgeDownUntil) {
        try {
          const status = await bridgeRequest('/status', { timeoutMs: BRIDGE_STATUS_TIMEOUT_MS });
          bridgeDownUntil = 0;
          return status.tunnel !== false;
        } catch (error) {
          // A bridge too old to serve /status keeps the previous direct probing.
          if (error instanceof ServiceError && error.status === 404) return true;
          bridgeDownUntil = now + BRIDGE_RETRY_MS;
        }
      }
      // Bridge unavailable: fall back to direct probes, but not on every tick.
      if (Date.now() < directProbeAfter) return false;
      directProbeAfter = Date.now() + BRIDGE_RETRY_MS;
      return true;
    }

    async function refreshConnection() {
      if (healthInFlight) return null;
      healthInFlight = true;
      try {
        if (!(await serviceReachable())) {
          connection.set({ tone: 'grey', label: 'Mac 服务未连接', paired: false });
          return null;
        }
        const health = await fetchHealth(serviceBase, HEALTH_TIMEOUT_MS);
        setConnectionFromHealth(health);
        return health;
      } catch {
        connection.set({ tone: 'grey', label: 'Mac 服务未连接', paired: false });
        return null;
      } finally {
        healthInFlight = false;
      }
    }

    // ---------------------------------------------------------------------
    // IndexedDB: only the short-lived session token is stored here
    // ---------------------------------------------------------------------

    function openDb() {
      return new Promise((resolve, reject) => {
        const request = indexedDB.open(DB_NAME, 1);
        request.onupgradeneeded = () => {
          if (!request.result.objectStoreNames.contains(DB_STORE)) {
            request.result.createObjectStore(DB_STORE);
          }
        };
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(request.error || new Error('IndexedDB 打开失败'));
      });
    }

    async function idbGet(key) {
      const db = await openDb();
      try {
        return await new Promise((resolve, reject) => {
          const tx = db.transaction(DB_STORE, 'readonly');
          const request = tx.objectStore(DB_STORE).get(key);
          request.onsuccess = () => resolve(request.result || null);
          request.onerror = () => reject(request.error || new Error('读取会话失败'));
        });
      } finally {
        db.close();
      }
    }

    async function idbSet(key, value) {
      const db = await openDb();
      try {
        await new Promise((resolve, reject) => {
          const tx = db.transaction(DB_STORE, 'readwrite');
          tx.objectStore(DB_STORE).put(value, key);
          tx.oncomplete = () => resolve();
          tx.onerror = () => reject(tx.error || new Error('保存会话失败'));
          tx.onabort = () => reject(tx.error || new Error('保存会话被中止'));
        });
      } finally {
        db.close();
      }
    }

    async function idbDelete(key) {
      const db = await openDb();
      try {
        await new Promise((resolve, reject) => {
          const tx = db.transaction(DB_STORE, 'readwrite');
          tx.objectStore(DB_STORE).delete(key);
          tx.oncomplete = () => resolve();
          tx.onerror = () => reject(tx.error || new Error('删除会话失败'));
          tx.onabort = () => reject(tx.error || new Error('删除会话被中止'));
        });
      } finally {
        db.close();
      }
    }

    async function loadStoredSession() {
      try {
        const value = await idbGet(SESSION_ID);
        if (!value || !value.token || !value.expiresAt) return null;
        if (Number(value.expiresAt) * 1000 <= Date.now()) {
          await idbDelete(SESSION_ID);
          return null;
        }
        return value;
      } catch {
        return null;
      }
    }

    async function storeSession(session) {
      try {
        await idbSet(SESSION_ID, session);
      } catch {
        // The in-memory session still works for this page lifetime.
      }
    }

    async function deleteStoredSession() {
      try {
        await idbDelete(SESSION_ID);
      } catch {
        // Best effort; a stale token is rejected by the server.
      }
    }

    // ---------------------------------------------------------------------
    // Formatting and small helpers
    // ---------------------------------------------------------------------

    function formatRemaining(ms) {
      if (!Number.isFinite(ms) || ms <= 0) return '已过期';
      const totalMinutes = Math.ceil(ms / 60000);
      if (totalMinutes < 60) return totalMinutes + ' 分钟';
      const hours = Math.floor(totalMinutes / 60);
      const minutes = totalMinutes % 60;
      if (hours < 24) return hours + ' 小时' + (minutes ? ' ' + minutes + ' 分' : '');
      const days = Math.floor(hours / 24);
      return days + ' 天' + (hours % 24 ? ' ' + (hours % 24) + ' 小时' : '');
    }

    function serviceHost(base) {
      try {
        return new URL(base).host;
      } catch {
        return base;
      }
    }

    function tunnelCommand(base) {
      const port = (() => {
        try {
          return new URL(base).port || '8766';
        } catch {
          return '8766';
        }
      })();
      return 'ssh -L ' + port + ':127.0.0.1:' + port + ' <mac-user>@<mac-host>';
    }

    function copyText(text, label, say) {
      if (!text) return;
      if (!navigator.clipboard || !navigator.clipboard.writeText) {
        say('error', '当前环境不允许自动复制，请手动选择');
        return;
      }
      navigator.clipboard.writeText(text).then(
        () => say('ok', label + '已复制'),
        () => say('error', '复制失败，请手动选择')
      );
    }

    // ---------------------------------------------------------------------
    // Icons
    // ---------------------------------------------------------------------

    function LockGlyph({ size = 18 }) {
      return h('svg', {
        width: size,
        height: size,
        viewBox: '0 0 24 24',
        fill: 'none',
        stroke: 'currentColor',
        strokeWidth: 1.8,
        strokeLinecap: 'round',
        strokeLinejoin: 'round',
        'aria-hidden': 'true',
      },
        h('rect', { x: 4, y: 10, width: 16, height: 11, rx: 2.5 }),
        h('path', { d: 'M8 10V7a4 4 0 0 1 8 0v3' }),
        h('path', { d: 'M12 14.5v2.5' })
      );
    }

    function KeyGlyph({ size = 18 }) {
      return h('svg', {
        width: size,
        height: size,
        viewBox: '0 0 24 24',
        fill: 'none',
        stroke: 'currentColor',
        strokeWidth: 1.8,
        strokeLinecap: 'round',
        strokeLinejoin: 'round',
        'aria-hidden': 'true',
      },
        h('circle', { cx: 8, cy: 15, r: 4 }),
        h('path', { d: 'M11.2 12.2 20 3.5' }),
        h('path', { d: 'm15.5 8 2.5 2.5' }),
        h('path', { d: 'm18 5.5 2 2' })
      );
    }

    function RefreshGlyph({ size = 15 }) {
      return h('svg', {
        width: size,
        height: size,
        viewBox: '0 0 16 16',
        fill: 'none',
        stroke: 'currentColor',
        strokeWidth: 1.4,
        strokeLinecap: 'round',
        strokeLinejoin: 'round',
        'aria-hidden': 'true',
      },
        h('path', { d: 'M13.2 6.2A5.4 5.4 0 1 0 13 10.2' }),
        h('path', { d: 'M13.2 2.6v3.6H9.6' })
      );
    }

    function MacGlyph({ size = 18 }) {
      return h('svg', {
        width: size,
        height: size,
        viewBox: '0 0 24 24',
        fill: 'none',
        stroke: 'currentColor',
        strokeWidth: 1.7,
        strokeLinecap: 'round',
        strokeLinejoin: 'round',
        'aria-hidden': 'true',
      },
        h('rect', { x: 3, y: 4, width: 18, height: 13, rx: 2 }),
        h('path', { d: 'M8 21h8' }),
        h('path', { d: 'M12 17v4' })
      );
    }

    function ShieldGlyph({ size = 18 }) {
      return h('svg', {
        width: size,
        height: size,
        viewBox: '0 0 24 24',
        fill: 'none',
        stroke: 'currentColor',
        strokeWidth: 1.7,
        strokeLinecap: 'round',
        strokeLinejoin: 'round',
        'aria-hidden': 'true',
      },
        h('path', { d: 'M12 3.5 19 6v5.5c0 4.3-2.9 7.4-7 9-4.1-1.6-7-4.7-7-9V6z' }),
        h('path', { d: 'm9 12 2 2 4-4' })
      );
    }

    function FingerprintGlyph({ size = 18 }) {
      return h('svg', {
        width: size,
        height: size,
        viewBox: '0 0 24 24',
        fill: 'none',
        stroke: 'currentColor',
        strokeWidth: 1.6,
        strokeLinecap: 'round',
        strokeLinejoin: 'round',
        'aria-hidden': 'true',
      },
        h('path', { d: 'M6.5 10a5.5 5.5 0 0 1 11 0' }),
        h('path', { d: 'M5 13.5a7 7 0 0 1 14 0' }),
        h('path', { d: 'M8 16a4 4 0 0 1 8 0' }),
        h('path', { d: 'M11 19.5c.4-.7.7-1.5.7-2.4' })
      );
    }

    // ---------------------------------------------------------------------
    // Shared UI bits
    // ---------------------------------------------------------------------

    function Dot({ tone }) {
      const toneClass = tone === 'green' ? 'rm-dot-green' : tone === 'amber' ? 'rm-dot-amber' : 'rm-dot-grey';
      return h('span', {
        className: 'rm-dot ' + toneClass,
        'aria-hidden': 'true',
      });
    }

    function Badge({ tone = 'grey', children }) {
      return h('span', { className: 'rm-badge rm-badge-' + tone }, children);
    }

    function Button({ kind = 'default', ...props }) {
      return h('button', {
        type: 'button',
        ...props,
        className: 'rm-btn rm-btn-' + kind + (props.className ? ' ' + props.className : ''),
      });
    }

    function Notice({ tone, children }) {
      if (!children) return null;
      return h('p', { className: 'rm-notice rm-notice-' + (tone || 'info'), role: 'status' }, children);
    }

    // ---------------------------------------------------------------------
    // Sidebar icon
    // ---------------------------------------------------------------------

    function SidebarIcon() {
      const conn = useConnection();
      return h('span', { className: 'rm-side', title: conn.label },
        h('span', { className: 'rm-side-glyph' }, h(MacGlyph, { size: 17 })),
        h(Dot, { tone: conn.tone })
      );
    }

    function MetricGlyph({ kind, size = 11 }) {
      const common = {
        width: size,
        height: size,
        viewBox: '0 0 24 24',
        fill: 'none',
        stroke: 'currentColor',
        strokeWidth: 2,
        strokeLinecap: 'round',
        strokeLinejoin: 'round',
        'aria-hidden': 'true',
      };
      if (kind === 'cpu') {
        return h('svg', common,
          h('rect', { x: 7, y: 7, width: 10, height: 10, rx: 2 }),
          h('path', { d: 'M9 3v4M15 3v4M9 17v4M15 17v4M3 9h4M3 15h4M17 9h4M17 15h4' })
        );
      }
      if (kind === 'memory') {
        return h('svg', common,
          h('rect', { x: 3, y: 7, width: 18, height: 10, rx: 2 }),
          h('path', { d: 'M7 10v4M12 10v4M17 10v4M7 17v3M17 17v3' })
        );
      }
      if (kind === 'disk') {
        return h('svg', common,
          h('rect', { x: 3, y: 4, width: 18, height: 16, rx: 2 }),
          h('path', { d: 'M3 10h18' }),
          h('circle', { cx: 12, cy: 15, r: 2 })
        );
      }
      return h('svg', common,
        h('path', { d: 'M8 4v13M5 7l3-3 3 3M16 20V7M13 17l3 3 3-3' })
      );
    }

    function formatPercent(value) {
      return Number.isFinite(value) ? Math.round(value) + '%' : '—';
    }

    function formatRate(value) {
      if (!Number.isFinite(value) || value < 0) return '—';
      if (value >= 1024 * 1024 * 1024) return (value / (1024 * 1024 * 1024)).toFixed(1) + 'G';
      if (value >= 1024 * 1024) return (value / (1024 * 1024)).toFixed(1) + 'M';
      if (value >= 1024) return (value / 1024).toFixed(1) + 'K';
      return Math.round(value) + 'B';
    }

    function RemoteMacFooterMetrics({ wide }) {
      const conn = useConnection();
      const metrics = useRemoteMetrics();

      const value = metrics || {};
      const summary = [
        'CPU ' + formatPercent(value.cpu),
        '内存 ' + formatPercent(value.memory),
        '磁盘 ' + formatPercent(value.disk),
        '下行 ' + formatRate(value.down) + '/s',
        '上行 ' + formatRate(value.up) + '/s',
      ].join(' · ');

      if (!wide) {
        return h('span', { className: 'rm-foot-rail', title: summary },
          h(MacGlyph, { size: 18 })
        );
      }

      return h('div', { className: 'rm-foot', title: summary, role: 'group', 'aria-label': summary },
        h('div', { className: 'rm-foot-head' },
          h('span', { className: 'rm-foot-badge' }, h(MacGlyph, { size: 12 })),
          h('span', { className: 'rm-foot-title' }, '我的Mac'),
          h(Dot, { tone: conn.tone })
        ),
        h('div', { className: 'rm-foot-grid' },
          h('span', { className: 'rm-foot-item', title: 'CPU ' + formatPercent(value.cpu) },
            h(MetricGlyph, { kind: 'cpu' }), h('span', { className: 'rm-foot-value' }, formatPercent(value.cpu))),
          h('span', { className: 'rm-foot-item', title: '内存 ' + formatPercent(value.memory) },
            h(MetricGlyph, { kind: 'memory' }), h('span', { className: 'rm-foot-value' }, formatPercent(value.memory))),
          h('span', { className: 'rm-foot-item', title: '磁盘 ' + formatPercent(value.disk) },
            h(MetricGlyph, { kind: 'disk' }), h('span', { className: 'rm-foot-value' }, formatPercent(value.disk))),
          h('span', { className: 'rm-foot-item rm-foot-net', title: '下行 ' + formatRate(value.down) + '/s · 上行 ' + formatRate(value.up) + '/s' },
            h('span', { className: 'rm-foot-net-group' },
              h(MetricGlyph, { kind: 'net' }),
              h('span', { className: 'rm-foot-value rm-foot-down' }, '↓' + formatRate(value.down) + '/s')
            ),
            h('span', { className: 'rm-foot-value rm-foot-up' }, '↑' + formatRate(value.up) + '/s')
          )
        )
      );
    }

    // ---------------------------------------------------------------------
    // Page
    // ---------------------------------------------------------------------

    function RemoteMacPage() {
      const conn = useConnection();
      const [phase, setPhase] = React.useState('checking');
      const [health, setHealth] = React.useState(null);
      const [serviceInput, setServiceInput] = React.useState(serviceBase);
      const [busy, setBusy] = React.useState(false);
      const [bridgeBusy, setBridgeBusy] = React.useState(false);
      const [disconnecting, setDisconnecting] = React.useState(false);
      const [error, setError] = React.useState('');
      const [notice, setNotice] = React.useState('');
      const [code, setCode] = React.useState('');
      const [remember, setRemember] = React.useState(true);
      const [session, setSession] = React.useState(null);
      const [probe, setProbe] = React.useState(null);
      const [flow, setFlow] = React.useState(null);
      const [popupUrl, setPopupUrl] = React.useState('');
      const [nowTick, setNowTick] = React.useState(Date.now());
      const [networkState, setNetworkState] = React.useState(null);
      const [devices, setDevices] = React.useState([]);
      const [networkBusy, setNetworkBusy] = React.useState(false);
      const [restartArmed, setRestartArmed] = React.useState(false);
      const tokenRef = React.useRef('');
      const popupRef = React.useRef(null);
      const bridgeTriedRef = React.useRef(false);
      const autoUnlockTriedRef = React.useRef(false);
      const autoUnlockSuppressedRef = React.useRef(false);
      const rememberRef = React.useRef(true);

      const say = React.useCallback((tone, text) => {
        if (tone === 'error') {
          setError(text);
          setNotice('');
        } else {
          setNotice(text);
          setError('');
        }
      }, []);

      const clearSession = React.useCallback(async () => {
        activeSession = null;
        tokenRef.current = '';
        setSession(null);
        await deleteStoredSession();
        if (connection.value.paired) {
          connection.set({ tone: 'amber', label: 'Mac 服务已连接，待验证', paired: true });
        } else {
          connection.set({ tone: 'grey', label: '未连接', paired: false });
        }
      }, []);

      const acceptSession = React.useCallback(async (data, authMethod, shouldRemember, message) => {
        const next = {
          token: data.token,
          expiresAt: Number(data.expiresAt),
          authMethod: authMethod || 'unknown',
        };
        activeSession = next;
        tokenRef.current = next.token;
        connection.set({ tone: 'green', label: 'Mac 已连接并解锁', paired: true });
        setSession(next);
        setPhase('unlocked');
        setCode('');
        setFlow(null);
        setPopupUrl('');
        setError('');
        setNotice(message || '已解锁 Mac 服务');
        if (shouldRemember) await storeSession(next);
        else await deleteStoredSession();
        if (popupRef.current) {
          try { popupRef.current.close(); } catch { /* ignore */ }
          popupRef.current = null;
        }
      }, []);

      const load = React.useCallback(async (base) => {
        setPhase('checking');
        setError('');
        setNotice('');
        setProbe(null);
        let nextHealth = null;
        try {
          nextHealth = await fetchHealth(base);
        } catch (healthError) {
          setHealth(null);
          setConnectionFromHealth(null);
          setPhase('offline');
          setError(messageOf(healthError));
          return;
        }
        setHealth(nextHealth);
        setConnectionFromHealth(nextHealth);
        if (!nextHealth.paired) {
          setPhase('unpaired');
          await clearSession();
          return;
        }
        const stored = await loadStoredSession();
        if (stored) {
          try {
            const check = await apiRequest(base, '/api/session', { token: stored.token });
            if (check && check.ok) {
              const next = {
                token: stored.token,
                expiresAt: Number(check.expiresAt || stored.expiresAt),
                authMethod: check.authMethod || stored.authMethod || 'unknown',
              };
              activeSession = next;
              tokenRef.current = next.token;
              connection.set({ tone: 'green', label: 'Mac 已连接并解锁', paired: true });
              setSession(next);
              setPhase('unlocked');
              return;
            }
          } catch {
            // Expired or revoked; fall through to locked.
          }
          await clearSession();
        }
        if (
          !autoUnlockSuppressedRef.current &&
          !autoUnlockTriedRef.current &&
          Array.isArray(nextHealth.features) &&
          nextHealth.features.includes(FEATURE_DEVICE)
        ) {
          autoUnlockTriedRef.current = true;
          setNotice('正在尝试家庭局域网免密…');
          try {
            const result = await bridgeRequest('/auto-unlock', {
              method: 'POST',
              body: { remember: !!rememberRef.current },
              timeoutMs: AUTO_UNLOCK_TIMEOUT_MS,
            });
            if (result && result.ok && result.token) {
              await acceptSession(
                result,
                'device',
                !!rememberRef.current,
                '已通过家庭局域网免密解锁'
              );
              return;
            }
            if (result && result.reason) {
              const text = reasonText(result.reason, result.reasons);
              if (QUIET_REASONS.has(result.reason)) setNotice(text);
              else setError(text);
            } else {
              setNotice('家庭局域网免密未生效，已回退到验证码/Passkey');
            }
          } catch (bridgeError) {
            if (bridgeError instanceof ServiceError && bridgeError.status === 404) {
              setNotice('本机连接桥版本较旧，家庭局域网免密不可用');
            } else if (bridgeError instanceof ServiceError && bridgeError.status === 0) {
              setNotice('本机连接桥不可用，已回退到验证码/Passkey');
            } else {
              setNotice('家庭局域网免密尝试失败，已回退到验证码/Passkey');
            }
          }
        }
        setPhase('locked');
        connection.set({ tone: 'amber', label: 'Mac 服务已连接，待验证', paired: true });
      }, [acceptSession, clearSession]);

      const refreshNetworkState = React.useCallback(async (cancelled) => {
        if (!tokenRef.current) return;
        setNetworkBusy(true);
        try {
          const [networkResult, deviceResult] = await Promise.allSettled([
            bridgeRequest('/network', { timeoutMs: 8000 }),
            apiRequest(serviceBase, '/api/device/list', { token: tokenRef.current }),
          ]);
          if (cancelled && cancelled()) return;
          if (networkResult.status === 'fulfilled') {
            setNetworkState(networkResult.value || { ok: false, reason: 'bad_response' });
          } else {
            const reason = networkResult.reason;
            setNetworkState({
              ok: false,
              reason: reason instanceof ServiceError && reason.status === 404
                ? 'bridge_unsupported'
                : 'bridge_unavailable',
              message: bridgeErrorText(reason),
            });
          }
          if (deviceResult.status === 'fulfilled' && Array.isArray(deviceResult.value.devices)) {
            setDevices(deviceResult.value.devices);
          } else {
            setDevices([]);
          }
        } finally {
          setNetworkBusy(false);
        }
      }, []);

      const enrollDevice = React.useCallback(async () => {
        if (networkBusy) return;
        if (!tokenRef.current) {
          say('error', '会话已过期，请重新验证');
          return;
        }
        if (session && session.authMethod === 'device') {
          say('error', '请先用验证码或 Passkey 解锁后再修改');
          return;
        }
        setNetworkBusy(true);
        try {
          const result = await bridgeRequest('/device/enroll', {
            method: 'POST',
            body: { token: tokenRef.current },
            timeoutMs: 15000,
          });
          if (result && result.ok) {
            say('ok', '已启用本机免密；下一步请标记当前家庭网络');
            await refreshNetworkState();
          } else {
            say('error', reasonText(result && result.reason, result && result.reasons));
          }
        } catch (bridgeError) {
          say('error', bridgeErrorText(bridgeError));
        } finally {
          setNetworkBusy(false);
        }
      }, [networkBusy, refreshNetworkState, say, session]);

      const markHomeNetwork = React.useCallback(async () => {
        if (networkBusy) return;
        if (!tokenRef.current) {
          say('error', '会话已过期，请重新验证');
          return;
        }
        if (session && session.authMethod === 'device') {
          say('error', '请先用验证码或 Passkey 解锁后再修改');
          return;
        }
        setNetworkBusy(true);
        try {
          const result = await bridgeRequest('/baseline', {
            method: 'POST',
            body: { token: tokenRef.current },
            timeoutMs: 15000,
          });
          if (result && result.ok) {
            say('ok', '已把当前网络标记为家庭网络');
            await refreshNetworkState();
          } else {
            say('error', reasonText(result && result.reason, result && result.reasons));
          }
        } catch (bridgeError) {
          say('error', bridgeErrorText(bridgeError));
        } finally {
          setNetworkBusy(false);
        }
      }, [networkBusy, refreshNetworkState, say, session]);

      const disableDeviceLocal = React.useCallback(async () => {
        if (networkBusy) return;
        setNetworkBusy(true);
        try {
          const result = await bridgeRequest('/device/forget', { method: 'POST' });
          if (result && result.ok) {
            say('ok', result.removed
              ? '已删除本机设备密钥；服务端登记可在设备列表中撤销'
              : '本机没有设备密钥');
            await refreshNetworkState();
          } else {
            say('error', reasonText(result && result.reason));
          }
        } catch (bridgeError) {
          say('error', bridgeErrorText(bridgeError));
        } finally {
          setNetworkBusy(false);
        }
      }, [networkBusy, refreshNetworkState, say]);

      const revokeDevice = React.useCallback(async (deviceId) => {
        if (networkBusy) return;
        if (!tokenRef.current) {
          say('error', '会话已过期，请重新验证');
          return;
        }
        if (session && session.authMethod === 'device') {
          say('error', '请先用验证码或 Passkey 解锁后再修改');
          return;
        }
        setNetworkBusy(true);
        try {
          const result = await apiRequest(serviceBase, '/api/device/revoke', {
            method: 'POST',
            token: tokenRef.current,
            body: { deviceId },
          });
          if (result && result.revoked) say('ok', '设备已撤销');
          else say('error', '设备不存在或已经撤销');
          await refreshNetworkState();
        } catch (revokeError) {
          say('error', bridgeErrorText(revokeError));
        } finally {
          setNetworkBusy(false);
        }
      }, [networkBusy, refreshNetworkState, say, session]);

      const connectBridge = React.useCallback(async () => {
        if (disconnecting) return;
        setBridgeBusy(true);
        setError('');
        setNotice('正在启动本机连接桥…');
        autoUnlockTriedRef.current = false;
        autoUnlockSuppressedRef.current = false;
        try {
          const result = await bridgeRequest('/ensure', { method: 'POST' });
          await load(serviceBase);
          setNotice((current) => current || result.message || '本地连接已就绪');
        } catch (bridgeError) {
          setPhase('offline');
          connection.set({ tone: 'grey', label: '本机连接桥不可用', paired: false });
          setError(messageOf(bridgeError));
          setNotice('');
        } finally {
          setBridgeBusy(false);
        }
      }, [load, disconnecting]);

      const disconnectBridge = React.useCallback(async () => {
        if (disconnecting) return;
        setDisconnecting(true);
        setError('');
        setNotice('正在断开 SSH 隧道…');
        try {
          const result = await bridgeRequest('/disconnect', { method: 'POST' });
          setHealth(null);
          connection.set({ tone: 'grey', label: 'SSH 隧道已断开', paired: false });
          setPhase('disconnected');
          setNotice(result.message || 'SSH 隧道已断开');
        } catch (bridgeError) {
          setError(messageOf(bridgeError));
          setNotice('');
        } finally {
          setDisconnecting(false);
        }
      }, [disconnecting]);

      React.useEffect(() => {
        if (phase !== 'offline' || bridgeTriedRef.current) return;
        bridgeTriedRef.current = true;
        void connectBridge();
      }, [phase, connectBridge]);

      React.useEffect(() => {
        void load(serviceBase);
      }, [load]);

      React.useEffect(() => {
        if (phase !== 'unlocked' || !health || !Array.isArray(health.features) ||
            !health.features.includes(FEATURE_DEVICE)) {
          setNetworkState(null);
          setDevices([]);
          return undefined;
        }
        let cancelled = false;
        void refreshNetworkState(() => cancelled);
        return () => {
          cancelled = true;
        };
      }, [phase, health, refreshNetworkState]);

      React.useEffect(() => {
        const handleOnline = () => {
          if (phase !== 'locked' && phase !== 'offline') return;
          autoUnlockTriedRef.current = false;
          void load(serviceBase);
        };
        window.addEventListener('online', handleOnline);
        return () => window.removeEventListener('online', handleOnline);
      }, [phase, load]);

      React.useEffect(() => {
        if (!session) return undefined;
        setNowTick(Date.now());
        const timer = setInterval(() => {
          setNowTick(Date.now());
          if (session.expiresAt * 1000 <= Date.now()) {
            autoUnlockSuppressedRef.current = true;
            void clearSession().then(() => {
              setPhase('locked');
              setNotice('会话已过期，请重新验证');
            });
          }
        }, 30000);
        return () => clearInterval(timer);
      }, [session, clearSession]);

      React.useEffect(() => {
        if (!flow) return undefined;
        let stopped = false;
        const tick = async () => {
          try {
            const query = '?flowId=' + encodeURIComponent(flow.flowId) +
              '&clientSecret=' + encodeURIComponent(flow.clientSecret);
            const data = await apiRequest(serviceBase, '/api/passkey/status' + query);
            if (stopped) return;
            if (data.status === 'complete' && data.token) {
              await acceptSession(data, 'passkey', flow.remember);
            } else if (data.status === 'pending') {
              const left = Math.max(0, (flow.expiresAt * 1000) - Date.now());
              if (left <= 0) {
                setFlow(null);
                setPopupUrl('');
                say('error', 'Passkey 验证超时，请重试');
              }
            }
          } catch (pollError) {
            if (stopped) return;
            if (pollError instanceof ServiceError && (pollError.status === 404 || pollError.status === 410)) {
              setFlow(null);
              setPopupUrl('');
              say('error', 'Passkey 验证已过期，请重新发起');
            }
          }
        };
        const timer = setInterval(tick, 1200);
        void tick();
        return () => {
          stopped = true;
          clearInterval(timer);
        };
      }, [flow, acceptSession, say]);

      const submitCode = async (event) => {
        event.preventDefault();
        if (busy) return;
        const clean = code.replace(/\D/g, '').slice(0, 6);
        if (clean.length !== 6) {
          say('error', '请输入 6 位验证码');
          return;
        }
        setBusy(true);
        try {
          const data = await apiRequest(serviceBase, '/api/unlock', {
            method: 'POST',
            body: { code: clean, remember },
          });
          await acceptSession(data, 'totp', remember);
        } catch (unlockError) {
          say('error', messageOf(unlockError));
        } finally {
          setBusy(false);
        }
      };

      const startPasskey = async () => {
        if (busy || !health || !health.passkeys) return;
        setBusy(true);
        say('info', '正在准备 Passkey 验证…');
        try {
          const data = await apiRequest(serviceBase, '/api/passkey/start', {
            method: 'POST',
            body: { remember },
          });
          const nextFlow = { ...data, remember };
          setFlow(nextFlow);
          setPopupUrl(data.authUrl);
          const popup = window.open(data.authUrl, 'remote-mac-passkey', 'popup=yes,width=520,height=680');
          popupRef.current = popup || null;
          if (!popup) {
            say('error', '验证窗口被拦截；点下方链接手动打开验证页');
          } else {
            say('info', '请在打开的 localhost 页面完成 Passkey 验证');
          }
        } catch (passkeyError) {
          say('error', messageOf(passkeyError));
          setFlow(null);
          setPopupUrl('');
        } finally {
          setBusy(false);
        }
      };

      const lock = async () => {
        if (busy) return;
        autoUnlockSuppressedRef.current = true;
        setBusy(true);
        try {
          if (tokenRef.current) {
            await apiRequest(serviceBase, '/api/lock', {
              method: 'POST',
              body: {},
              token: tokenRef.current,
            });
          }
        } catch {
          // Clearing the local token is still the safe action.
        } finally {
          await clearSession();
          setPhase('locked');
          setNotice('已锁定；下次打开需要重新验证');
          setProbe(null);
          setBusy(false);
        }
      };

      const serviceSupportsRestart = () =>
        Boolean(health && Array.isArray(health.features) && health.features.includes(FEATURE_RESTART_ZCODE));

      const restartZcode = async () => {
        if (busy || !tokenRef.current) return;
        setRestartArmed(false);
        setBusy(true);
        say('info', '正在重启 Mac 上的 ZCode…');
        try {
          const data = await apiRequest(serviceBase, '/api/system/restart-zcode', {
            method: 'POST',
            body: {},
            token: tokenRef.current,
          });
          say('ok', data && data.forced ? 'ZCode 已强制重启（进程未在 4 秒内退出）' : 'ZCode 已重启');
        } catch (restartError) {
          if (restartError instanceof ServiceError && restartError.status === 401) {
            autoUnlockSuppressedRef.current = true;
            await clearSession();
            setPhase('locked');
          }
          say('error', messageOf(restartError));
        } finally {
          setBusy(false);
        }
      };

      const runProbe = async () => {
        if (busy || !tokenRef.current) return;
        setBusy(true);
        say('info', '正在通过 Mac 服务请求 /api/capabilities…');
        try {
          const data = await apiRequest(serviceBase, '/api/probe', {
            method: 'POST',
            body: {},
            token: tokenRef.current,
          });
          setProbe(data);
          say('ok', '请求完成；访问密钥没有进入页面');
        } catch (probeError) {
          if (probeError instanceof ServiceError && probeError.status === 401) {
            autoUnlockSuppressedRef.current = true;
            await clearSession();
            setPhase('locked');
          }
          say('error', messageOf(probeError));
        } finally {
          setBusy(false);
        }
      };

      const saveService = async () => {
        if (busy) return;
        let next;
        try {
          next = saveServiceBase(serviceInput);
        } catch (saveError) {
          say('error', messageOf(saveError));
          return;
        }
        setServiceInput(next);
        autoUnlockTriedRef.current = false;
        autoUnlockSuppressedRef.current = false;
        await clearSession();
        await refreshConnection();
        await load(next);
      };

      const refresh = async () => {
        if (busy) return;
        setBusy(true);
        autoUnlockTriedRef.current = false;
        try {
          await refreshConnection();
          await load(serviceBase);
        } finally {
          setBusy(false);
        }
      };

      const copy = (text, label) => copyText(text, label, say);

      const renderSettings = () => h('section', { className: 'rm-card rm-settings' },
        h('div', { className: 'rm-section-head' },
          h('h2', null, '服务地址'),
          h('span', { className: 'rm-hint' }, '仅本机回环')),
        h('p', { className: 'rm-hint', style: { marginTop: 0 } },
          '默认通过 SSH 把 Windows 的 8766 转发到 Mac 的 8766。Passkey 必须使用 http://localhost:8766。'),
        h('div', { className: 'rm-service-row' },
          h('input', {
            className: 'rm-input rm-grow',
            value: serviceInput,
            onChange: (event) => setServiceInput(event.target.value),
            spellCheck: false,
            'aria-label': 'Mac 服务地址',
          }),
          h(Button, { onClick: saveService, disabled: busy }, '保存并检查'))
      );

      const tone = phase === 'locked' || phase === 'unlocked'
        ? (conn.tone === 'green' ? 'green' : conn.tone === 'amber' ? 'amber' : 'grey')
        : 'grey';
      const sessionRemaining = session ? formatRemaining(session.expiresAt * 1000 - nowTick) : '';

      const header = h('header', { className: 'rm-header' },
        h('div', { className: 'rm-header-main' },
          h('div', { className: 'rm-eyebrow' }, 'REMOTE MAC'),
          h('h1', { className: 'rm-title' }, '我的Mac'),
          h('p', { className: 'rm-sub' },
            '连接状态由 Mac 服务提供；访问密钥只由服务持有，DSH 页面不会读取。')
        ),
        h('div', { className: 'rm-header-side' },
          h(Badge, { tone }, h(Dot, { tone }), phaseLabel(phase, conn)),
          phase === 'locked' || phase === 'unlocked'
            ? h(Button, { kind: 'danger', onClick: disconnectBridge, disabled: disconnecting },
              disconnecting ? '断开中…' : '断开')
            : null
        )
      );

      if (phase === 'checking') {
        return h('div', { className: 'rm-page' },
          header,
          h('section', { className: 'rm-card rm-centered' },
            h('div', { className: 'rm-spinner', 'aria-hidden': 'true' }),
            h('h2', null, '正在检查 Mac 服务'),
            h('p', { className: 'rm-hint' }, '地址：', h('code', null, serviceBase)),
            h('p', { className: 'rm-hint' }, '正在等待本机连接桥与 Mac 服务；如果一直停在这里，可以点刷新或重新打开面板。')
          ),
          renderSettings()
        );
      }

      if (phase === 'offline' || phase === 'unpaired' || phase === 'disconnected') {
        return h('div', { className: 'rm-page' },
          header,
          h('section', { className: 'rm-card' },
            h('div', { className: 'rm-section-head' },
              h('div', null,
                h('h2', null, phase === 'offline' ? 'Mac 服务不可达' : phase === 'disconnected' ? 'SSH 隧道已断开' : 'Mac 服务还没有绑定'),
                h('p', { className: 'rm-hint' },
                  phase === 'offline'
                    ? '本机连接桥会启动 reno 和 SSH 隧道；点「一键连接」立即建立。'
                    : phase === 'disconnected'
                      ? '隧道已停止，Mac 服务当前不可达；点「一键连接」恢复。'
                      : '在 Mac 上初始化服务并完成 Passkey/验证码绑定后，再回到这里刷新。')
              ),
              h('div', { className: 'rm-actions' },
                h(Button, { kind: 'primary', onClick: connectBridge, disabled: busy || bridgeBusy || disconnecting },
                  h(RefreshGlyph), bridgeBusy ? '正在连接…' : '一键连接'),
                phase === 'offline'
                  ? h(Button, {
                    kind: 'danger',
                    onClick: disconnectBridge,
                    disabled: disconnecting,
                    title: '停止 bridge 的自动重试并断开由它持有的 SSH 隧道',
                  }, disconnecting ? '正在停止…' : '停止重试')
                  : null,
                h(Button, { onClick: refresh, disabled: busy || bridgeBusy || disconnecting }, '重试'))
            ),
            h(Notice, { tone: 'error' }, error),
            phase === 'unpaired'
              ? h('div', { className: 'rm-stack' },
                h('div', { className: 'rm-note' },
                  h('strong', null, '第一次使用'),
                  h('p', null, '在 Mac 上运行服务初始化，终端会打印一个 localhost 配对链接；用浏览器打开它，扫描二维码并注册 Passkey。'),
                  h('pre', { className: 'rm-code' }, 'python3 remote_mac_service.py init --upstream http://127.0.0.1:8765'),
                  h('p', { className: 'rm-hint' }, '如果服务已经初始化过，不要重复 init；直接读取 ~/Library/Application Support/RemoteMac/pairing-url.txt（仅当前用户可读）。'),
                  h('p', { className: 'rm-hint' }, '配对链接只在 Mac 服务页显示；不要把链接或配对码发到聊天里。')
                ),
                h('div', { className: 'rm-actions' },
                  h(Button, { onClick: () => copy(tunnelCommand(serviceBase), 'SSH 隧道命令') }, '复制 SSH 隧道命令'),
                  h(Button, { onClick: refresh, disabled: busy }, '已绑定，刷新'))
              )
              : h('div', { className: 'rm-stack' },
                h('div', { className: 'rm-note' },
                  h('strong', null, '本机连接桥'),
                  h('p', null, '登录 Windows 后它会自动启动 reno（8765）和 SSH 隧道（8766 / 反向 8765）。如果它没有运行，点上面的「一键连接」。'),
                  h('p', { className: 'rm-hint' }, '桥的配置在 %LOCALAPPDATA%\\RemoteMac\\bridge.json，日志在 %LOCALAPPDATA%\\RemoteMac\\logs\\bridge.log。')
                ),
                h('p', { className: 'rm-hint' }, '当前地址：', h('code', null, serviceBase)),
                h('p', { className: 'rm-hint' }, '手动兜底隧道：'),
                h('pre', { className: 'rm-code' }, tunnelCommand(serviceBase)),
                h('div', { className: 'rm-actions' },
                  h(Button, { onClick: () => copy(tunnelCommand(serviceBase), 'SSH 隧道命令') }, '复制隧道命令'),
                  h(Button, { onClick: refresh, disabled: busy || bridgeBusy }, '重新检查'))
              )
          ),
          renderSettings(),
          securityCard()
        );
      }

      const canManageDevices = !session || session.authMethod !== 'device';
      const renderHomeNetwork = () => {
        if (!health || !Array.isArray(health.features) || !health.features.includes(FEATURE_DEVICE)) {
          return null;
        }
        const enrolled = !!(networkState && networkState.ok && networkState.enrolled);
        const configured = !!(networkState && networkState.ok && networkState.baselineConfigured);
        const active = enrolled && configured;
        let statusText = '读取中…';
        if (networkState) {
          if (!networkState.ok) {
            statusText = reasonText(networkState.reason, networkState.reasons);
          } else if (!networkState.baselineConfigured) {
            statusText = '还没有标记家庭网络';
          } else if (networkState.evaluation && networkState.evaluation.match) {
            statusText = networkState.evaluation.unknown_ap
              ? '已匹配（检测到新的 AP，仅提示）'
              : '已匹配';
          } else {
            statusText = '不匹配：' + evaluationText(networkState.evaluation && networkState.evaluation.reasons);
          }
        }
        return h('section', { className: 'rm-card rm-home-net' },
          h('div', { className: 'rm-section-head' },
            h('div', null,
              h('h2', null, '家庭局域网免密'),
              h('p', { className: 'rm-hint' },
                '只在已标记的家庭 Wi-Fi 上自动解锁；其他网络仍回退到验证码或 Passkey。')
            ),
            h(Badge, { tone: active ? 'green' : 'grey' }, active ? '已启用' : '未启用')
          ),
          h('dl', { className: 'rm-kv' },
            h('dt', null, '本机密钥'), h('dd', null, enrolled ? '已保存' : '未保存'),
            h('dt', null, '家庭网络'), h('dd', null, configured ? '已标记' : '未标记'),
            h('dt', null, '当前网络'), h('dd', null, statusText)
          ),
          h('div', { className: 'rm-actions', style: { marginTop: 12 } },
            enrolled
              ? h(Button, { kind: 'danger', onClick: disableDeviceLocal, disabled: networkBusy }, '停用本机免密')
              : h(Button, {
                kind: 'primary',
                onClick: enrollDevice,
                disabled: networkBusy || !session || !canManageDevices,
              }, networkBusy ? '处理中…' : '启用本机免密'),
            h(Button, {
              onClick: markHomeNetwork,
              disabled: networkBusy || !session || !canManageDevices,
            }, '标记当前网络'),
            h(Button, {
              kind: 'quiet',
              onClick: () => refreshNetworkState(),
              disabled: networkBusy,
            }, networkBusy ? '刷新中…' : '刷新网络状态')
          ),
          canManageDevices
            ? null
            : h('p', { className: 'rm-hint' },
              '当前是免密会话；如需标记网络或撤销设备，请先用验证码或 Passkey 解锁。'),
          devices.length
            ? h('div', { className: 'rm-device-list' },
              h('p', { className: 'rm-hint' }, '已登记设备（' + devices.length + '）'),
              devices.map((device) => h('div', {
                className: 'rm-device-row',
                key: device.deviceId,
              },
                h('div', null,
                  h('strong', null, device.label || 'Windows'),
                  h('p', { className: 'rm-hint' },
                    'ID ' + String(device.deviceId).slice(0, 8) +
                    ' · 登记 ' + formatDeviceTime(device.createdAt))
                ),
                h(Button, {
                  kind: 'quiet',
                  onClick: () => revokeDevice(device.deviceId),
                  disabled: networkBusy || !canManageDevices,
                }, '撤销')
              ))
            )
            : h('p', { className: 'rm-hint' }, '还没有登记设备。')
        );
      };

      if (phase === 'locked') {
        return h('div', { className: 'rm-page' },
          header,
          h('div', { className: 'rm-grid' },
            h('section', { className: 'rm-card rm-unlock-card' },
              h('div', { className: 'rm-card-icon' }, h(LockGlyph, { size: 20 })),
              h('h2', null, '验证后连接'),
              h('p', { className: 'rm-hint' },
                '验证码和 Passkey 都在 Mac 服务端校验；DSH 只拿到短期会话。'),
              health && Array.isArray(health.features) && health.features.includes(FEATURE_DEVICE)
                ? h('p', { className: 'rm-hint' },
                  '已启用家庭局域网免密时，在已标记的家庭 Wi-Fi 上会自动尝试；失败则回退到下面的验证码/Passkey。')
                : null,
              health && health.passkeys > 0
                ? h('div', { className: 'rm-passkey-box' },
                  h('div', { className: 'rm-passkey-head' },
                    h('span', { className: 'rm-passkey-icon' }, h(FingerprintGlyph, { size: 19 })),
                    h('div', null,
                      h('strong', null, '用 Passkey 验证'),
                      h('p', { className: 'rm-hint' }, '在本机 localhost 验证页完成 Windows Hello / Touch ID。')
                    )
                  ),
                  h(Button, { kind: 'primary', onClick: startPasskey, disabled: busy || !!flow },
                    flow ? '等待 Passkey…' : '打开 Passkey 验证'))
                : null,
              h('div', { className: 'rm-divider' }, h('span', null, '或使用 Google Authenticator')),
              h('form', { className: 'rm-form', onSubmit: submitCode },
                h('label', { className: 'rm-label', htmlFor: 'rm-code' }, '6 位验证码'),
                h('div', { className: 'rm-inline' },
                  h('input', {
                    id: 'rm-code',
                    className: 'rm-input rm-code-input',
                    value: code,
                    onChange: (event) => setCode(event.target.value.replace(/\D/g, '').slice(0, 6)),
                    inputMode: 'numeric',
                    autoComplete: 'one-time-code',
                    maxLength: 6,
                    placeholder: '000000',
                    disabled: busy,
                    'aria-label': 'Google Authenticator 验证码',
                  }),
                  h(Button, { kind: 'primary', type: 'submit', disabled: busy || code.length !== 6 }, '解锁')
                ),
                h('label', { className: 'rm-check' },
                  h('input', {
                    type: 'checkbox',
                    checked: remember,
                    onChange: (event) => {
                      setRemember(event.target.checked);
                      rememberRef.current = event.target.checked;
                    },
                  }),
                  h('span', null, '24 小时内免验证（由 Mac 服务签发会话）')
                )
              ),
              h(Notice, { tone: 'error' }, error),
              h(Notice, { tone: 'info' }, notice),
              flow
                ? h('div', { className: 'rm-flow' },
                  h('p', { className: 'rm-hint' }, 'Passkey 验证进行中。不要关闭验证页；完成后这里会自动解锁。'),
                  popupUrl
                    ? h('a', { className: 'rm-link', href: popupUrl, target: '_blank', rel: 'noreferrer' }, '手动打开验证页')
                    : null,
                  h(Button, { kind: 'quiet', onClick: () => { setFlow(null); setPopupUrl(''); } }, '取消'))
                : null
            ),
            h('section', { className: 'rm-card' },
              h('div', { className: 'rm-section-head' },
                h('h2', null, '连接信息'),
                h(Button, { kind: 'quiet', onClick: refresh, disabled: busy }, h(RefreshGlyph), '刷新')
              ),
              h('dl', { className: 'rm-kv' },
                h('dt', null, '服务'), h('dd', null, h('code', null, serviceHost(serviceBase))),
                h('dt', null, '验证'), h('dd', null, 'TOTP、Passkey 或家庭局域网免密'),
                h('dt', null, '访问密钥'), h('dd', null, '由 Mac 服务持有'),
                h('dt', null, '会话'), h('dd', null, '尚未解锁')
              ),
              h('p', { className: 'rm-hint', style: { marginTop: 12 } },
                '首次使用需要先在 Mac 服务的配对页注册。已注册 Passkey 数量：', health ? health.passkeys : '—')
            )
          ),
          renderSettings(),
          securityCard()
        );
      }

      // unlocked
      return h('div', { className: 'rm-page' },
        header,
        h('div', { className: 'rm-grid' },
          h('section', { className: 'rm-card' },
            h('div', { className: 'rm-section-head' },
              h('div', null,
                h('h2', null, '已解锁'),
                h('p', { className: 'rm-hint' }, '短期会话由 Mac 服务签发；访问密钥没有进入这个页面。')
              ),
              h(Button, { kind: 'danger', onClick: lock, disabled: busy }, '立即锁定')
            ),
            h('dl', { className: 'rm-kv' },
              h('dt', null, '验证方式'), h('dd', null, authMethodLabel(session && session.authMethod)),
              h('dt', null, '会话剩余'), h('dd', null, sessionRemaining || '—'),
              h('dt', null, '过期时间'), h('dd', null, session ? new Date(session.expiresAt * 1000).toLocaleString('zh-CN') : '—'),
              h('dt', null, 'Passkey 数量'), h('dd', null, health ? String(health.passkeys) : '—')
            ),
            h('div', { className: 'rm-actions', style: { marginTop: 14 } },
              h(Button, { kind: 'primary', onClick: runProbe, disabled: busy }, h(KeyGlyph), '检查 Mac 服务'),
              h(Button, { kind: 'quiet', onClick: lock, disabled: busy }, '取消免验证 / 锁定'),
              restartArmed
                ? h(React.Fragment, null,
                  h(Button, { kind: 'danger', onClick: restartZcode, disabled: busy }, '确认重启 ZCode'),
                  h(Button, { kind: 'quiet', onClick: () => setRestartArmed(false), disabled: busy }, '取消'))
                : h(Button, {
                  kind: 'quiet',
                  onClick: () => setRestartArmed(true),
                  disabled: busy || !serviceSupportsRestart(),
                  title: serviceSupportsRestart() ? '关闭并重新打开 Mac 上的 ZCode' : 'Mac 服务版本较旧，不支持重启 ZCode',
                }, '重启 ZCode')),
            probe
              ? h('div', { className: 'rm-probe' },
                h('div', { className: 'rm-probe-head' },
                  h('strong', null, probe.ok ? '上游可达' : '上游返回错误'),
                  h('span', { className: 'rm-hint' }, 'HTTP ' + probe.status + ' · ' + probe.elapsedMs + ' ms')),
                h('pre', { className: 'rm-code rm-probe-body' }, JSON.stringify(probe.body, null, 2)))
              : null,
            h(Notice, { tone: 'error' }, error),
            h(Notice, { tone: 'info' }, notice)
          ),
          renderHomeNetwork(),
          h('section', { className: 'rm-card' },
            h('div', { className: 'rm-section-head' }, h('h2', null, '密钥与操作')),
            h('div', { className: 'rm-key-box' },
              h('div', { className: 'rm-key-icon' }, h(ShieldGlyph, { size: 20 })),
              h('div', null,
                h('strong', null, '访问密钥由 Mac 服务保管'),
                h('p', { className: 'rm-hint' },
                  '页面不提供查看或复制。需要访问 Mac 时，由服务端解密并附加到请求上；DSH 页面只能看到服务返回的结果。')
              )
            ),
            h('div', { className: 'rm-actions', style: { marginTop: 14 } },
              h(Button, { onClick: () => copy(tunnelCommand(serviceBase), 'SSH 隧道命令') }, '复制 SSH 隧道命令'),
              h(Button, { onClick: () => copy(serviceBase, '服务地址') }, '复制服务地址')),
            h('p', { className: 'rm-hint', style: { marginTop: 12 } },
              '服务地址只允许 localhost / 127.0.0.1；Passkey 要求使用 localhost。')
          )
        ),
        securityCard()
      );
    }

    function phaseLabel(phase, conn) {
      if (phase === 'checking') return '检查中';
      if (phase === 'offline') return '未连接';
      if (phase === 'disconnected') return '已断开';
      if (phase === 'unpaired') return '未绑定';
      if (phase === 'locked') return conn.tone === 'amber' ? '待验证' : conn.tone === 'green' ? '已连接' : '未连接';
      return '已连接';
    }

    function securityCard() {
      return h('details', { className: 'rm-card rm-details' },
        h('summary', null, '安全模型与边界'),
        h('ul', null,
          h('li', null, 'TOTP secret 和访问密钥只以 AES-GCM 密文保存在 Mac 服务的 SQLite；主密钥在 macOS Keychain，不在数据库文件里。'),
          h('li', null, 'TOTP 和 Passkey 都由 Mac 服务校验；Passkey 页面是独立的 localhost 源，不是 dsh-app://app。'),
          h('li', null, '家庭局域网免密使用 Windows DPAPI 保护的本机设备密钥，Mac 服务只存密文；每次解锁用一次性 nonce 的 HMAC-SHA256 校验，不跳过设备身份检查。'),
          h('li', null, '家庭网络基线由 Mac 保存，只有人工会话能修改；自动解锁失败或换了网络都会回退到验证码/Passkey，不会自动更新基线。'),
          h('li', null, 'DSH 页面只保存短期 session token；页面永远拿不到访问密钥。同源脚本无法像旧版本那样从 IndexedDB 解出密钥。'),
          h('li', null, '完全控制 Mac 账户或能读服务进程内存/Keychain 的人仍可绕过；这是 Mac 本地服务，不是远程服务器鉴权。'),
          h('li', null, 'SSH 隧道只应绑定本机回环地址；不要把 8766 暴露到局域网或公网。'))
      );
    }

    const CSS = `
      .rm-page {
        --rm-line: var(--dsw-alias-border-l2, rgba(127,127,127,.22));
        --rm-soft: var(--dsw-alias-bg-layer-2, rgba(127,127,127,.08));
        --rm-card: var(--dsw-alias-card-fill, var(--dsw-alias-bg-layer-1, transparent));
        --rm-text: var(--dsw-alias-label-primary, inherit);
        --rm-muted: var(--dsw-alias-label-tertiary, #888);
        --rm-accent: var(--dsw-alias-button-primary-fill, #5b6cff);
        --rm-inverted: var(--dsw-alias-label-primary-inverted, #fff);
        --rm-green: var(--dsw-alias-state-success-primary, #2ea36f);
        width: min(980px, 100%);
        height: 100%;
        margin: 0 auto;
        padding: 26px 28px 60px;
        display: flex;
        flex-direction: column;
        gap: 14px;
        flex: 1 1 auto;
        min-height: 0;
        overflow-x: hidden;
        overflow-y: auto;
        overscroll-behavior: contain;
        color: var(--rm-text);
        font: 13px/1.55 -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
        box-sizing: border-box;
      }
      .rm-page *, .rm-page *::before, .rm-page *::after { box-sizing: border-box; }
      .rm-header { display: flex; align-items: flex-start; justify-content: space-between; gap: 18px; margin-bottom: 6px; }
      .rm-header-main { min-width: 0; }
      .rm-eyebrow { color: var(--rm-muted); font-size: 10px; font-weight: 700; letter-spacing: .14em; }
      .rm-title { margin: 2px 0 4px; font-size: 27px; line-height: 1.2; letter-spacing: -.02em; font-weight: 650; }
      .rm-sub { margin: 0; color: var(--rm-muted); max-width: 62ch; }
      .rm-header-side { flex: none; padding-top: 4px; display: flex; align-items: center; gap: 8px; }
      .rm-badge { display: inline-flex; align-items: center; gap: 6px; padding: 5px 9px; border: .5px solid var(--rm-line); border-radius: 999px; color: var(--rm-muted); background: var(--rm-card); font-size: 11px; white-space: nowrap; }
      .rm-badge-green { color: var(--rm-green); }
      .rm-badge-amber { color: #d79a3f; }
      .rm-dot { width: 7px; height: 7px; border-radius: 50%; display: inline-block; flex: none; }
      .rm-dot-green { background: var(--dsw-alias-state-success-primary, #2ea36f); box-shadow: 0 0 0 3px color-mix(in srgb, var(--dsw-alias-state-success-primary, #2ea36f) 16%, transparent); }
      .rm-dot-amber { background: #d79a3f; box-shadow: 0 0 0 3px color-mix(in srgb, #d79a3f 16%, transparent); }
      .rm-dot-grey { background: var(--dsw-alias-label-tertiary, #8b8f97); }
      .rm-card { background: var(--rm-card); border: .5px solid var(--rm-line); border-radius: 12px; padding: 18px; min-width: 0; }
      .rm-grid { display: grid; grid-template-columns: minmax(0, 1fr); gap: 14px; align-items: start; }
      .rm-card h2 { margin: 0 0 5px; font-size: 14px; line-height: 1.35; font-weight: 650; }
      .rm-section-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; margin-bottom: 12px; }
      .rm-hint { margin: 7px 0 0; color: var(--rm-muted); font-size: 12px; }
      .rm-card code, .rm-code { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 11.5px; }
      .rm-code { display: block; margin: 10px 0 0; padding: 10px 11px; overflow-x: auto; border: .5px solid var(--rm-line); border-radius: 8px; background: var(--rm-soft); color: var(--rm-text); white-space: pre-wrap; word-break: break-all; }
      .rm-stack { display: grid; gap: 12px; }
      .rm-actions { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
      .rm-device-list { margin-top: 14px; }
      .rm-device-row { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 10px 0; border-top: .5px solid var(--rm-line); }
      .rm-device-row:first-of-type { border-top: 0; }
      .rm-device-row strong { font-size: 13px; }
      .rm-device-row .rm-hint { margin: 2px 0 0; }
      .rm-btn { display: inline-flex; align-items: center; justify-content: center; gap: 5px; min-height: 31px; padding: 5px 11px; border: .5px solid var(--rm-line); border-radius: 7px; background: var(--rm-soft); color: var(--rm-text); font: inherit; font-weight: 550; cursor: pointer; white-space: nowrap; }
      .rm-btn:hover { border-color: var(--dsw-alias-label-tertiary, #888); }
      .rm-btn:disabled { opacity: .55; cursor: default; }
      .rm-btn-primary { background: var(--rm-accent); border-color: transparent; color: var(--rm-inverted); }
      .rm-btn-danger { color: var(--dsw-alias-state-error-primary, #d64545); }
      .rm-btn-quiet { background: transparent; }
      .rm-btn:focus-visible, .rm-input:focus-visible, .rm-check input:focus-visible { outline: 2px solid var(--rm-accent); outline-offset: 2px; }
      .rm-link { color: var(--dsw-alias-link, #5b6cff); text-decoration: none; font-size: 12px; }
      .rm-link:hover { text-decoration: underline; }
      .rm-unlock-card { padding: 20px; }
      .rm-card-icon, .rm-key-icon, .rm-passkey-icon { display: inline-flex; align-items: center; justify-content: center; flex: none; width: 32px; height: 32px; border-radius: 9px; background: var(--rm-soft); color: var(--rm-muted); }
      .rm-card-icon { margin-bottom: 10px; }
      .rm-passkey-box { margin-top: 14px; padding: 12px; border: .5px solid var(--rm-line); border-radius: 9px; background: var(--rm-soft); }
      .rm-passkey-head { display: flex; align-items: flex-start; gap: 10px; justify-content: space-between; }
      .rm-passkey-head > div { min-width: 0; flex: 1; }
      .rm-passkey-head .rm-btn { flex: none; }
      .rm-passkey-head p { margin-top: 3px; }
      .rm-divider { display: flex; align-items: center; gap: 8px; margin: 16px 0 12px; color: var(--rm-muted); font-size: 11px; }
      .rm-divider::before, .rm-divider::after { content: ""; height: .5px; background: var(--rm-line); flex: 1; }
      .rm-form { display: grid; gap: 7px; }
      .rm-label { color: var(--rm-muted); font-size: 11px; }
      .rm-inline { display: flex; gap: 8px; align-items: center; }
      .rm-input { width: 100%; min-height: 32px; padding: 5px 9px; border: .5px solid var(--rm-line); border-radius: 7px; background: var(--dsw-alias-bg-base, transparent); color: var(--rm-text); font: inherit; }
      .rm-code-input { width: 128px; font-variant-numeric: tabular-nums; letter-spacing: .22em; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
      .rm-grow { flex: 1; }
      .rm-check { display: inline-flex; align-items: center; gap: 6px; margin-top: 4px; color: var(--rm-muted); font-size: 12px; cursor: pointer; }
      .rm-check input { accent-color: var(--rm-accent); }
      .rm-notice { margin: 12px 0 0; padding: 8px 10px; border-radius: 7px; font-size: 12px; }
      .rm-notice-error { color: var(--dsw-alias-state-error-primary, #d64545); background: color-mix(in srgb, var(--dsw-alias-state-error-primary, #d64545) 9%, transparent); }
      .rm-notice-info { color: var(--rm-muted); background: var(--rm-soft); }
      .rm-kv { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 7px 14px; margin: 0; font-size: 12px; }
      .rm-kv dt { color: var(--rm-muted); }
      .rm-kv dd { margin: 0; min-width: 0; overflow-wrap: anywhere; }
      .rm-probe { margin-top: 14px; padding-top: 12px; border-top: .5px solid var(--rm-line); }
      .rm-probe-head { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; }
      .rm-probe-body { max-height: 220px; overflow: auto; margin-top: 8px; }
      .rm-key-box { display: flex; align-items: flex-start; gap: 10px; padding: 12px; border: .5px solid var(--rm-line); border-radius: 9px; background: var(--rm-soft); }
      .rm-key-box > div:last-child { min-width: 0; }
      .rm-key-box strong { font-size: 13px; }
      .rm-settings { margin-top: 0; }
      .rm-service-row { display: flex; gap: 8px; align-items: center; }
      .rm-centered { min-height: 230px; display: flex; flex-direction: column; align-items: center; justify-content: center; text-align: center; }
      .rm-spinner { width: 24px; height: 24px; border: 2px solid var(--rm-line); border-top-color: var(--rm-accent); border-radius: 50%; animation: rm-spin .8s linear infinite; margin-bottom: 10px; }
      @keyframes rm-spin { to { transform: rotate(360deg); } }
      .rm-flow { margin-top: 12px; display: grid; gap: 8px; }
      .rm-details { margin-top: 0; }
      .rm-details summary { cursor: pointer; color: var(--rm-muted); font-weight: 550; }
      .rm-details ul { margin: 10px 0 0; padding-left: 18px; color: var(--rm-muted); font-size: 12px; }
      .rm-details li { margin: 5px 0; }
      .rm-note { padding: 12px; border: .5px solid var(--rm-line); border-radius: 9px; background: var(--rm-soft); }
      .rm-note strong { display: block; margin-bottom: 2px; }
      .rm-note p { margin: 6px 0; color: var(--rm-muted); font-size: 12px; }
      .rm-side { position: relative; display: inline-flex; align-items: center; justify-content: center; width: 18px; height: 18px; }
      .rm-side-glyph { display: inline-flex; color: currentColor; }
      .rm-side .rm-dot { position: absolute; right: -2px; bottom: -1px; width: 6px; height: 6px; box-shadow: 0 0 0 1.5px var(--dsw-alias-bg-base, #17181b); }
      .rm-foot {
        --foot-accent: #e09a4a;
        --foot-soft: color-mix(in srgb, var(--foot-accent) 14%, transparent);
        --foot-line: color-mix(in srgb, var(--foot-accent) 30%, var(--dsw-alias-border-l2, rgba(127,127,127,.22)));
        flex: 1 1 0;
        min-width: 0;
        margin: 3px 3px 4px;
        padding: 6px 8px 7px;
        border: 1px solid var(--dsw-alias-border-l2, rgba(127,127,127,.22));
        border-color: var(--foot-line);
        border-left: 2px solid var(--foot-accent);
        border-radius: 9px;
        background-color: var(--dsw-alias-card-fill, var(--dsw-alias-bg-layer-1, transparent));
        background-image: linear-gradient(135deg, var(--foot-soft), transparent 66%);
        color: var(--dsw-alias-label-primary, inherit);
        font: 10px/1.2 -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
      }
      .rm-foot-rail { display: inline-flex; align-items: center; justify-content: center; color: #e09a4a; }
      .rm-foot-head { display: flex; align-items: center; gap: 5px; min-width: 0; margin-bottom: 4px; }
      .rm-foot-badge { display: inline-flex; align-items: center; justify-content: center; flex: none; width: 16px; height: 16px; border-radius: 5px; background: var(--dsw-alias-bg-layer-2, rgba(127,127,127,.1)); background: var(--foot-soft); color: var(--foot-accent); }
      .rm-foot-title { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--foot-accent); font-size: 10.5px; font-weight: 700; letter-spacing: .02em; }
      .rm-foot-head .rm-dot { flex: none; margin-left: auto; }
      .rm-foot-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 3px; }
      .rm-foot-item { display: inline-flex; align-items: center; gap: 2px; min-width: 0; white-space: nowrap; color: var(--dsw-alias-label-tertiary, #888); }
      .rm-foot-item svg { flex: none; opacity: .8; }
      .rm-foot-value { color: var(--dsw-alias-label-primary, inherit); font-size: 10.5px; font-weight: 600; font-variant-numeric: tabular-nums; }
      .rm-foot-net { grid-column: 1 / -1; display: flex; align-items: center; justify-content: space-between; gap: 2px; margin-top: 2px; padding-top: 4px; border-top: 1px solid var(--foot-line); overflow: hidden; }
      .rm-foot-net > * { flex: none; }
      .rm-foot-net-group { display: inline-flex; align-items: center; gap: 2px; }
      .rm-foot-net svg { color: var(--foot-accent); opacity: .9; }
      .rm-foot-down { color: #3c9df0; }
      .rm-foot-up { color: #2fae7a; }
      @media (max-width: 760px) {
        .rm-page { padding: 18px 14px 44px; }
        .rm-grid { grid-template-columns: minmax(0, 1fr); }
        .rm-header { flex-direction: column; gap: 8px; }
        .rm-header-side { padding-top: 0; }
        .rm-passkey-head { flex-direction: column; }
        .rm-passkey-head .rm-btn { width: 100%; }
        .rm-service-row { flex-direction: column; align-items: stretch; }
      }
    `;

    // ---------------------------------------------------------------------
    // Plugin entry
    // ---------------------------------------------------------------------

    return {
      inject: ['slots', 'layout'],
      apply(ctx) {
        ctx.effect(() => {
          const style = document.createElement('style');
          style.setAttribute('data-remote-mac', 'styles');
          style.textContent = CSS;
          document.head.appendChild(style);
          return () => style.remove();
        }, 'remote-mac: styles');

        ctx.effect(() => {
          let stopped = false;
          const tick = () => {
            if (!stopped && document.visibilityState === 'visible') void refreshConnection();
          };
          tick();
          const timer = setInterval(tick, HEALTH_POLL_MS);
          const onVisible = () => { if (document.visibilityState === 'visible') tick(); };
          document.addEventListener('visibilitychange', onVisible);
          window.addEventListener('focus', onVisible);
          return () => {
            stopped = true;
            clearInterval(timer);
            document.removeEventListener('visibilitychange', onVisible);
            window.removeEventListener('focus', onVisible);
          };
        }, 'remote-mac: service reachability');

        ctx.effect(() => {
          let stopped = false;
          let inFlight = false;
          const tick = async () => {
            if (stopped || inFlight) return;
            const session = activeSession && Number(activeSession.expiresAt) * 1000 > Date.now()
              ? activeSession
              : await loadStoredSession();
            if (!session || !session.token) {
              remoteMetricsStore.publish(null);
              return;
            }
            inFlight = true;
            try {
              const next = await apiRequest(readStoredBase(), '/api/system', {
                token: session.token,
                timeoutMs: METRICS_TIMEOUT_MS,
              });
              if (!stopped) remoteMetricsStore.publish(next);
            } catch {
              if (!stopped) remoteMetricsStore.publish(null);
            } finally {
              inFlight = false;
            }
          };
          tick();
          const timer = setInterval(tick, METRICS_POLL_MS);
          const onVisible = () => { if (document.visibilityState === 'visible') void tick(); };
          document.addEventListener('visibilitychange', onVisible);
          window.addEventListener('focus', onVisible);
          return () => {
            stopped = true;
            clearInterval(timer);
            document.removeEventListener('visibilitychange', onVisible);
            window.removeEventListener('focus', onVisible);
          };
        }, 'remote-mac: system metrics');

        ctx.slots.inject('main', () => ctx.slots.register({
          name: 'main',
          key: PANEL_ID,
        }, RemoteMacPage));

        ctx.slots.inject('sidebar.panellist', () => ctx.slots.register({
          name: 'sidebar.panellist',
          id: PANEL_ID,
          order: 20,
          label: () => '我的Mac',
        }, SidebarIcon));

        ctx.slots.inject('sidebar.footer.action', () => ctx.slots.register({
          name: 'sidebar.footer.action',
          id: 'remote-mac-stats',
          order: 20,
        }, RemoteMacFooterMetrics));
      },
    };
  },
});

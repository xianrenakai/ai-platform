/* 平台适配层：把独立版任务单接到 AI-Platform 后端。
 *
 * 独立版（双击 start.bat）由 Node 提供 /api/join、/api/state、/api/level、/api/unlock；
 * 平台版由 FastAPI 在同样的路径上提供同名接口（见 backend/app/routers/decryption.py），
 * 所以接口路径不用改，这里只做两件事：
 *   1) 游客沙盒（?mode=sandbox）：把「加入」换成申请一个不落库的临时身份；
 *   2) 平台里已经登录过，跳过姓名/学号/班级表单，直接进任务单。
 */
(function () {
  'use strict';

  var params = new URLSearchParams(location.search);
  var sandbox = params.get('mode') === 'sandbox';
  var origFetch = window.fetch.bind(window);

  var style = document.createElement('style');
  style.textContent = 'html.platform-mode #loginView{display:none!important}';
  document.head.appendChild(style);

  window.__PLATFORM__ = { sandbox: sandbox };

  window.__platformJoin = function () {
    if (sandbox) {
      return origFetch('/api/decryption/sandbox/start', { method: 'POST' })
        .then(function (r) { return r.json(); })
        .catch(function () { return { ok: false, error: '无法连接服务器，请稍后再试' }; });
    }
    return origFetch('/api/decryption/join', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}'
    })
      .then(function (r) {
        if (r.status === 401) {
          return { ok: false, error: '请先在平台登录，再从课程页进入本任务单' };
        }
        return r.json();
      })
      .catch(function () { return { ok: false, error: '无法连接服务器，请稍后再试' }; });
  };
})();

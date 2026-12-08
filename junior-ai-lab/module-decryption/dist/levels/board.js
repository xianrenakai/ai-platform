/* 每关页内的「全班排行榜」：读取 sid（由外层任务单传入），定时拉取 /api/state */
(function () {
  var sid = '';
  try { sid = new URLSearchParams(location.search).get('sid') || ''; } catch (e) { sid = ''; }
  var OFFLINE = false;
  try { OFFLINE = !!localStorage.getItem('jiami_offline'); } catch (e) { OFFLINE = false; }
  var page = /l1\.html/.test(location.pathname) ? 'lv1'
    : (/l2\.html/.test(location.pathname) ? 'lv2'
    : (/l4\.html/.test(location.pathname) ? 'lv4' : 'lv3'));
  document.body.classList.add(page);
  document.body.classList.add('inShell');
  if (OFFLINE) document.body.classList.add('offline');

  var panel = null;
  function build() {
    if (OFFLINE) return;
    panel = document.createElement('aside');
    panel.className = 'rankPanel';
    panel.innerHTML =
      '<div class="rpHead"><span class="rpLive"></span>🏆 全班排行榜<span class="rpCnt" id="rpCnt">— 人</span></div>' +
      '<div class="rpBody" id="rpBody"><div class="rpEmpty">正在读取全班成绩…</div></div>' +
      '<div class="rpFoot"><span>我的名次 <b id="rpMeRank">—</b></span><span>总分 <b id="rpMeScore">0</b></span></div>';

    if (page === 'lv1') {
      // 挂在 .container 上并固定定位：这样输入界面和“成绩单”界面都能看到排名
      var host = document.querySelector('.container') || document.body;
      host.appendChild(panel);
      return;
    }
    document.body.appendChild(panel);
  }

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
    });
  }
  function fmt(n) {
    n = Number(n) || 0;
    return Math.round(n * 10) / 10;
  }

  var lastRanks = null, lastMe = null;
  var TOTAL_MAX = 100;
  function render(ranks, me, count) {
    var body = document.getElementById('rpBody');
    if (!body) return;
    document.getElementById('rpCnt').textContent = (count || ranks.length) + ' 人';
    if (!ranks.length) { body.innerHTML = '<div class="rpEmpty">还没有同学提交成绩</div>'; return; }
    var meTotal = me ? fmt(me.total) : 0;
    var html = '';
    var max = 12;
    for (var i = 0; i < Math.min(ranks.length, max); i++) {
      var r = ranks[i];
      var isMe = me && r.sid === me.sid;
      var cls = 'rpRow' + (isMe ? ' me' : '') + (r.rank === 1 ? ' top1' : r.rank === 2 ? ' top2' : r.rank === 3 ? ' top3' : '');
      var mark = r.rank === 1 ? '🥇' : r.rank === 2 ? '🥈' : r.rank === 3 ? '🥉' : r.rank;
      html += '<div class="' + cls + '">' +
        '<span class="rk">' + mark + '</span>' +
        '<span class="nm">' + esc(r.name) + (isMe ? ' <span style="color:#1d4ed8">(我)</span>' : '') +
        '<small>学号 ' + esc(r.seat || '—') + '</small></span>' +
        '<span class="sc">' + fmt(r.total) + '<i>/' + TOTAL_MAX + '</i></span></div>';
    }
    body.innerHTML = html;
    var meRank = me ? '—' : '—';
    if (me) {
      for (var k = 0; k < ranks.length; k++) { if (ranks[k].sid === me.sid) { meRank = ranks[k].rank; break; } }
    }
    document.getElementById('rpMeRank').textContent = meRank === '—' ? '未上榜' : (meRank + ' / ' + ranks.length);
    document.getElementById('rpMeScore').textContent = meTotal;
  }

  function tick() {
    if (OFFLINE) return;
    if (!sid) {
      var b = document.getElementById('rpBody');
      if (b) b.innerHTML = '<div class="rpEmpty">请从课堂任务单进入，才能同步排名</div>';
      return;
    }
    fetch('/api/state?sid=' + encodeURIComponent(sid))
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (!d || !d.ok) return;
        lastRanks = d.ranks || [];
        if (d.config && d.config.totalMax) TOTAL_MAX = d.config.totalMax;
        lastMe = d.me;
        render(lastRanks, lastMe, d.count);
      })
      .catch(function () { });
  }

  function start() {
    // 参考答案要点禁止复制（学生只能看、对照自查）
    document.addEventListener('copy', function (e) {
      var sel = window.getSelection();
      var n = sel && sel.anchorNode;
      var el = n && (n.nodeType === 1 ? n : n.parentElement);
      if (el && el.closest && el.closest('.reference')) {
        e.preventDefault();
        e.clipboardData && e.clipboardData.setData('text/plain', '');
        if (typeof showToast === 'function') showToast('参考答案不能复制，请用自己的话写');
        else if (typeof window.toast === 'function') window.toast('参考答案不能复制');
      }
    });
    document.addEventListener('cut', function (e) {
      var sel = window.getSelection();
      var n = sel && sel.anchorNode;
      var el = n && (n.nodeType === 1 ? n : n.parentElement);
      if (el && el.closest && el.closest('.reference')) e.preventDefault();
    });
    document.addEventListener('contextmenu', function (e) {
      var el = e.target && e.target.closest && e.target.closest('.reference');
      if (el) e.preventDefault();
    });

    // 脱离任务单单独打开（离线演示用）且没有 sid 时，不显示排行榜
    var inShell = false;
    try { inShell = window.parent && window.parent !== window; } catch (e) { inShell = false; }
    if (!sid && !inShell) return;
    // 第 1 关：把计时器搬到标题行，省出一整块高度
    if (page === 'lv1') {
      var head = document.querySelector('.header');
      var timer = document.getElementById('timerContainer');
      var bar = head && head.querySelector('.rule-bar');
      if (head && timer) { if (bar) head.insertBefore(timer, bar); else head.appendChild(timer); }
      // 备份框里有真实数据时靠左显示，空的时候居中
      ['usbStorage', 'cloudStorage'].forEach(function (id) {
        var box = document.getElementById(id);
        if (!box) return;
        var sync = function () {
          var t = (box.textContent || '').trim();
          box.classList.toggle('hasData', t && t.indexOf('暂无备份数据') < 0);
        };
        new MutationObserver(sync).observe(box, { childList: true, characterData: true, subtree: true });
        sync();
      });
      // 完成本关后进入“成绩单”视图：收起目标文本和规则行，让成绩单更干净
      var fin = document.getElementById('finalResult');
      if (fin) {
        var syncFin = function () { document.body.classList.toggle('l1Done', !fin.classList.contains('hidden')); };
        new MutationObserver(syncFin).observe(fin, { attributes: true, attributeFilter: ['class'] });
        syncFin();
      }
    }
    build();
    tick();
    setInterval(tick, 4000);
    // 本关提交成绩后，父页面会发 l1:done 等消息，这里立刻刷新一次
    window.addEventListener('message', function (e) {
      var t = e.data && e.data.type;
      if (t && /done|next|home/.test(t)) setTimeout(tick, 400);
    });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();

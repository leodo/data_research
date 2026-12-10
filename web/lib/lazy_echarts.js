/* ECharts 懒加载（W6 Phase C）：首屏不再阻塞约 1MB 的 echarts.min.js。
 *
 * 用法：确实需要图表时再 `WB.lazyECharts.ensure().then(function(ec){ ... })`。
 * - 页面已同步加载过 echarts（window.echarts 存在）时直接 resolve，不重复注入；
 * - 并发/重复调用共享同一个 Promise，只注入一次；
 * - 首选 ../vendor/echarts.min.js；失败回退绝对路径 /vendor/echarts.min.js；
 *   解析期（document.readyState === "loading"）再回退 document.write 同步插标签，
 *   仍失败则 reject —— 调用方负责给用户可读提示，页面数值/表格不受影响；
 * - 失败后重置 Promise，允许下次调用或刷新后重试。
 *
 * 仅 mood.html / sector.html 引用；其余页面保持原阻塞式 <script>。
 */
(function (root) {
  "use strict";
  if (!root || !root.document) return;
  root.WB = root.WB || {};

  var PRIMARY = "../vendor/echarts.min.js";
  var FALLBACK = "/vendor/echarts.min.js";
  var loading = null;   // 进行中的 Promise（并发调用共享；失败/成功后重置）

  function isReady() {
    return !!(root.echarts && root.echarts.init);
  }

  // 动态插入 <script> 并等 onload/onerror；动态脚本默认 async，不阻塞解析。
  function inject(src, tag) {
    return new Promise(function (resolve, reject) {
      var s = root.document.createElement("script");
      s.src = src;
      s.async = true;
      s.setAttribute("data-wb-lazy-echarts", tag || "1");
      s.onload = function () {
        if (isReady()) resolve(root.echarts);
        else reject(new Error("脚本已加载但未挂载 window.echarts：" + src));
      };
      s.onerror = function () { reject(new Error("图表脚本加载失败：" + src)); };
      (root.document.head || root.document.documentElement).appendChild(s);
    });
  }

  // 最后一级回退：仅在解析期可用（解析结束后 document.write 会清空文档，禁止使用）。
  function syncFallback() {
    var doc = root.document;
    if (doc.readyState !== "loading") return false;
    try {
      doc.write('<script src="' + FALLBACK + '"><\/script>');
      return true;
    } catch (e) {
      return false;
    }
  }

  // 同步回退标签没有 onload 回调可用，轮询 window.echarts 直到就绪或超时。
  function waitReady(ms) {
    return new Promise(function (resolve, reject) {
      var deadline = Date.now() + ms;
      (function poll() {
        if (isReady()) { resolve(root.echarts); return; }
        if (Date.now() >= deadline) {
          reject(new Error("同步回退后图表仍不可用：" + FALLBACK));
          return;
        }
        setTimeout(poll, 100);
      })();
    });
  }

  function load() {
    return inject(PRIMARY, "primary").catch(function () {
      return inject(FALLBACK, "fallback").catch(function () {
        if (syncFallback()) return waitReady(4000);
        throw new Error("ECharts 加载失败（已尝试 " + PRIMARY + " 与 " + FALLBACK + "）");
      });
    });
  }

  function ensure() {
    if (isReady()) return Promise.resolve(root.echarts);
    if (loading) return loading;
    loading = load().then(function (ec) {
      loading = null;   // 成功：后续 ensure() 直接命中 isReady()
      return ec;
    }, function (err) {
      loading = null;   // 失败：允许重试（刷新或网络恢复后）
      throw err;
    });
    return loading;
  }

  // 统一错误文案（调用方负责 HTML 转义后再展示）。
  function message(err) {
    if (!err) return "未知错误";
    return String(err.message || err);
  }

  root.WB.lazyECharts = {
    ensure: ensure,
    isReady: isReady,
    message: message,
    src: PRIMARY
  };
})(typeof window !== "undefined" ? window : null);

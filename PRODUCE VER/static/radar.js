/* 北化第二课堂雷达 —— 页面逻辑（纯 JS，无构建工具） */
"use strict";

const state = {
  lastAlertId: 0,
  filters: { source: "", kind: "", dimension: "" },
};

function el(id) { return document.getElementById(id); }

async function getJSON(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error("HTTP " + response.status);
  return response.json();
}

function esc(value) {
  const div = document.createElement("div");
  div.textContent = value == null ? "" : String(value);
  return div.innerHTML;
}

function renderStatus(payload) {
  const box = el("status-cards");
  if (!payload.sources || !payload.sources.length) {
    box.innerHTML = '<p class="hint">暂无来源配置</p>';
    return;
  }
  box.innerHTML = payload.sources.map((s) => {
    let cls = "state ok";
    if (s.state === "来源异常" || s.state === "同步失败" || s.state === "等待API密钥") cls = "state bad";
    else if (s.state === "等待首次同步") cls = "state warn";
    return `<div class="card">
      <div class="name">${esc(s.name)}</div>
      <div class="${cls}">${esc(s.state)}</div>
      <div class="meta">${esc(s.article_count)} 篇${s.alert_enabled ? "" : " · 延迟对照"}</div>
    </div>`;
  }).join("");
}

function kindTag(a) {
  const map = {
    "活动候选": "kind-activity",
    "新闻/结果": "kind-news",
    "普通文章": "kind-normal",
    "待复核": "kind-review",
  };
  return `<span class="tag ${map[a.article_kind] || ""}">${esc(a.article_kind)}</span>`;
}

function urgencyTag(a) {
  if (a.urgency === "高") return '<span class="tag urgency-high">高紧迫</span>';
  if (a.urgency === "中") return '<span class="tag urgency-mid">中</span>';
  return "";
}

function renderArticles(articles) {
  const box = el("articles");
  if (!articles.length) {
    box.innerHTML = '<p class="hint">暂无文章</p>';
    return;
  }
  box.innerHTML = articles.map((a) => {
    const time = a.published_at || a.discovered_at || "";
    const dims = (a.dimensions || []).join("、");
    const tags = [
      kindTag(a),
      urgencyTag(a),
      a.urgency === "高" ? "" : "",
      a.source_verification === "unverified" ? '<span class="tag unverified">未核验</span>' : "",
      a.source_verification === "conflict" ? '<span class="tag unverified">来源冲突</span>' : "",
      dims ? `<span class="tag">五育：${esc(dims)}</span>` : "",
      a.second_class_relevance ? `<span class="tag">相关：${esc(a.second_class_relevance)}</span>` : "",
    ].filter(Boolean).join(" ");
    const signup = a.signup_url
      ? ` · <a href="${esc(a.signup_url)}" rel="noopener" target="_blank">报名链接</a>`
      : "";
    return `<div class="article">
      <div class="row1">
        <h3><a href="${esc(a.url)}" rel="noopener" target="_blank">${esc(a.title)}</a></h3>
        ${tags}
      </div>
      <div class="meta">${esc(a.source_name)} · ${esc(time)}${signup}</div>
      ${a.classification_reason ? `<div class="reason">规则：${esc(a.classification_reason)}</div>` : ""}
    </div>`;
  }).join("");
}

async function loadStatus() {
  try {
    const payload = await getJSON("/api/status");
    renderStatus(payload);
  } catch (_err) { /* 状态卡失败不打断列表 */ }
}

async function loadArticles() {
  const params = new URLSearchParams();
  if (state.filters.source) params.set("source", state.filters.source);
  if (state.filters.kind) params.set("kind", state.filters.kind);
  if (state.filters.dimension) params.set("dimension", state.filters.dimension);
  const query = params.toString();
  try {
    const payload = await getJSON("/api/articles" + (query ? "?" + query : ""));
    renderArticles(payload.articles || []);
  } catch (_err) {
    el("articles").innerHTML = '<p class="hint">加载失败</p>';
  }
}

function notify(title) {
  if (!("Notification" in window)) return;
  if (Notification.permission === "granted") {
    new Notification(title);
  } else if (Notification.permission !== "denied") {
    Notification.requestPermission();
  }
}

async function pollAlerts() {
  try {
    const payload = await getJSON("/api/alerts?after_id=" + state.lastAlertId);
    const alerts = payload.alerts || [];
    if (alerts.length) {
      const first = alerts[0];
      notify("新活动提醒：" + first.title);
      beep();
    }
    state.lastAlertId = payload.last_id || 0;
  } catch (_err) { /* 轮询失败静默，下轮重试 */ }
}

function beep() {
  try {
    const AudioContext = window.AudioContext || window.webkitAudioContext;
    const ctx = new AudioContext();
    const oscillator = ctx.createOscillator();
    const gain = ctx.createGain();
    oscillator.connect(gain);
    gain.connect(ctx.destination);
    oscillator.frequency.value = 880;
    oscillator.start();
    gain.gain.setValueAtTime(0.15, ctx.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.4);
    oscillator.stop(ctx.currentTime + 0.4);
  } catch (_err) { /* 无声环境忽略 */ }
}

async function refreshNow() {
  const button = el("refresh-btn");
  const token = el("admin-token").value.trim();
  button.disabled = true;
  try {
    const response = await fetch("/api/refresh", {
      method: "POST",
      headers: {
        "Authorization": "Bearer " + token,
        "X-CSRF-Token": token,
      },
    });
    if (response.status === 202) {
      window.setTimeout(loadArticles, 4000);
      window.setTimeout(loadStatus, 4000);
    } else if (response.status === 401 || response.status === 403) {
      alert("管理令牌无效或未配置");
    } else if (response.status === 429) {
      alert("刷新过于频繁，请稍候");
    }
  } catch (_err) {
    alert("刷新请求失败");
  } finally {
    button.disabled = false;
  }
}

async function createPairingCode() {
  const button = el("pair-btn");
  const token = el("admin-token").value.trim();
  button.disabled = true;
  try {
    const response = await fetch("/api/admin/pairing-codes", {
      method: "POST",
      headers: {
        "Authorization": "Bearer " + token,
        "X-CSRF-Token": token,
      },
    });
    if (response.status === 201) {
      const payload = await response.json();
      el("pairing-result").textContent =
        "一次性配对码：" + payload.pairing_code + "（10分钟内使用，仅显示一次）";
    } else if (response.status === 401 || response.status === 403) {
      alert("管理令牌无效或未配置");
    } else {
      alert("配对码生成失败");
    }
  } catch (_err) {
    alert("配对码生成请求失败");
  } finally {
    button.disabled = false;
  }
}

function bindEvents() {
  const tokenInput = el("admin-token");
  el("refresh-btn").addEventListener("click", refreshNow);
  el("pair-btn").addEventListener("click", createPairingCode);

  const sourceSelect = el("filter-source");
  const kindSelect = el("filter-kind");
  const dimensionSelect = el("filter-dimension");
  for (const select of [sourceSelect, kindSelect, dimensionSelect]) {
    select.addEventListener("change", () => {
      state.filters.source = sourceSelect.value;
      state.filters.kind = kindSelect.value;
      state.filters.dimension = dimensionSelect.value;
      loadArticles();
    });
  }
}

async function bootstrap() {
  bindEvents();
  loadStatus();
  loadArticles();
  pollAlerts();
  window.setInterval(pollAlerts, 5000);
  window.setInterval(loadStatus, 30000);
  window.setInterval(loadArticles, 30000);
}

document.addEventListener("DOMContentLoaded", bootstrap);

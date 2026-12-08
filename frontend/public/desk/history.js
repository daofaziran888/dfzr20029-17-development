/**
 * 研判台「按反馈号定位旧件」+ 可独立点收的历史材料视图。
 * 仅在提交旧号查询时发起单行材料请求；日常进入页面只加载近期 50 条。
 */
import {
  HistoryConflictError,
  HistoryNotFoundError,
  ServiceUnansweredError,
  fetchMaterial,
  makeRequestId,
  receivePackage,
  signBack,
  updateSupplement,
} from "./history-api.js";

const LABELS = ["正面", "负面", "中性"];
const ctx = { no: "", material: null };

const $ = (id) => document.getElementById(id);

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
}

function scoreText(score) {
  if (score === null || score === undefined || Number.isNaN(Number(score))) return "—";
  const num = Number(score);
  return `${num.toFixed(4)}（${Math.round(num * 100)}%）`;
}

function statusClass(status) {
  const text = String(status || "");
  if (/已撤回|已失效|失败|错误/.test(text)) return "hm-badge danger";
  if (/已签|已确认|已签回|已补件|已完成|有效|档案留存|通过/.test(text)) return "hm-badge ok";
  if (/待|未|逾期|到期/.test(text)) return "hm-badge warn";
  return "hm-badge";
}

function qualChip(qual) {
  if (!qual || !qual.qual_key) return "";
  const verified = qual.check?.verified;
  const cls = verified ? "hm-qual ok" : "hm-qual warn";
  const text = `资格核验：${esc(qual.status || "—")}${verified ? "·已回来源核验" : "·未通过来源核验"}`;
  return `<span class="${cls}" title="${esc(qual.detail || "")}">${text}</span>`;
}

function setStatus(message, kind = "") {
  const node = $("history-status");
  if (!node) return;
  node.textContent = message;
  node.className = `history-status ${kind}`.trim();
}

function setQueryBusy(busy) {
  const btn = document.querySelector('[data-testid="history-query"]');
  const input = $("history-no");
  if (btn) { btn.disabled = busy; btn.textContent = busy ? "定位中…" : "按号定位"; }
  if (input) input.disabled = busy;
  const retry = $("history-retry");
  if (retry) retry.disabled = busy;
}

function renderLookupError(kind, no, message) {
  if (kind === "not-found") {
    return `
      <div class="hm-error-card not-found" data-testid="history-error-not-found" role="alert">
        <h3>查无记录</h3>
        <p>编号 <code>${esc(no)}</code> 在历史台账中没有对应反馈（服务返回 404 FEEDBACK_NOT_FOUND）。</p>
        <p class="hm-muted">这表示服务已明确答复「没有这笔」，不是网络中断。请核对编号（可试纯数字 id，如 1）。</p>
        <button type="button" class="secondary" data-action="retry-lookup" data-testid="history-retry-card">重新查询同一编号</button>
      </div>`;
  }
  if (kind === "unanswered") {
    return `
      <div class="hm-error-card unanswered" data-testid="history-error-unanswered" role="alert">
        <h3>服务尚未答复</h3>
        <p>编号 <code>${esc(no)}</code> 的查询中断或请求未送达（网络错误 / 超时 / 连接被中断）。</p>
        <p class="hm-muted">这与「查无记录」不同：服务还没有给出结论。重试仍只读取这一笔，不会顺次下载历史页。</p>
        <button type="button" class="secondary" data-action="retry-lookup" data-testid="history-retry-card">重试同一编号</button>
      </div>`;
  }
  return `
    <div class="hm-error-card" role="alert">
      <h3>查询失败</h3><p>${esc(message)}</p>
      <button type="button" class="secondary" data-action="retry-lookup">重试同一编号</button>
    </div>`;
}

function renderOriginal(m) {
  const o = m.original;
  const currentLabel = o.reviewed || o.original_label || "—";
  return `
  <article class="hm-card hm-original" data-testid="history-original">
    <div class="hm-card-head">
      <h3>① 旧号原件档案</h3>
      <span class="${m.window.in_recent_window ? "hm-badge warn" : "hm-badge ok"}" data-testid="window-badge">
        ${m.window.in_recent_window ? "在近期 50 条窗口内" : "已落在近期窗口外 · 仅按号可取"}
      </span>
    </div>
    <dl class="hm-grid">
      <div><dt>反馈号（旧编号）</dt><dd data-testid="orig-no"><code>${esc(o.feedback_no)}</code></dd></div>
      <div><dt>行内 id（兼容数字编号）</dt><dd>${esc(o.id)}</dd></div>
      <div><dt>模型版本</dt><dd data-testid="orig-model">${esc(o.model_version || "—")}</dd></div>
      <div><dt>原始研判时间</dt><dd>${esc(o.predicted_at || "—")}</dd></div>
      <div><dt>原分数（模型相似度/置信分）</dt><dd data-testid="orig-score"><strong>${scoreText(o.score)}</strong></dd></div>
      <div><dt>模型原始预测</dt><dd>${esc(o.suggested || "证据不足弃权")}</dd></div>
      <div><dt>原复核标签</dt><dd data-testid="orig-label"><span class="hm-label-tag">${esc(o.original_label || "—")}</span>${o.original_reviewer ? ` · ${esc(o.original_reviewer)}` : ""}</dd></div>
      <div><dt>当前签回标签</dt><dd data-testid="orig-current-label">${esc(currentLabel)}${o.signed_material_no ? ` <span class="hm-badge ok">${esc(o.signed_material_no)}</span>` : ""}</dd></div>
    </dl>
    <blockquote class="hm-text" data-testid="orig-text">${esc(o.text)}</blockquote>
    <p class="hm-muted">档案指纹 <code>${esc(o.identity.text_sha256.slice(0, 16))}…</code> · 定位方式：${esc(o.identity.resolved_by)} · 档案完整。
      本卡片展示的是旧号 <code>${esc(o.feedback_no)}</code> 自己的原文本、原分数与原复核标签。</p>
  </article>`;
}

function renderEvidence(m) {
  const items = m.evidence.map((e) => {
    const basis = e.usable_as_basis ? "" : `<span class="hm-badge danger">不可作为当时依据</span>`;
    return `
    <article class="hm-evidence" data-testid="evidence-item" data-evidence="${esc(e.evidence_no)}">
      <div class="hm-ev-head">
        <span class="hm-seq">证据 ${e.seq}</span>
        <code>${esc(e.evidence_no)}</code>
        <span class="hm-kind">${esc(e.title.split("（")[0])}</span>
        <span class="${statusClass(e.status)}" data-testid="evidence-status">${esc(e.status)}</span>
        ${basis}
      </div>
      <p class="hm-ev-title">${esc(e.title)}</p>
      <blockquote class="hm-text compact">${esc(e.text || "—")}</blockquote>
      <div class="hm-meta">
        <span>分数/相似度：<strong>${scoreText(e.score)}</strong></span>
        <span>判定：${esc(e.label || "—")}</span>
        <span>来源/持有：${esc(e.holder_post || "—")}</span>
        <span>签署：${esc(e.signer || "—")}${e.signed_at ? ` · ${esc(e.signed_at)}` : ""}</span>
        <span>引用号：<code>${esc(e.ref_no || "—")}</code></span>
        ${qualChip(e.qualification)}
      </div>
    </article>`;
  }).join("");
  return `
  <section class="hm-card" data-testid="evidence-list">
    <div class="hm-card-head"><h3>② 本轮实际用到的证据（按反馈号归集）</h3>
      <span class="hm-muted">按原始研判命中次序排列，含模型实跑的近邻分数</span></div>
    ${items || '<p class="hm-muted">暂无证据记录。</p>'}
  </section>`;
}

function renderWithdrawn(m) {
  const items = m.withdrawn_summaries.map((s) => `
    <article class="hm-withdrawn" data-testid="withdrawn-item">
      <div class="hm-ev-head">
        <code>${esc(s.summary_no)}</code>
        <span class="${statusClass(s.status)}">${esc(s.status)}</span>
        <span class="hm-badge danger">已撤回摘要</span>
      </div>
      <p><strong>${esc(s.title)}</strong></p>
      <blockquote class="hm-text compact">${esc(s.text)}</blockquote>
      <div class="hm-meta">
        <span>标签：${esc(s.label)}</span>
        <span>持有岗：${esc(s.holder_post)} · ${esc(s.signer)}</span>
        <span>签署时间：${esc(s.signed_at)}</span>
        <span>撤回时间：${esc(s.withdrawn_at || "—")}</span>
      </div>
      <p class="hm-withdraw-reason">撤回原因：${esc(s.withdraw_reason || "—")}</p>
      <div class="hm-meta">${qualChip(s.qualification)}
        <span class="hm-muted">历史签署副本保留在复查端档案，但不得补作旧号当时依据，也不得据此入训。</span>
      </div>
    </article>`).join("");
  return `
  <section class="hm-card" data-testid="withdrawn-list">
    <div class="hm-card-head"><h3>③ 已经撤回的摘要</h3>
      <span class="hm-muted">来源端撤回样本后，在线摘要停用；与仍合法有效的签署证据分开列示</span></div>
    ${items || '<p class="hm-muted">本号没有已撤回摘要。</p>'}
  </section>`;
}

function renderNeighbors(m) {
  const items = m.same_text_neighbors.map((n) => `
    <article class="hm-neighbor" data-testid="neighbor-item">
      <div class="hm-ev-head">
        <code>${esc(n.feedback_no)}</code>
        <span class="hm-badge">同文近邻</span>
        <span class="hm-badge warn" data-testid="neighbor-readonly">只读</span>
        <span>${esc(n.predicted_at || "")}</span>
        <span>${esc(n.model_version || "")}</span>
      </div>
      <blockquote class="hm-text compact">${esc(n.text)}</blockquote>
      <div class="hm-meta">
        <span>分数：${scoreText(n.score)}</span>
        <span>模型预测：${esc(n.suggested || "弃权")}</span>
        <span>复核标签：${esc(n.reviewed || "未复核")}</span>
      </div>
      <p class="hm-muted">${esc(n.readonly_reason)}</p>
    </article>`).join("");
  return `
  <section class="hm-card" data-testid="neighbor-list">
    <div class="hm-card-head"><h3>④ 同文近邻（只读对照）</h3>
      <span class="hm-muted">同文新记录有自己的编号，不能冒用旧号保存或被旧号流程改标签</span></div>
    ${items || '<p class="hm-muted">没有同文近邻。</p>'}
  </section>`;
}

function renderActions(m) {
  const defaultLabel = m.original.original_label || m.original.reviewed || "负面";
  const options = LABELS.map((t) => `<option value="${t}"${t === defaultLabel ? " selected" : ""}>${t}</option>`).join("");
  const ledger = m.sign_materials[0];

  const cards = m.actions.map((a) => {
    let actionArea = "";
    if (a.action_key === "signback") {
      const closed = !!ledger && ledger.channel === "desk";
      actionArea = `
        <form class="hm-sign-form" data-sign-form data-request-id="${makeRequestId("SIGN")}" data-testid="sign-form">
          <div class="hm-form-row">
            <label>签回标签
              <select data-testid="sign-label" name="label" ${closed ? "disabled" : ""}>${options}</select>
            </label>
            <label>经办人 / 岗位
              <input data-testid="sign-operator" name="operator" value="陈默" ${closed ? "disabled" : ""} />
            </label>
          </div>
          <label>交回意见
            <textarea data-testid="sign-opinion" name="opinion" rows="3" ${closed ? "disabled" : ""}
              placeholder="按原号核对原件与证据后填写签回意见">按原号 ${esc(m.feedback_no)} 核对原文本、原分数与原复核标签，依据本轮仍合法有效的证据，确认「${esc(defaultLabel)}」并交回意见：原件研判结论成立，同意签回入训并同步复核清单。</textarea>
          </label>
          <div class="controls">
            <button class="btn primary" type="submit" data-testid="sign-submit" ${closed ? "disabled" : ""}>${closed ? "已签回（材料 " + esc(ledger.material_no) + "）" : "交回签回意见"}</button>
            <span class="hm-muted">渠道：研判台 · 按反馈号精确写回原件行</span>
          </div>
        </form>`;
    } else if (a.action_key === "offline_sign") {
      const offlineDone = ledger && ledger.channel === "offline";
      actionArea = `
        <div class="controls">
          <button type="button" class="btn" data-action="offline-sign" data-testid="offline-sign"
            ${offlineDone ? "disabled" : ""}>
            ${offlineDone ? `离线端已交回 ${esc(ledger.material_no)}` : "以离线复查岗名义交回 SUM-20261121-01"}
          </button>
          <span class="hm-muted">复查端可凭已签摘要恢复；同一旧号只有一个可入训材料槽</span>
        </div>`;
    } else if (a.action_key === "supplement") {
      const supp = m.supplements.find((s) => s.supplement_no === a.ref_no);
      const done = supp && supp.status !== "待补件";
      actionArea = `
        <div class="controls">
          <button type="button" class="btn secondary" data-action="supplement-done" data-testid="supplement-advance"
            ${done ? "disabled" : ""}>${done ? `补件已登记（${esc(supp.status)}）` : "登记补件已交回信源核验岗"}</button>
          <span class="hm-muted">补件资格须回到相应来源核验</span>
        </div>`;
    }

    return `
    <article class="hm-action" data-testid="action-item" data-action-no="${esc(a.action_no)}">
      <div class="hm-ev-head">
        <span class="hm-order">次序 ${a.seq}</span>
        <h4>${esc(a.title)}</h4>
      </div>
      <div class="hm-meta">
        <span>记录号：<code>${esc(a.ref_no)}</code></span>
        <span>责任岗：${esc(a.post)} · ${esc(a.owner)}</span>
        <span class="${statusClass(a.live_status)}" data-testid="action-live-status">${esc(a.live_status)}</span>
        ${qualChip(a.qualification)}
      </div>
      <p class="hm-muted">${esc(a.detail)}</p>
      ${actionArea}
    </article>`;
  }).join("");

  return `
  <section class="hm-card" data-testid="action-queue">
    <div class="hm-card-head"><h3>⑤ 可办理记录（依照原始研判次序）</h3>
      <span class="hm-muted">操作资格回到相应来源核验；两端均可恢复，但同一旧号不得签出两份可入训材料</span></div>
    ${cards}
  </section>`;
}

function renderRecovery(m) {
  const traces = (m.next_usage?.traces || []).map((t) => `
    <article class="hm-trace" data-testid="usage-trace">
      <div class="hm-ev-head">
        <code>${esc(t.trace_no)}</code>
        <span class="hm-badge ok">${esc(t.event === "next_model_use" ? "下一次模型调用" : t.event)}</span>
        <span>${esc(t.predicted_at)}</span>
        <span>${esc(t.model_version)}</span>
      </div>
      <p>输入来自新记录 <code>${esc(t.input_ref)}</code>（与旧号同文）；模型实际采用意见：
        <strong data-testid="trace-used-no">${esc(t.used_feedback_no)}</strong>
        的原复核标签「${esc(t.label)}」，命中原文相似度 ${scoreText(t.similarity)}。</p>
      <p class="hm-muted">${esc(t.note)}</p>
    </article>`).join("");

  const live = m.next_usage?.live || {};
  const pending = (m.supplements || []).filter((s) => s.status === "待补件");
  const suppCards = (m.supplements || []).map((s) => `
    <article class="hm-supplement ${s.status === "待补件" ? "pending" : ""}" data-testid="supplement-item">
      <div class="hm-ev-head">
        <code>${esc(s.supplement_no)}</code>
        <span class="${statusClass(s.status)}" data-testid="supplement-status">${esc(s.status)}</span>
      </div>
      <p><strong>${esc(s.title)}</strong></p>
      <p>未完成补件所在岗：<strong data-testid="pending-supplement-post">${esc(s.post)}（${esc(s.owner)}）</strong></p>
      <p class="hm-muted">${esc(s.note || "")}</p>
    </article>`).join("");

  return `
  <section class="hm-card" data-testid="recovery-trace">
    <div class="hm-card-head"><h3>⑥ 恢复核查：下一次模型用了哪份意见 · 补件在哪个岗</h3></div>
    <div data-testid="next-usage">
      <h4>已留痕的下一次调用</h4>
      ${traces || '<p class="hm-muted">暂无调用留痕。</p>'}
      <h4>按当前签回状态实时复算</h4>
      <p class="hm-live">当前语料下对旧号原文再分类：采用标签 <strong data-testid="live-used-label">${esc(live.used_label || "弃权")}</strong>，
        分数 ${scoreText(live.score)}，实际命中 <code data-testid="live-matched-no">${esc(live.matched_feedback_no || "—")}</code>
        的文本「${esc((live.matched_text || "").slice(0, 40))}…」。</p>
    </div>
    <div data-testid="pending-supplement">
      <h4>未完成的补件</h4>
      ${pending.length ? "" : '<p class="hm-muted">没有待补件。</p>'}
      ${suppCards}
    </div>
  </section>`;
}

function renderReceiptBar(m) {
  if (m.receipt) {
    return `<span class="hm-badge ok" data-testid="receipt-state">
      已点收：${esc(m.receipt.receiver)}（${esc(m.receipt.post)}）于 ${esc(m.receipt.received_at)} 点收 ${m.receipt.item_count} 项
    </span>`;
  }
  return `<button type="button" class="btn primary" data-action="receive" data-testid="receive-package">独立点收这份历史材料</button>`;
}

function renderMaterial(m) {
  ctx.material = m;
  return `
  <div id="hm-banner" data-testid="hm-banner" aria-live="polite"></div>
  <div class="hm-manifest-head">
    <div>
      <h3 data-testid="hm-title">旧号历史材料点收单 · <code>${esc(m.feedback_no)}</code></h3>
      <p class="hm-muted">生成时间 ${esc(m.generated_at)} · 材料版本 ${esc(m.seed_version)} · 指纹 <code>${esc(m.manifest_hash.slice(0, 12))}…</code></p>
    </div>
    <div class="hm-manifest-actions">
      <a class="btn secondary" data-testid="standalone-view" href="./history.html?no=${encodeURIComponent(m.feedback_no)}" target="_blank" rel="noopener">打开独立材料视图</a>
      ${renderReceiptBar(m)}
    </div>
  </div>
  <p class="hm-scope-note">本视图可独立点收：先按反馈号列出本轮实际用到的证据，再列已撤回摘要，最后按原始研判次序排列可办理记录；所有操作资格均回到对应来源核验。</p>
  ${renderOriginal(m)}
  ${renderEvidence(m)}
  ${renderWithdrawn(m)}
  ${renderNeighbors(m)}
  ${renderActions(m)}
  ${renderRecovery(m)}
  <p class="hm-foot-note">数据口径：近期列表 = <code>/api/triage/recent</code> 按 id 倒序 LIMIT ${m.window.recent_limit}（共 ${m.window.total_feedback} 笔）；
    旧号定位 = <code>/api/history/feedback/{反馈号}/material</code> 单行读取。签回结果同步复核清单模块 <code>task</code>。</p>`;
}

function showBanner(kind, html) {
  const banner = $("hm-banner");
  if (!banner) return;
  banner.className = `hm-banner ${kind}`;
  banner.innerHTML = html;
}

async function refreshWithNotice(noticeKind, noticeHtml) {
  const panel = $("history-panel");
  const m = await fetchMaterial(ctx.no);
  panel.innerHTML = renderMaterial(m);
  if (noticeHtml) showBanner(noticeKind, noticeHtml);
  return m;
}

async function query(rawNo) {
  const input = $("history-no");
  const no = String(rawNo ?? input?.value ?? "").trim();
  if (!no) {
    setStatus("请输入要定位的旧反馈号，例如 FK-20261120-0001 或 1", "error");
    return;
  }
  ctx.no = no;
  if (input) input.value = no;
  const retry = $("history-retry");
  if (retry) retry.hidden = false;
  setStatus(`正在按号读取「${no}」的历史材料（单行查询，不顺次翻取历史页）…`, "loading");
  const panel = $("history-panel");
  panel.hidden = false;
  panel.innerHTML = '<div class="hm-loading" data-testid="history-loading">正在调取旧号档案与历史材料…</div>';
  setQueryBusy(true);
  try {
    const m = await fetchMaterial(no);
    panel.innerHTML = renderMaterial(m);
    setStatus(`已定位 ${m.feedback_no}：原文本、原分数、原复核标签齐备；近期列表仍只显示最近 ${m.window.recent_limit} 条，时间范围不变。`, "ok");
  } catch (err) {
    if (err instanceof HistoryNotFoundError) {
      panel.innerHTML = renderLookupError("not-found", no, err.message);
      setStatus(`查无记录：编号「${no}」服务已明确答复不存在（404），不是服务尚未答复。`, "error");
    } else if (err instanceof ServiceUnansweredError) {
      panel.innerHTML = renderLookupError("unanswered", no, err.message);
      setStatus(`服务尚未答复：编号「${no}」查询中断或无响应；请点击「重试同一编号」。`, "error");
    } else {
      panel.innerHTML = renderLookupError("error", no, err.message);
      setStatus(err.message || "旧号查询失败", "error");
    }
  } finally {
    setQueryBusy(false);
  }
}

async function onSignSubmit(form, event) {
  event.preventDefault();
  const no = ctx.no;
  const data = new FormData(form);
  const payload = {
    label: String(data.get("label") || ""),
    opinion: String(data.get("opinion") || "").trim(),
    operator: String(data.get("operator") || "陈默").trim(),
    post: "研判台",
    channel: "desk",
    request_id: form.dataset.requestId || makeRequestId("SIGN"),
    evidence_refs: ["EV-001", "EV-002"],
  };
  const btn = form.querySelector('[data-testid="sign-submit"]');
  if (btn) { btn.disabled = true; btn.textContent = "签回提交中…"; }
  try {
    const result = await signBack(no, payload);
    await refreshWithNotice("success",
      `✅ ${esc(result.message)}<br>材料号 <code>${esc(result.material.material_no)}</code> · 复核清单 <code>${esc(result.checklist?.任务编号 || "—")}</code> 已回写。`);
    setStatus(`签回成功并已同步复核清单；再次按号查询仍打开同一旧号原件，近期 50 条窗口不变。`, "ok");
  } catch (err) {
    if (err instanceof HistoryConflictError) {
      const mat = err.payload?.material;
      showBanner("error", `⚠️ ${esc(err.message)}${mat ? `<br>已有材料：<code>${esc(mat.material_no)}</code>（${esc(mat.post)}·${esc(mat.operator)}，${esc(mat.signed_at)}）` : ""}`);
      try { await refreshWithNotice(); } catch { /* 保留冲突提示 */ }
    } else if (err instanceof ServiceUnansweredError) {
      showBanner("error", `⛔ 签回请求未送达（服务尚未答复）。请再次点击「交回签回意见」，同一表单请求号不变，服务端按 request_id 幂等处理。`);
      if (btn) { btn.disabled = false; btn.textContent = "交回签回意见"; }
    } else {
      showBanner("error", `签回失败：${esc(err.message)}`);
      if (btn) { btn.disabled = false; btn.textContent = "交回签回意见"; }
    }
  }
}

async function onPanelClick(event) {
  const actionEl = event.target.closest("[data-action]");
  if (!actionEl) return;
  const action = actionEl.dataset.action;
  if (action === "retry-lookup") {
    await query(ctx.no);
    return;
  }
  if (!ctx.no) return;
  if (action === "receive") {
    actionEl.disabled = true;
    try {
      const result = await receivePackage(ctx.no, { receiver: "陈默", post: "研判台" });
      await refreshWithNotice("success", `📦 ${esc(result.message)}`);
    } catch (err) {
      actionEl.disabled = false;
      showBanner("error", `点收失败：${esc(err.message)}`);
    }
    return;
  }
  if (action === "offline-sign") {
    actionEl.disabled = true;
    actionEl.textContent = "离线签回提交中…";
    const m = ctx.material;
    const summary = m?.summaries?.find((s) => s.summary_no === "SUM-20261121-01");
    const payload = {
      label: summary?.label || "负面",
      opinion: `离线复查岗周岚凭当时相近样本已签摘要 ${summary?.summary_no || "SUM-20261121-01"} 交回：${summary?.text || ""} 该摘要签署合法、来源可核验，同意作为旧号当时依据并并入唯一训练材料槽。`,
      operator: "周岚",
      post: "离线复查岗",
      channel: "offline",
      request_id: makeRequestId("OFFLINE"),
      evidence_refs: ["EV-002", "SUM-20261121-01"],
    };
    try {
      const result = await signBack(ctx.no, payload);
      await refreshWithNotice("success",
        `✅ ${esc(result.message)}<br>离线端签出材料 <code>${esc(result.material.material_no)}</code>，复核清单已同步。`);
    } catch (err) {
      if (err instanceof HistoryConflictError) {
        const mat = err.payload?.material;
        await refreshWithNotice("error",
          `🚫 ${esc(err.message)}${mat ? `<br>已存在可入训材料 <code>${esc(mat.material_no)}</code>（${esc(mat.post)}·${esc(mat.operator)}），同一旧号不得签出两份。` : ""}`);
      } else if (err instanceof ServiceUnansweredError) {
        showBanner("error", "离线签回请求未送达（服务尚未答复），请稍后重试。");
        actionEl.disabled = false;
        actionEl.textContent = "以离线复查岗名义交回 SUM-20261121-01";
      } else {
        showBanner("error", `离线签回失败：${esc(err.message)}`);
        actionEl.disabled = false;
        actionEl.textContent = "以离线复查岗名义交回 SUM-20261121-01";
      }
    }
    return;
  }
  if (action === "supplement-done") {
    actionEl.disabled = true;
    try {
      const result = await updateSupplement(ctx.no, {
        supplement_no: "SUPP-20261125-01",
        status: "已补件",
        operator: "王芳",
        note: "来源核验单已回传信源核验岗并登记",
      });
      await refreshWithNotice("success", `📎 ${esc(result.message)}`);
    } catch (err) {
      actionEl.disabled = false;
      showBanner("error", `补件登记失败：${esc(err.message)}`);
    }
  }
}

function initHistory() {
  const form = $("history-form");
  if (!form) return;
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    void query();
  });
  $("history-retry")?.addEventListener("click", () => void query(ctx.no));
  const panel = $("history-panel");
  panel.addEventListener("click", (event) => void onPanelClick(event));
  panel.addEventListener("submit", (event) => {
    const signForm = event.target.closest?.("form[data-sign-form]");
    if (signForm) void onSignSubmit(signForm, event);
  });

  if (document.body.dataset.page === "standalone") {
    const no = new URLSearchParams(location.search).get("no");
    if (no) {
      $("history-no").value = no;
      void query(no);
    } else {
      setStatus("独立材料视图需要 ?no=反馈号 参数，例如 history.html?no=FK-20261120-0001", "error");
    }
  }
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", initHistory);
} else {
  initHistory();
}

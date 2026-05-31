const PHASES = [
  ["rag_index", "RAG indeksleme"],
  ["agent_01_strategy", "Strateji analizi"],
  ["agent_02_persona", "Persona simülasyonu"],
  ["agent_03_coding", "Kod & sunum"],
  ["agent_04_vision", "Görsel denetim"],
  ["agent_05_copywriter", "Türkçe rapor"],
  ["agent_06_jury", "Jüri savunması"],
  ["complete", "Tamamlandı"],
];

const TEMPLATES = {
  hackathon: `GÖREV: Bankacılık vaka yarışması — dijital inovasyon platformu tasarla.
DEĞERLENDİRME: Strateji 25p, UX 20p, Teknik 20p, Düzenleyici 15p, Sunum 10p, Finansal 10p
TESLİMAT: 16 slayt PPTX, 8000+ kelime Türkçe rapor, jüri savunması
KISIT: MVP 6 ay, bütçe 5M TL, cloud-native
SEGMENTLER: Emekli (60+), Z kuşağı, KOBİ esnaf`,

  corporate: `GÖREV: Q3 performans verilerini analiz et ve yönetim kuruluna sunum hazırla.
TESLİMAT: Executive summary (3000+ kelime), 12 slaytlık sunum, Python analiz kodu
MARKA: #003366, #0066CC, #00A651
VERİ: Ekte CSV dosyası yüklenecek`,
};

let activeJobId = null;
let pollTimer = null;
let eventSource = null;
let selectedFiles = [];
let config = {};
let storedPassword = sessionStorage.getItem("factory_password") || "";

function authHeaders(extra = {}) {
  const h = { ...extra };
  if (storedPassword) h["X-Factory-Password"] = storedPassword;
  return h;
}

async function api(path, options = {}) {
  const opts = { ...options, headers: authHeaders(options.headers || {}) };
  const resp = await fetch(path, opts);
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: resp.statusText }));
    throw new Error(err.detail || "API hatası");
  }
  return resp.json();
}

function showAlert(msg, type = "error") {
  const el = document.getElementById("form-alert");
  el.textContent = msg;
  el.className = `alert alert-${type}`;
  el.classList.remove("hidden");
  setTimeout(() => el.classList.add("hidden"), 6000);
}

function applyTemplate(type) {
  document.getElementById("workflow-type").value = type;
  document.getElementById("job-brief").value = TEMPLATES[type] || "";
}

function renderMarkdown(text) {
  if (!text || typeof marked === "undefined") return escapeHtml(text || "");
  const raw = marked.parse(text, { breaks: true });
  return typeof DOMPurify !== "undefined" ? DOMPurify.sanitize(raw) : raw;
}

function renderQualitySummary(job) {
  const el = document.getElementById("quality-summary");
  const gates = job.quality_gates || {};
  const items = [];

  const vision = gates.vision || {};
  if (vision.passed === true) items.push({ ok: true, text: `Vision: geçti (${vision.attempts || 1} deneme)` });
  else if (vision.passed === false) items.push({ ok: false, text: "Vision: başarısız" });

  const sc = gates.strategy_critic || {};
  if (sc.skipped) items.push({ ok: true, text: "Strateji critic: atlandı" });
  else if (sc.pass === false) items.push({ ok: false, text: `Strateji critic: ${(sc.issues || []).slice(0, 1).join("") || "revizyon gerekli"}` });
  else if (sc.pass === true) items.push({ ok: true, text: `Strateji critic: geçti (skor ${sc.score ?? "—"})` });

  const rc = gates.report_critic || {};
  if (rc.skipped) items.push({ ok: true, text: "Rapor critic: atlandı" });
  else if (rc.pass === false) items.push({ ok: false, text: "Rapor critic: revizyon gerekli" });
  else if (rc.pass === true) items.push({ ok: true, text: `Rapor critic: geçti (skor ${rc.score ?? "—"})` });

  if (job.search_degraded) items.push({ ok: false, text: "Web araması: düşük kalite modu (degraded)" });
  else items.push({ ok: true, text: "Web araması: normal" });

  if (gates.persona_skipped) items.push({ ok: true, text: "Persona: kurumsal mod — atlandı" });
  if (gates.jury_skipped) items.push({ ok: true, text: "Jüri: kurumsal mod — atlandı" });

  if (!items.length) {
    el.classList.add("hidden");
    return;
  }

  const failed = job.status === "failed" || items.some((i) => !i.ok);
  el.className = `quality-summary${failed ? " fail" : ""}`;
  el.innerHTML = `<h4>Kalite Özeti</h4><ul>${items.map((i) =>
    `<li class="${i.ok ? "ok" : "fail"}">${escapeHtml(i.text)}</li>`).join("")}</ul>` +
    (job.error ? `<p style="margin:0.5rem 0 0;color:var(--danger)">${escapeHtml(job.error)}</p>` : "");
  el.classList.remove("hidden");
}

function showRagBanner(job) {
  const el = document.getElementById("rag-banner");
  const ps = job.phase_status?.rag_index;
  const stats = job.rag_index_stats || {};
  if (ps?.status === "done" || stats.changed_files !== undefined) {
    const msg = ps?.message || (
      `${stats.changed_files || 0} dosya güncellendi, ${stats.new_chunks || 0} yeni parça indekslendi`
    );
    el.textContent = `RAG: ${msg}`;
    el.classList.remove("hidden");
  } else {
    el.classList.add("hidden");
  }
}

function fileLink(jobId, rel) {
  const pw = storedPassword ? `?password=${encodeURIComponent(storedPassword)}` : "";
  return `/api/jobs/${jobId}/files/${rel}${pw}`;
}

async function loadConfig() {
  config = await api("/api/config");
  if (config.auth_required) {
    document.getElementById("password-group").classList.remove("hidden");
    if (storedPassword) document.getElementById("job-password").value = storedPassword;
  }
  document.getElementById("link-langfuse").href = config.public_urls.langfuse;
  document.getElementById("link-dify").href = config.public_urls.dify;
}

async function loadHealth() {
  const data = await api("/api/health");
  const grid = document.getElementById("status-grid");
  const labels = { ollama: "Ollama", dify: "Dify", mcp: "MCP Gateway", langfuse: "Langfuse", qdrant: "Qdrant" };
  grid.innerHTML = Object.entries(data.services)
    .map(([key, val]) => `<div class="status-item ${val.ok ? "ok" : "fail"}">
      <div class="name">${labels[key] || key}</div>
      <div class="state">${val.ok ? "Çevrimiçi" : "Kapalı"}</div></div>`)
    .join("");
  document.getElementById("start-btn").disabled = data.job_running;
}

async function loadJobs() {
  const data = await api("/api/jobs");
  const tbody = document.getElementById("jobs-body");
  if (!data.jobs.length) {
    tbody.innerHTML = '<tr><td colspan="6" style="color:var(--muted)">Henüz görev yok.</td></tr>';
    return;
  }
  const labels = {
    completed: "Tamamlandı", running: "Çalışıyor", failed: "Başarısız",
    queued: "Kuyrukta", cancelled: "İptal", interrupted: "Kesildi",
  };
  tbody.innerHTML = data.jobs.map((job) => `<tr>
    <td><code style="font-size:0.78rem">${job.job_id}</code></td>
    <td>${escapeHtml(job.title)}</td>
    <td>${job.workflow_type === "corporate" ? "Kurumsal" : "Hackathon"}</td>
    <td><span class="badge badge-${job.status}">${labels[job.status] || job.status}</span></td>
    <td>${job.progress_percent || 0}%</td>
    <td>
      <button class="btn btn-ghost btn-sm" onclick="viewJob('${job.job_id}')">İzle</button>
      ${job.status === "completed" ? `<button class="btn btn-accent btn-sm" onclick="downloadJob('${job.job_id}')">İndir</button>` : ""}
    </td></tr>`).join("");
}

function escapeHtml(text) {
  const d = document.createElement("div");
  d.textContent = text;
  return d.innerHTML;
}

function viewJob(jobId) {
  activeJobId = jobId;
  document.getElementById("no-active").classList.add("hidden");
  document.getElementById("active-job").classList.remove("hidden");
  document.getElementById("cancel-btn").classList.remove("hidden");
  document.getElementById("preview-section").classList.add("hidden");
  pollJob();
  startSSE(jobId);
  if (pollTimer) clearInterval(pollTimer);
  pollTimer = setInterval(pollJob, 5000);
}

function startSSE(jobId) {
  if (eventSource) eventSource.close();
  const pw = storedPassword ? `?password=${encodeURIComponent(storedPassword)}` : "";
  eventSource = new EventSource(`/api/jobs/${jobId}/stream${pw}`);
  eventSource.onmessage = (ev) => {
    try {
      const data = JSON.parse(ev.data);
      document.getElementById("progress-fill").style.width = `${data.progress_percent || 0}%`;
      document.getElementById("progress-pct").textContent = `${data.progress_percent || 0}%`;
      if (["completed", "failed", "cancelled", "interrupted"].includes(data.status)) {
        eventSource.close();
        pollJob();
      }
    } catch (e) { /* ignore */ }
  };
}

async function pollJob() {
  if (!activeJobId) return;
  try {
    const job = await api(`/api/jobs/${activeJobId}`);
    const logs = await api(`/api/jobs/${activeJobId}/logs?tail=100`);

    document.getElementById("active-title").textContent = `${job.title} (${job.job_id})`;
    document.getElementById("progress-fill").style.width = `${job.progress_percent || 0}%`;
    document.getElementById("progress-pct").textContent = `${job.progress_percent || 0}%`;
    document.getElementById("progress-phase").textContent =
      job.current_phase ? PHASES.find((p) => p[0] === job.current_phase)?.[1] || job.current_phase : "—";

    document.getElementById("phase-list").innerHTML = PHASES.map(([id, label]) => {
      const ps = job.phase_status?.[id] || { status: "pending" };
      return `<li class="${ps.status}"><span class="dot"></span>${label}</li>`;
    }).join("");

    document.getElementById("log-box").textContent = logs.logs || "Log bekleniyor...";
    showRagBanner(job);
    renderQualitySummary(job);

    const dlBtn = document.getElementById("download-btn");
    const traceLink = document.getElementById("trace-link");
    const cancelBtn = document.getElementById("cancel-btn");

    if (job.status === "completed") {
      dlBtn.classList.remove("hidden");
      cancelBtn.classList.add("hidden");
      if (job.langfuse_trace) { traceLink.href = job.langfuse_trace; traceLink.classList.remove("hidden"); }
      await loadPreview(activeJobId);
      clearInterval(pollTimer);
    } else if (["failed", "cancelled", "interrupted"].includes(job.status)) {
      renderQualitySummary(job);
      showAlert(`Görev: ${job.error || job.status}`, "error");
      cancelBtn.classList.add("hidden");
      clearInterval(pollTimer);
    } else if (job.status === "queued" && job.queue_position) {
      document.getElementById("progress-phase").textContent = `Kuyruk sırası: ${job.queue_position}`;
    }
  } catch (e) { console.error(e); }
}

async function loadPreview(jobId) {
  const preview = await api(`/api/jobs/${jobId}/preview`);
  const section = document.getElementById("preview-section");
  section.classList.remove("hidden");
  const mdEl = document.getElementById("preview-md");
  if (preview.markdown) {
    mdEl.innerHTML = renderMarkdown(preview.markdown.slice(0, 8000));
  } else {
    mdEl.textContent = "Rapor henüz yok.";
  }
  const links = document.getElementById("preview-links");
  links.innerHTML = "";
  if (preview.pptx_url) {
    const pw = storedPassword ? `?password=${encodeURIComponent(storedPassword)}` : "";
    links.innerHTML += `<a class="btn btn-accent btn-sm" href="${preview.pptx_url}${pw}">PPTX İndir</a>`;
  }
  const mdFile = preview.files?.find((f) => f.endsWith(".md"));
  if (mdFile) {
    links.innerHTML += `<a class="btn btn-ghost btn-sm" href="${fileLink(jobId, mdFile)}" target="_blank">MD İndir</a>`;
  }
  const gallery = document.getElementById("preview-gallery");
  gallery.innerHTML = preview.png_urls.map((u) =>
    `<a href="${u}${storedPassword ? `?password=${encodeURIComponent(storedPassword)}` : ""}" target="_blank"><img src="${u}${storedPassword ? `?password=${encodeURIComponent(storedPassword)}` : ""}" alt="slide" style="max-width:180px;border-radius:6px;border:1px solid var(--border)"/></a>`
  ).join("");
}

async function startJob() {
  const title = document.getElementById("job-title").value.trim();
  const brief = document.getElementById("job-brief").value.trim();
  const workflowType = document.getElementById("workflow-type").value;
  const password = document.getElementById("job-password")?.value || "";
  if (password) { storedPassword = password; sessionStorage.setItem("factory_password", password); }

  if (!title || !brief) { showAlert("Başlık ve görev açıklaması zorunludur."); return; }

  const form = new FormData();
  form.append("title", title);
  form.append("brief", brief);
  form.append("workflow_type", workflowType);
  form.append("password", password);
  selectedFiles.forEach((f) => form.append("files", f));

  document.getElementById("start-btn").disabled = true;
  try {
    const result = await api("/api/jobs", { method: "POST", body: form });
    const uploadMsg = savedFiles.length ? ` (${savedFiles.length} dosya yüklendi — RAG'e eklenecek)` : "";
    showAlert(result.message + uploadMsg, "success");
    viewJob(result.job.job_id);
    await loadJobs();
    await loadHealth();
  } catch (e) {
    showAlert(e.message);
    document.getElementById("start-btn").disabled = false;
  }
}

async function cancelActiveJob() {
  if (!activeJobId) return;
  try {
    await api(`/api/jobs/${activeJobId}/cancel`, { method: "POST", headers: authHeaders() });
    showAlert("İptal isteği gönderildi", "success");
    await pollJob();
  } catch (e) { showAlert(e.message); }
}

function downloadJob(jobId) {
  const pw = storedPassword ? `?password=${encodeURIComponent(storedPassword)}` : "";
  window.location.href = `/api/jobs/${jobId}/download${pw}`;
}

function setupFileDrop() {
  const drop = document.getElementById("file-drop");
  const input = document.getElementById("file-input");
  drop.addEventListener("click", () => input.click());
  drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("dragover"); });
  drop.addEventListener("dragleave", () => drop.classList.remove("dragover"));
  drop.addEventListener("drop", (e) => {
    e.preventDefault(); drop.classList.remove("dragover");
    selectedFiles = [...selectedFiles, ...e.dataTransfer.files]; renderFileList();
  });
  input.addEventListener("change", () => { selectedFiles = [...selectedFiles, ...input.files]; renderFileList(); });
}

function renderFileList() {
  const el = document.getElementById("file-list");
  el.textContent = selectedFiles.length ? "Seçilen: " + selectedFiles.map((f) => f.name).join(", ") : "";
}

async function refreshAll() {
  await loadHealth();
  await loadJobs();
  if (activeJobId) await pollJob();
}

document.addEventListener("DOMContentLoaded", async () => {
  setupFileDrop();
  await loadConfig();
  await refreshAll();
  setInterval(loadHealth, 15000);
  setInterval(loadJobs, 10000);
});

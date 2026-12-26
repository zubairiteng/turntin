let selectedJobId = null;
let pollTimer = null;

async function api(url, opts = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || `Request failed (${res.status})`);
  }
  return data;
}

document.getElementById("btn-browse-file").addEventListener("click", async () => {
  try {
    const data = await api("/api/pick-file", { method: "POST" });
    if (data.path) document.getElementById("file_path").value = data.path;
  } catch (err) {
    showFormError(err.message);
  }
});

document.getElementById("btn-browse-folder").addEventListener("click", async () => {
  try {
    const data = await api("/api/pick-folder", { method: "POST" });
    if (data.path) document.getElementById("output_folder").value = data.path;
  } catch (err) {
    showFormError(err.message);
  }
});

function showFormError(msg) {
  const el = document.getElementById("form-error");
  if (!msg) {
    el.classList.add("hidden");
    el.textContent = "";
  } else {
    el.classList.remove("hidden");
    el.textContent = msg;
  }
}

document.getElementById("submit-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  showFormError("");

  const payload = {
    file_path: document.getElementById("file_path").value.trim(),
    first_name: document.getElementById("first_name").value.trim(),
    last_name: document.getElementById("last_name").value.trim(),
    submission_title: document.getElementById("submission_title").value.trim(),
    output_folder: document.getElementById("output_folder").value.trim(),
    cdp_url: document.getElementById("cdp_url").value.trim() || "http://127.0.0.1:9222",
  };

  try {
    const job = await api("/api/jobs", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    selectedJobId = job.job_id;
    renderJob(job);
    await refreshJobsList();
    startPolling();
  } catch (err) {
    showFormError(err.message);
  }
});

async function refreshJobsList() {
  const jobs = await api("/api/jobs");
  const listEl = document.getElementById("jobs-list");
  if (!jobs.length) {
    listEl.innerHTML = '<p class="muted">No runs yet.</p>';
    return;
  }
  if (!selectedJobId) {
    selectedJobId = jobs[0].job_id;
    renderJob(jobs[0]);
  }
  listEl.innerHTML = "";
  for (const j of jobs) {
    const row = document.createElement("div");
    row.className = "job-row" + (j.job_id === selectedJobId ? " active" : "");
    row.innerHTML = `
      <div>
        <strong>${escapeHtml(j.inputs.submission_title)}</strong>
        <div class="muted">${j.submission_id ? "ID: " + escapeHtml(j.submission_id) : "No ID yet"}</div>
      </div>
      <span class="status-pill ${j.status}">${j.status}</span>
    `;
    row.addEventListener("click", () => {
      selectedJobId = j.job_id;
      renderJob(j);
      refreshJobsList();
    });
    listEl.appendChild(row);
  }
}

function renderJob(job) {
  document.getElementById("run-title").textContent = job.inputs.submission_title;
  document.getElementById("run-submission-id").textContent = job.submission_id || "—";
  document.getElementById("run-confirm-ts").textContent = job.confirmation_timestamp || "—";

  const statusEl = document.getElementById("run-status");
  statusEl.textContent = job.status;
  statusEl.className = "status-pill " + job.status;

  // Recovery / Pause banner
  const recBox = document.getElementById("recovery-box");
  const recBtns = document.getElementById("recovery-buttons");
  recBtns.innerHTML = "";

  if (job.error_message || job.status === "WAITING_AI_RECHECK") {
    recBox.classList.remove("hidden");
    document.getElementById("recovery-title").textContent =
      job.status === "WAITING_AI_RECHECK" ? "AI Writing Recheck Scheduled" : "Attention / Recovery";
    document.getElementById("recovery-message").textContent =
      job.error_message ||
      `AI Writing Detection was unavailable. Scheduled recheck at ${job.ai_writing.recheck_at}.`;
    document.getElementById("recovery-action").textContent =
      job.recovery_action || "Wait for the 10-minute recheck or click Recheck AI Now.";

    if (job.status === "PAUSED_LOGIN") {
      recBtns.appendChild(makeActionBtn("Resume After Login", () => triggerResume(job.job_id)));
    } else if (job.status === "WAITING_AI_RECHECK") {
      recBtns.appendChild(makeActionBtn("Recheck AI Now", () => triggerRecheckAI(job.job_id)));
    } else if (
      ["PAUSED_CONFIG_ERROR", "PAUSED_UNCERTAIN", "PAUSED_AMBIGUOUS", "FAILED"].includes(job.status)
    ) {
      recBtns.appendChild(makeActionBtn("Retry / Resume", () => triggerResume(job.job_id)));
    }
  } else {
    recBox.classList.add("hidden");
  }

  // Similarity result (never show missing as 0)
  const simVal = job.similarity.display_value || job.similarity.status_label || "—";
  document.getElementById("sim-value").textContent = simVal;
  document.getElementById("sim-status").textContent = job.similarity.checked_at
    ? `Checked: ${job.similarity.checked_at}`
    : "Waiting for Feedback Studio check";
  document.getElementById("sim-path").textContent = job.similarity.pdf_path || "No PDF saved yet";

  const dlSim = document.getElementById("btn-dl-sim");
  if (job.similarity.pdf_path) {
    dlSim.href = `/api/jobs/${job.job_id}/download/similarity`;
    dlSim.classList.remove("disabled");
  } else {
    dlSim.href = "#";
    dlSim.classList.add("disabled");
  }

  // AI Writing result (never show missing/suppressed as 0)
  const aiVal = job.ai_writing.display_value || job.ai_writing.status_label || "—";
  document.getElementById("ai-value").textContent = aiVal;
  let aiSub = "Not checked yet";
  if (job.ai_writing.recheck_at) {
    aiSub = `Last check: ${job.ai_writing.last_checked_at || "—"} • Recheck at: ${job.ai_writing.recheck_at}`;
  } else if (job.ai_writing.last_checked_at) {
    aiSub = `Last checked: ${job.ai_writing.last_checked_at}`;
  }
  document.getElementById("ai-status").textContent = aiSub;
  document.getElementById("ai-path").textContent = job.ai_writing.pdf_path || "No PDF saved yet";

  const dlAi = document.getElementById("btn-dl-ai");
  if (job.ai_writing.pdf_path) {
    dlAi.href = `/api/jobs/${job.job_id}/download/ai`;
    dlAi.classList.remove("disabled");
  } else {
    dlAi.href = "#";
    dlAi.classList.add("disabled");
  }

  // Summary
  document.getElementById("summary-text").textContent =
    job.summary || "Summary will appear once similarity and AI writing checks complete.";

  // Timeline
  const timeline = document.getElementById("stages-timeline");
  if (!job.stages || !job.stages.length) {
    timeline.innerHTML = '<p class="muted">No stages recorded yet.</p>';
  } else {
    timeline.innerHTML = "";
    for (const st of job.stages) {
      const item = document.createElement("div");
      item.className = `stage-item ${st.status}`;
      item.innerHTML = `
        <div class="stage-top">
          <span>${escapeHtml(st.stage)} (${escapeHtml(st.status)})</span>
          <span class="stage-ts">${escapeHtml(st.timestamp)}</span>
        </div>
        <div>${escapeHtml(st.message)}</div>
        ${st.recovery_action ? `<div class="muted">Recovery: ${escapeHtml(st.recovery_action)}</div>` : ""}
      `;
      timeline.appendChild(item);
    }
  }
}

function makeActionBtn(label, onClick) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "btn-secondary";
  btn.textContent = label;
  btn.addEventListener("click", onClick);
  return btn;
}

async function triggerResume(jobId) {
  const job = await api(`/api/jobs/${jobId}/resume`, { method: "POST" });
  renderJob(job);
  startPolling();
}

async function triggerRecheckAI(jobId) {
  const job = await api(`/api/jobs/${jobId}/recheck-ai`, { method: "POST" });
  renderJob(job);
  startPolling();
}

function startPolling() {
  if (pollTimer) clearInterval(pollTimer);
  pollTimer = setInterval(async () => {
    await refreshJobsList();
    if (selectedJobId) {
      const job = await api(`/api/jobs/${selectedJobId}`);
      renderJob(job);
    }
  }, 2000);
}

function escapeHtml(str) {
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

refreshJobsList();
startPolling();

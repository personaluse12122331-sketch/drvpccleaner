// DRV - PC Cleaner | Frontend logic

const API = (path, opts = {}) => {
  const headers = { "Content-Type": "application/json", ...opts.headers };
  return fetch(path, { ...opts, headers }).then(async (r) => {
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.error || `Request failed (${r.status})`);
    return data;
  });
};

const toast = (msg, type = "info") => {
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = msg;
  document.getElementById("toasts").appendChild(el);
  setTimeout(() => el.remove(), 4000);
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

const fmtMB = (b) => {
  const mb = Number(b || 0);
  return isNaN(mb) ? "0 MB" : (mb >= 1024 ? (mb / 1024).toFixed(2) + " GB" : mb.toFixed(2) + " MB");
};

window.scanFeature = async (btn, feature) => {
  const card = btn.closest(".feature-card");
  const prog = card.querySelector(".feature-progress");
  const bar = prog.querySelector(".bar");
  const res = card.querySelector(".feature-result");
  const meta = card.querySelector(".feature-meta");

  btn.disabled = true;
  prog.style.display = "block";
  bar.style.width = "0%";
  res.textContent = "Scanning...";
  let p = 0;
  const t = setInterval(() => { p = Math.min(p + 5, 90); bar.style.width = p + "%"; }, 50);

  try {
    const data = await API(`/api/scan/${feature}`);
    clearInterval(t);
    bar.style.width = "100%";

    const count = data.files_found || 0;
    const size = data.size_mb || 0;

    meta.innerHTML = `<strong>${count}</strong> item(s) found &bull; ${fmtMB(size)}`;
    res.innerHTML = `<span style="color:var(--text-dim)">Ready to clean.</span>`;
    card._details = data.details || [];

    if ((feature === "duplicates" || feature === "largefiles") && card._details.length) {
      renderFileList(card, feature, card._details);
    }

    setTimeout(() => { prog.style.display = "none"; bar.style.width = "0%"; }, 600);
    toast(`Scan complete: ${count} item(s), ${fmtMB(size)}`, "success");
  } catch (e) {
    clearInterval(t);
    prog.style.display = "none";
    res.textContent = "Scan failed.";
    toast(e.message, "error");
  } finally {
    btn.disabled = false;
  }
};
function renderFileList(card, feature, details) {
  let list = card.querySelector(".file-list");
  if (!list) {
    list = document.createElement("div");
    list.className = "file-list";
    list.style.cssText = "margin-top:12px;max-height:180px;overflow:auto;border:1px solid var(--border);border-radius:10px;padding:8px;background:var(--bg-alt);font-size:0.8rem;";
    const actions = card.querySelector(".feature-actions");
    actions.after(list);
    const cleanBtn = card.querySelector(".btn-clean");
    cleanBtn.textContent = "Clean Selected";
  }
  list.innerHTML = "";
  let shown = 0;
  for (const group of details) {
    const files = group.files || [group];
    for (const f of files) {
      if (shown++ > 40) break;
      const row = document.createElement("label");
      row.style.cssText = "display:flex;align-items:center;gap:8px;padding:6px 8px;border-radius:8px;cursor:pointer;border:1px solid transparent;";
      row.innerHTML = `<input type="checkbox" value="${escapeHtml(String(f.path || f))}" style="accent-color:var(--accent)"> <span title="${escapeHtml(String(f.path || f))}">${escapeHtml(String(f.path || f)).length > 60 ? escapeHtml(String(f.path || f)).slice(0, 60) + "…" : escapeHtml(String(f.path || f))}</span> <span style="margin-left:auto;color:var(--text-muted)">(${fmtMB(f.size || 0)})</span>`;
      row.onmouseenter = () => { row.style.background = "var(--card-hover)"; row.style.borderColor = "var(--border)"; };
      row.onmouseleave = () => { row.style.background = "transparent"; row.style.borderColor = "transparent"; };
      list.appendChild(row);
    }
  }
}

window.cleanFeature = async (btn, feature) => {
  const card = btn.closest(".feature-card");
  const res = card.querySelector(".feature-result");
  if (!confirm("Start SafeCleaning? Items will be moved to the backups folder first for safety.")) return;

  btn.disabled = true;
  btn.textContent = "Cleaning...";
  res.textContent = "Cleaning...";

  let paths = [];
  const list = card.querySelector(".file-list");
  if (list) {
    paths = $$("input[type=checkbox]:checked", list).map((i) => i.value);
  }

  try {
    const data = await API(`/api/clean/${feature}`, {
      method: "POST",
      body: JSON.stringify({ feature, paths }),
    });

    res.innerHTML = `<span style="color:var(--success)">Cleaned ${data.files_cleaned} item(s) &bull; freed ${data.space_freed_mb} MB</span>`;
    if (data.errors && data.errors.length) toast(`${data.errors.length} item(s) could not be removed (in use)`, "warning");
    toast("Cleaning complete!", "success");
    loadHistory();
  } catch (e) {
    res.textContent = "Clean failed.";
    toast(e.message, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "Clean";
  }
};

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

async function loadHistory() {
  try {
    const logs = await API("/api/history");
    const tbody = $("#history-body");
    if (!tbody) return;
    tbody.innerHTML = "";
    if (!logs.length) {
      tbody.innerHTML = `<tr><td colspan="5" class="empty">No cleaning activity yet.</td></tr>`;
      return;
    }
    for (const l of logs) {
      const tr = document.createElement("tr");
      const date = new Date(l.created_at).toLocaleString();
      tr.innerHTML = `
        <td><strong>${l.feature}</strong></td>
        <td>${l.files_cleaned}</td>
        <td>${l.space_freed_mb} MB</td>
        <td><span class="badge badge-${l.status}">${l.status}</span></td>
        <td>${date}</td>
      `;
      tbody.appendChild(tr);
    }
  } catch (e) {
    console.error(e);
  }
}

document.addEventListener("DOMContentLoaded", () => {
  loadHistory();
});


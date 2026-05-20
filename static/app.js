/* =========================================================================
   TRANSACTION IRREGULARITY DETECTOR — CLIENT ENGINE
   Handles file upload, run lifecycle, real-time log streaming,
   markdown rendering, and report export.
   ========================================================================= */

let currentRunId   = null;
let pollingTimer   = null;
let renderedCount  = 0;
let rawMarkdown    = "";
let txReady        = false;

// ── DOM REFS ──────────────────────────────────────────────────────────────
const runModeToggle    = document.getElementById("run-mode-toggle");
const btnLaunch        = document.getElementById("btn-launch");

const stateBadge       = document.getElementById("crew-state-badge");
const activeRunIdText  = document.getElementById("active-run-id");
const activeModeBadge  = document.getElementById("active-mode-badge");
const progressBox      = document.getElementById("run-progress-box");
const progressBar      = document.getElementById("run-progress-bar");

const terminal         = document.getElementById("console-terminal");
const pulseNode        = document.getElementById("console-pulse-node");
const markdownViewer   = document.getElementById("markdown-viewer");

const btnCopy          = document.getElementById("btn-copy-markdown");
const btnDownload      = document.getElementById("btn-download-report");

const fileDropZone     = document.getElementById("file-drop-zone");
const txFileInput      = document.getElementById("tx-file-input");
const uploadStatus     = document.getElementById("upload-status");
const uploadTitle      = document.getElementById("upload-status-title");
const uploadSub        = document.getElementById("upload-status-sub");
const btnSample        = document.getElementById("btn-use-sample");

// ── INIT ──────────────────────────────────────────────────────────────────
document.addEventListener("DOMContentLoaded", () => {
    btnLaunch.addEventListener("click", handleLaunch);
    btnCopy.addEventListener("click", copyMarkdown);
    btnDownload.addEventListener("click", downloadReport);
    runModeToggle.addEventListener("change", syncModeBadge);
    syncModeBadge();
    setupFileUpload();
});



// ── MODE BADGE ────────────────────────────────────────────────────────────
function syncModeBadge() {
    if (runModeToggle.checked) {
        activeModeBadge.textContent = "LIVE AI";
        activeModeBadge.className   = "mode-badge badge-live";
    } else {
        activeModeBadge.textContent = "SIMULATION";
        activeModeBadge.className   = "mode-badge badge-sim";
    }
}

// ── FILE UPLOAD ───────────────────────────────────────────────────────────
function setupFileUpload() {
    fileDropZone.addEventListener("click", () => txFileInput.click());

    txFileInput.addEventListener("change", e => {
        if (e.target.files[0]) handleFileUpload(e.target.files[0]);
    });

    fileDropZone.addEventListener("dragover", e => {
        e.preventDefault();
        fileDropZone.classList.add("drag-over");
    });
    fileDropZone.addEventListener("dragleave", () =>
        fileDropZone.classList.remove("drag-over")
    );
    fileDropZone.addEventListener("drop", e => {
        e.preventDefault();
        fileDropZone.classList.remove("drag-over");
        if (e.dataTransfer.files[0]) handleFileUpload(e.dataTransfer.files[0]);
    });

    btnSample.addEventListener("click", () => {
        markSuccess("transactions.json (sample)", "50 records · pre-loaded on server");
        txReady = true;
    });
}

async function handleFileUpload(file) {
    if (!file.name.endsWith(".json")) {
        markError("Invalid file — please upload a .json file.");
        return;
    }
    fileDropZone.classList.add("uploading");
    btnSample.disabled = true;

    const form = new FormData();
    form.append("file", file);

    try {
        const res  = await fetch("/api/upload-transactions", { method: "POST", body: form });
        const data = await res.json();
        if (!res.ok) { markError(data.detail || "Upload failed."); return; }
        markSuccess(file.name, `${data.count} transactions loaded`);
        txReady = true;
    } catch (e) {
        markError("Network error: " + e.message);
    } finally {
        fileDropZone.classList.remove("uploading");
        btnSample.disabled = false;
    }
}

function markSuccess(title, sub) {
    uploadStatus.classList.remove("hidden", "upload-error");
    uploadStatus.classList.add("upload-success");
    document.getElementById("upload-status-icon").textContent = "✅";
    uploadTitle.textContent = title;
    uploadSub.textContent   = sub;
    fileDropZone.classList.add("uploaded");
}

function markError(msg) {
    uploadStatus.classList.remove("hidden", "upload-success");
    uploadStatus.classList.add("upload-error");
    document.getElementById("upload-status-icon").textContent = "❌";
    uploadTitle.textContent = "Upload Failed";
    uploadSub.textContent   = msg;
    fileDropZone.classList.remove("uploaded");
}

// ── LAUNCH ────────────────────────────────────────────────────────────────
async function handleLaunch() {
    if (pollingTimer) clearInterval(pollingTimer);

    // Auto-use sample if nothing uploaded
    if (!txReady) {
        txReady = true;
        markSuccess("transactions.json (sample)", "50 records · pre-loaded on server");
    }

    const mode = runModeToggle.checked ? "live" : "simulation";

    const payload = {
        mode
    };

    // Reset UI
    btnLaunch.disabled        = true;
    btnLaunch.textContent     = "Running Analysis...";
    stateBadge.textContent    = "RUNNING";
    stateBadge.className      = "state-badge badge-running";
    activeRunIdText.textContent = "Initializing...";
    renderedCount = 0;
    rawMarkdown   = "";
    btnCopy.disabled = btnDownload.disabled = true;
    progressBox.classList.remove("hidden");
    progressBar.style.width = "5%";

    terminal.innerHTML = "";
    pulseNode.textContent = "INITIALIZING";
    pulseNode.className   = "glowing-node-label active";

    markdownViewer.innerHTML = `
        <div class="preview-placeholder">
            <div class="document-splash-icon pulse"></div>
            <h3>Agents Running...</h3>
            <p>The 3-agent crew is scanning your transactions for fraud patterns and statistical anomalies. The full alert report will appear here once complete.</p>
        </div>`;

    try {
        const res  = await fetch("/api/run-analysis", {
            method:  "POST",
            headers: { "Content-Type": "application/json" },
            body:    JSON.stringify(payload)
        });
        if (!res.ok) {
            const err = await res.json();
            throw new Error(err.detail || "Server error.");
        }
        const data     = await res.json();
        currentRunId   = data.run_id;
        activeRunIdText.textContent = currentRunId.slice(0, 12) + "...";
        sysLog("Analysis registered. Streaming agent logs...");
        pollingTimer = setInterval(poll, 1500);
    } catch (e) {
        errLog("Launch Failed", e.message);
        resetControls();
    }
}

// ── POLLING ───────────────────────────────────────────────────────────────
async function poll() {
    if (!currentRunId) return;
    try {
        const res  = await fetch(`/api/run-status/${currentRunId}`);
        if (!res.ok) throw new Error("Status fetch failed.");
        const data = await res.json();

        const logs = data.logs || [];
        if (logs.length > renderedCount) {
            renderLogs(logs.slice(renderedCount));
            renderedCount = logs.length;
        }

        // Progress estimate
        if (data.status !== "completed") {
            const pct = Math.min(5 + renderedCount * 7, 90);
            progressBar.style.width = pct + "%";
        }

        if (data.status === "completed") {
            clearInterval(pollingTimer);
            rawMarkdown = data.result;
            renderMarkdown(rawMarkdown);

            stateBadge.textContent    = "COMPLETED";
            stateBadge.className      = "state-badge badge-success";
            pulseNode.textContent     = "DORMANT";
            pulseNode.className       = "glowing-node-label";
            progressBar.style.width   = "100%";
            progressBox.classList.add("hidden");
            btnLaunch.disabled        = false;
            btnLaunch.textContent     = "🚨 Run Irregularity Detection";
            btnCopy.disabled = btnDownload.disabled = false;
            sysLog("Analysis complete — report ready.");

        } else if (data.status === "failed") {
            clearInterval(pollingTimer);
            stateBadge.textContent = "FAILED";
            stateBadge.className   = "state-badge badge-failed";
            pulseNode.textContent  = "CRASHED";
            pulseNode.className    = "glowing-node-label";
            errLog("Agent Crash", data.error || "Unknown error.");
            resetControls();
        }
    } catch (e) {
        errLog("Poll Error", e.message);
    }
}

// ── LOG RENDERING ─────────────────────────────────────────────────────────
function renderLogs(logs) {
    const placeholder = terminal.querySelector(".terminal-placeholder");
    if (placeholder) terminal.innerHTML = "";

    logs.forEach(log => {
        const card = document.createElement("div");

        // Agent class
        let agentClass = "agent-system";
        const n = log.agent.toLowerCase();
        if (n.includes("parser"))  agentClass = "agent-parser";
        else if (n.includes("fraud"))   agentClass = "agent-fraud";
        else if (n.includes("anomaly")) agentClass = "agent-anomaly";

        card.className = `log-card type-${log.type} ${agentClass}`;

        const t   = new Date(log.timestamp * 1000).toTimeString().slice(0, 8);
        card.innerHTML = `
            <div class="log-meta">
                <div class="log-badge-wrapper">
                    <span class="log-agent">${esc(log.agent)}</span>
                    <span class="log-type-tag">${esc(log.type)}</span>
                </div>
                <span class="log-time">${t}</span>
            </div>
            <div class="log-title">${esc(log.title)}</div>
            <div class="log-message">${esc(log.message)}</div>`;

        terminal.appendChild(card);

        if (!["info", "error"].includes(log.type)) {
            pulseNode.textContent = `ACTIVE: ${log.agent.toUpperCase()}`;
        }
    });

    terminal.scrollTo({ top: terminal.scrollHeight, behavior: "smooth" });
}

function sysLog(msg) {
    renderLogs([{ timestamp: Date.now() / 1000, type: "info", agent: "System", title: "Update", message: msg }]);
}
function errLog(title, msg) {
    renderLogs([{ timestamp: Date.now() / 1000, type: "error", agent: "System", title, message: msg }]);
}
function resetControls() {
    progressBox.classList.add("hidden");
    btnLaunch.disabled    = false;
    btnLaunch.textContent = "🚨 Run Irregularity Detection";
}

// ── MARKDOWN RENDERER ─────────────────────────────────────────────────────
function renderMarkdown(md) {
    if (!md) return;
    let h = md
        .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
        .replace(/^\s*&gt;\s+(.*)$/gm, "<blockquote><p>$1</p></blockquote>")
        .replace(/^###\s+(.*)$/gm, "<h3>$1</h3>")
        .replace(/^##\s+(.*)$/gm,  "<h2>$1</h2>")
        .replace(/^#\s+(.*)$/gm,   "<h1>$1</h1>")
        .replace(/^---$/gm, "<hr/>")
        .replace(/\*\*(.*?)\*\*/g, "<strong>$1</strong>")
        .replace(/\*(.*?)\*/g,     "<em>$1</em>")
        .replace(/`(.*?)`/g,       "<code>$1</code>");

    // Tables
    const lines = h.split("\n");
    let inTable = false, tbuf = [], out = [];
    for (const line of lines) {
        const trimmed = line.trim();
        const isRow = trimmed.startsWith("|") && trimmed.endsWith("|");
        if (isRow) {
            if (!inTable) { inTable = true; tbuf = []; }
            if (/^[\|\s:\-]+$/.test(trimmed)) continue;
            tbuf.push(trimmed.split("|").slice(1, -1).map(c => c.trim()));
        } else {
            if (inTable) { out.push(buildTable(tbuf)); inTable = false; }
            out.push(line);
        }
    }
    if (inTable) out.push(buildTable(tbuf));
    h = out.join("\n");

    h = h.replace(/^\s*[\*\-]\s+(.*)$/gm, "<ul><li>$1</li></ul>")
         .replace(/<\/ul>\s*<ul>/g, "")
         .replace(/^\s*(\d+)\.\s+(.*)$/gm, "<ol><li>$2</li></ol>")
         .replace(/<\/ol>\s*<ol>/g, "")
         .replace(/\n\n/g, "</p><p>");

    markdownViewer.innerHTML = `<div class="markdown-content">${h}</div>`;

    // Risk colour injection
    markdownViewer.querySelectorAll("td, th").forEach(cell => {
        const t = cell.textContent;
        if (t.includes("🔴") || t.includes("FAILED")) cell.classList.add("risk-high");
        if (t.includes("🟡"))                          cell.classList.add("risk-medium");
        if (t.includes("🟢") || t.includes("PASSED"))  cell.classList.add("risk-low");
    });
}

function buildTable(rows) {
    if (!rows.length) return "";
    let t = "<table><thead><tr>";
    rows[0].forEach(c => { t += `<th>${c}</th>`; });
    t += "</tr></thead><tbody>";
    for (let i = 1; i < rows.length; i++) {
        t += "<tr>";
        rows[i].forEach(c => { t += `<td>${c}</td>`; });
        t += "</tr>";
    }
    return t + "</tbody></table>";
}

// ── EXPORT ────────────────────────────────────────────────────────────────
function copyMarkdown() {
    if (!rawMarkdown) return;
    navigator.clipboard.writeText(rawMarkdown).then(() => {
        const orig = btnCopy.textContent;
        btnCopy.textContent = "Copied!";
        setTimeout(() => { btnCopy.textContent = orig; }, 2000);
    });
}

function downloadReport() {
    if (currentRunId) window.open(`/api/download-report/${currentRunId}`, "_blank");
}

// ── ESCAPE ────────────────────────────────────────────────────────────────
function esc(s) {
    if (typeof s !== "string") return s;
    return s.replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;")
            .replace(/"/g,"&quot;").replace(/'/g,"&#039;");
}

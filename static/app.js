const form = document.getElementById("crawl-form");
const seedUrlsInput = document.getElementById("seed-urls");
const maxPagesInput = document.getElementById("max-pages");
const discoverLimitInput = document.getElementById("discover-limit");
const delayInput = document.getElementById("delay");
const refreshMinutesInput = document.getElementById("refresh-minutes");
const outputDirInput = document.getElementById("output-dir");
const autoDiscoverInput = document.getElementById("auto-discover");
const userAgentInput = document.getElementById("user-agent");
const discoverBtn = document.getElementById("discover-btn");
const stopBtn = document.getElementById("stop-btn");
const loadRecordsBtn = document.getElementById("load-records-btn");
const searchKeywordInput = document.getElementById("search-keyword");
const recordLimitInput = document.getElementById("record-limit");

const jobStatusPanel = document.getElementById("job-status");
const jobLogsPanel = document.getElementById("job-logs");
const activeJobId = document.getElementById("active-job-id");
const discoveryPanel = document.getElementById("discovery-results");
const datasetSummaryPanel = document.getElementById("dataset-summary");
const recordListPanel = document.getElementById("record-list");

let currentJobId = null;
let pollTimer = null;

function escapeHtml(value) {
    return String(value ?? "")
        .replaceAll("&", "&amp;")
        .replaceAll("<", "&lt;")
        .replaceAll(">", "&gt;")
        .replaceAll('"', "&quot;")
        .replaceAll("'", "&#39;");
}

function getPayload() {
    return {
        seed_urls: seedUrlsInput.value,
        max_pages: Number(maxPagesInput.value || 20),
        discover_limit: Number(discoverLimitInput.value || 10),
        delay: Number(delayInput.value || 1.0),
        refresh_minutes: Number(refreshMinutesInput.value || 0),
        output_dir: outputDirInput.value,
        auto_discover: autoDiscoverInput.checked,
        user_agent: userAgentInput.value
    };
}

function setActiveJob(job) {
    currentJobId = job?.id || null;
    activeJobId.textContent = currentJobId ? `Job ${currentJobId}` : "No Job";
    const status = job?.status || "";
    const isTerminal = ["completed", "failed", "stopped"].includes(status);
    stopBtn.disabled = !currentJobId || isTerminal;
}

function renderJob(job) {
    setActiveJob(job);

    const lastSummary = job.last_summary || {};
    const latestRun = job.runs?.length ? job.runs[job.runs.length - 1] : null;
    const targetCount = lastSummary.target_urls?.length || latestRun?.target_count || 0;
    const savedPages = lastSummary.saved_pages ?? latestRun?.saved_pages ?? 0;
    const fetchedPages = lastSummary.fetched_pages ?? latestRun?.fetched_pages ?? 0;

    jobStatusPanel.classList.remove("empty");
    jobStatusPanel.innerHTML = `
        <div class="status-grid">
            <div class="metric">
                <span>状态</span>
                <strong>${escapeHtml(job.status)}</strong>
            </div>
            <div class="metric">
                <span>本次目标入口</span>
                <strong>${targetCount}</strong>
            </div>
            <div class="metric">
                <span>已抓取页面</span>
                <strong>${fetchedPages}</strong>
            </div>
            <div class="metric">
                <span>已保存正文</span>
                <strong>${savedPages}</strong>
            </div>
        </div>
        <div class="pill-row">
            <span class="pill">创建时间：${escapeHtml(job.created_at)}</span>
            <span class="pill">最近更新时间：${escapeHtml(job.updated_at)}</span>
            ${job.next_run_at ? `<span class="pill">下次自动运行：${escapeHtml(job.next_run_at)}</span>` : ""}
            ${job.error ? `<span class="pill">错误：${escapeHtml(job.error)}</span>` : ""}
        </div>
    `;

    if (!job.logs?.length) {
        jobLogsPanel.innerHTML = `<p class="placeholder">日志会在这里滚动显示。</p>`;
    } else {
        jobLogsPanel.innerHTML = job.logs
            .map((entry) => `
                <div class="log-entry">
                    <span class="log-time">${escapeHtml(entry.time)}</span>
                    <span>${escapeHtml(entry.message)}</span>
                </div>
            `)
            .join("");
        jobLogsPanel.scrollTop = jobLogsPanel.scrollHeight;
    }
}

function renderDiscovery(groups) {
    if (!groups?.length) {
        discoveryPanel.innerHTML = `<p class="placeholder">没有找到候选网址。</p>`;
        return;
    }

    discoveryPanel.innerHTML = groups.map((group) => `
        <article class="discovery-group">
            <h3>${escapeHtml(group.seed_url)}</h3>
            <div class="url-list">
                ${group.urls.map((url) => `<a href="${escapeHtml(url)}" target="_blank" rel="noreferrer">${escapeHtml(url)}</a>`).join("")}
            </div>
        </article>
    `).join("");
}

function renderDataset(summary, records) {
    datasetSummaryPanel.innerHTML = `
        <div class="status-grid">
            <div class="metric">
                <span>数据条数</span>
                <strong>${summary.total_records ?? 0}</strong>
            </div>
            <div class="metric">
                <span>来源域名数</span>
                <strong>${summary.domain_count ?? 0}</strong>
            </div>
        </div>
        <div class="pill-row">
            <span class="pill">数据文件：${escapeHtml(summary.dataset_path || "")}</span>
            ${(summary.top_domains || []).map(([domain, count]) => `<span class="pill">${escapeHtml(domain)}: ${count}</span>`).join("")}
        </div>
    `;

    if (!records?.length) {
        recordListPanel.innerHTML = `<p class="placeholder">当前没有匹配记录。</p>`;
        return;
    }

    recordListPanel.innerHTML = records.map((record) => `
        <article class="record-card">
            <h3>${escapeHtml(record.title || "Untitled")}</h3>
            <div class="record-meta">
                <span>抓取时间：${escapeHtml(record.crawled_at || "")}</span>
                <span>来源域名：${escapeHtml(record.source_domain || "")}</span>
                <a href="${escapeHtml(record.url || "#")}" target="_blank" rel="noreferrer">${escapeHtml(record.url || "")}</a>
            </div>
            <div class="record-content">${escapeHtml((record.content || "").slice(0, 520))}${(record.content || "").length > 520 ? "..." : ""}</div>
        </article>
    `).join("");
}

async function pollJob() {
    if (!currentJobId) {
        return;
    }

    const response = await fetch(`/api/jobs/${currentJobId}`);
    if (!response.ok) {
        return;
    }

    const job = await response.json();
    renderJob(job);

    if (["completed", "failed", "stopped"].includes(job.status)) {
        window.clearInterval(pollTimer);
        pollTimer = null;
        loadRecords();
    }
}

function beginPolling(jobId) {
    currentJobId = jobId;
    if (pollTimer) {
        window.clearInterval(pollTimer);
    }
    pollTimer = window.setInterval(pollJob, 2000);
    pollJob();
}

async function submitCrawl(event) {
    event.preventDefault();

    const response = await fetch("/api/crawl", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(getPayload())
    });

    const data = await response.json();
    if (!response.ok) {
        jobStatusPanel.innerHTML = `<p class="placeholder">${escapeHtml(data.error || "启动任务失败。")}</p>`;
        return;
    }

    renderJob(data);
    beginPolling(data.id);
}

async function previewDiscovery() {
    const response = await fetch("/api/discover", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(getPayload())
    });

    const data = await response.json();
    if (!response.ok) {
        discoveryPanel.innerHTML = `<p class="placeholder">${escapeHtml(data.error || "发现候选网址失败。")}</p>`;
        return;
    }

    renderDiscovery(data.groups);
}

async function stopCurrentJob() {
    if (!currentJobId) {
        return;
    }

    const response = await fetch(`/api/jobs/${currentJobId}/stop`, {
        method: "POST"
    });
    const data = await response.json();
    if (response.ok) {
        renderJob(data);
    }
}

async function loadRecords() {
    const params = new URLSearchParams({
        output_dir: outputDirInput.value,
        limit: recordLimitInput.value || "10"
    });

    if (searchKeywordInput.value.trim()) {
        params.set("keyword", searchKeywordInput.value.trim());
    }

    const response = await fetch(`/api/records?${params.toString()}`);
    const data = await response.json();
    if (!response.ok) {
        datasetSummaryPanel.innerHTML = `<p class="placeholder">${escapeHtml(data.error || "读取数据失败。")}</p>`;
        return;
    }

    renderDataset(data.summary, data.records);
}

form.addEventListener("submit", submitCrawl);
discoverBtn.addEventListener("click", previewDiscovery);
stopBtn.addEventListener("click", stopCurrentJob);
loadRecordsBtn.addEventListener("click", loadRecords);

window.addEventListener("DOMContentLoaded", () => {
    loadRecords();
});

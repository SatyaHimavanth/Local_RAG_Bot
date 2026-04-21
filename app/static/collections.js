const collectionsState = {
  collections: [],
  selectedFile: null,
};

const collectionsElements = {
  grid: document.getElementById("collectionsGrid"),
  uploadBtn: document.getElementById("uploadBtn"),
  uploadDialog: document.getElementById("uploadDialog"),
  uploadForm: document.getElementById("uploadForm"),
  closeUploadBtn: document.getElementById("closeUploadBtn"),
  fileInput: document.getElementById("fileInput"),
  collectionSelect: document.getElementById("collectionSelect"),
  newCollectionInput: document.getElementById("newCollectionInput"),
  createCollectionBtn: document.getElementById("createCollectionBtn"),
  summarizeToggle: document.getElementById("summarizeToggle"),
  uploadResult: document.getElementById("uploadResult"),
  submitUploadBtn: document.getElementById("submitUploadBtn"),
  themeToggleBtn: document.getElementById("themeToggleBtn"),
  fileDetailsDialog: document.getElementById("fileDetailsDialog"),
  closeFileDetailsBtn: document.getElementById("closeFileDetailsBtn"),
  fileDetailsBody: document.getElementById("fileDetailsBody"),
};

function collectionsEscapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

async function collectionsJsonFetch(url, options = {}) {
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) {
    throw new Error(data.detail || "Request failed.");
  }
  return data;
}

function formatBytes(bytes) {
  if (!bytes) {
    return "0 B";
  }
  const units = ["B", "KB", "MB", "GB"];
  let value = bytes;
  let unitIndex = 0;
  while (value >= 1024 && unitIndex < units.length - 1) {
    value /= 1024;
    unitIndex += 1;
  }
  return `${value.toFixed(unitIndex === 0 ? 0 : 1)} ${units[unitIndex]}`;
}

function showToast(message) {
  let toast = document.getElementById("appToast");
  if (!toast) {
    toast = document.createElement("div");
    toast.id = "appToast";
    toast.className = "toast-message";
    document.body.appendChild(toast);
  }
  toast.textContent = message;
  toast.classList.add("show");
  window.setTimeout(() => toast.classList.remove("show"), 3500);
}

function formatEta(seconds) {
  if (seconds === null || seconds === undefined) {
    return "ETA calibrating";
  }
  if (seconds <= 3) {
    return "Finishing up";
  }
  if (seconds < 60) {
    return `${seconds}s remaining`;
  }
  const minutes = Math.floor(seconds / 60);
  const remainder = seconds % 60;
  return `${minutes}m ${remainder}s remaining`;
}

function formatElapsed(seconds) {
  if (seconds === null || seconds === undefined) {
    return "";
  }
  if (seconds < 60) {
    return `${Math.floor(seconds)}s in stage`;
  }
  const minutes = Math.floor(seconds / 60);
  const remainder = Math.floor(seconds % 60);
  return `${minutes}m ${remainder}s in stage`;
}

function prettyStage(stage) {
  return (
    {
      queued: "Queued",
      extract: "Extracting",
      chunk: "Chunking",
      embed: "Embedding",
      summarize: "Summarizing",
      store: "Saving",
      done: "Done",
      failed: "Failed",
    }[stage] || "Working"
  );
}

function renderUploadProgress(container, job) {
  const percent = Math.max(0, Math.min(100, Math.round((job.progress || 0) * 100)));
  const stageElapsed = formatElapsed(job.active_stage_elapsed_seconds);
  const fileMarkup = (job.files || [])
    .map((file) => {
      const filePercent = Math.max(0, Math.min(100, Math.round((file.progress || 0) * 100)));
      return `
        <div class="progress-file-card">
          <div class="progress-file-head">
            <span>${collectionsEscapeHtml(file.filename)}</span>
            <span>${filePercent}%</span>
          </div>
          <div class="progress-track progress-track-small">
            <div class="progress-fill" style="width:${filePercent}%"></div>
          </div>
          <div class="progress-meta">${collectionsEscapeHtml(prettyStage(file.stage))}${file.error ? ` - ${collectionsEscapeHtml(file.error)}` : ""}</div>
        </div>
      `;
    })
    .join("");

  container.innerHTML = `
    <div class="upload-progress-card">
      <div class="progress-head">
        <div>
          <div class="progress-title">${collectionsEscapeHtml(job.message || "Uploading files...")}</div>
          <div class="progress-meta">${percent}% - ${job.completed_files || 0}/${job.total_files || 0} files - ${collectionsEscapeHtml(formatEta(job.estimated_seconds_remaining))}${stageElapsed ? ` - ${collectionsEscapeHtml(stageElapsed)}` : ""}</div>
        </div>
        <div class="progress-stage">${collectionsEscapeHtml(prettyStage(job.current_stage))}</div>
      </div>
      <div class="progress-track">
        <div class="progress-fill" style="width:${percent}%"></div>
      </div>
      <div class="progress-files">${fileMarkup}</div>
    </div>
  `;
}

async function pollUploadJob(jobId, onProgress) {
  while (true) {
    const data = await collectionsJsonFetch(`/api/upload/${jobId}`);
    const job = data.job;
    onProgress(job);
    if (job.status === "completed" || job.status === "failed") {
      return job;
    }
    await new Promise((resolve) => window.setTimeout(resolve, 900));
  }
}

function setTheme(nextTheme) {
  if (nextTheme === "light") {
    document.documentElement.setAttribute("data-theme", "light");
  } else {
    document.documentElement.removeAttribute("data-theme");
  }
  localStorage.setItem("theme", nextTheme);
}

function sectionSummary(metadata) {
  const sections = metadata?.sections || [];
  if (!sections.length) {
    return "No section metadata captured.";
  }
  return sections
    .slice(0, 10)
    .map((section) => section.label || section.sheet_name || "Section")
    .join(" | ");
}

function renderCollections(collections) {
  collectionsState.collections = collections;
  collectionsElements.grid.innerHTML = "";

  if (!collections.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.textContent = "No collections yet. Upload documents to get started.";
    collectionsElements.grid.appendChild(empty);
    return;
  }

  collections.forEach((collection) => {
    const card = document.createElement("article");
    card.className = "collection-detail-card";

    const filesMarkup = collection.files.length
      ? collection.files
          .map(
            (file) => `
              <button class="file-row-card" type="button" data-file-id="${collectionsEscapeHtml(file.id)}">
                <div>
                  <div class="file-row-title">${collectionsEscapeHtml(file.filename)}</div>
                  <div class="file-row-meta">${formatBytes(file.size_bytes)} - ${file.chunks} chunks - ${collectionsEscapeHtml(file.metadata?.source_extension || "unknown")}</div>
                </div>
                <span class="file-row-action">View details</span>
              </button>
            `,
          )
          .join("")
      : `<div class="empty-state small">No uploaded files in this collection yet.</div>`;

    card.innerHTML = `
      <div class="collection-detail-head">
        <div>
          <h2>${collectionsEscapeHtml(collection.name)}</h2>
          <div class="collection-count">${collection.file_count} files - ${collection.document_count} indexed chunks</div>
        </div>
      </div>
      <div class="collection-files">${filesMarkup}</div>
    `;

    card.querySelectorAll(".file-row-card").forEach((button) => {
      button.addEventListener("click", () => {
        const fileId = button.getAttribute("data-file-id");
        const file = collection.files.find((item) => item.id === fileId);
        if (file) {
          openFileDetails(collection, file);
        }
      });
    });

    collectionsElements.grid.appendChild(card);
  });
}

function openFileDetails(collection, file) {
  const shortSummary = file.summary_short || file.summary || "No summary was generated for this upload.";
  const detailedSummary = file.summary_detailed || "No detailed summary was generated.";
  const sections = file.metadata?.sections || [];
  const sectionMarkup = sections.length
    ? sections
        .map(
          (section) => `
            <div class="section-pill">
              ${collectionsEscapeHtml(section.label || section.sheet_name || "Section")}
            </div>
          `,
        )
        .join("")
    : `<div class="muted-copy">No section metadata captured.</div>`;

  collectionsElements.fileDetailsBody.innerHTML = `
    <div class="file-details-title-block">
      <div class="detail-label">File</div>
      <h2>${collectionsEscapeHtml(file.filename)}</h2>
      <div class="collection-count">Collection: ${collectionsEscapeHtml(collection.name)}</div>
    </div>

    <div class="file-details-grid">
      <div class="detail-card">
        <div class="detail-label">Saved path</div>
        <div class="file-summary-path" title="${collectionsEscapeHtml(file.saved_path)}">${collectionsEscapeHtml(file.saved_path)}</div>
      </div>
      <div class="detail-card">
        <div class="detail-label">Type</div>
        <div>${collectionsEscapeHtml(file.metadata?.source_extension || "unknown")}</div>
      </div>
      <div class="detail-card">
        <div class="detail-label">File size</div>
        <div>${formatBytes(file.size_bytes)}</div>
      </div>
      <div class="detail-card">
        <div class="detail-label">Indexed chunks</div>
        <div>${collectionsEscapeHtml(String(file.chunks || 0))}</div>
      </div>
      <div class="detail-card">
        <div class="detail-label">Sections</div>
        <div>${collectionsEscapeHtml(String(file.metadata?.section_count || 1))}</div>
      </div>
      <div class="detail-card">
        <div class="detail-label">Estimated tokens</div>
        <div>${collectionsEscapeHtml(String(file.metadata?.token_estimate || 0))}</div>
      </div>
    </div>

    <section class="detail-section">
      <div class="detail-label">Short summary</div>
      <div class="summary-copy">${collectionsEscapeHtml(shortSummary)}</div>
    </section>

    <section class="detail-section">
      <div class="detail-label">Detailed summary</div>
      <div class="summary-copy">${collectionsEscapeHtml(detailedSummary)}</div>
    </section>

    <section class="detail-section">
      <div class="detail-label">Sections used for embedding</div>
      <div class="section-pill-list">${sectionMarkup}</div>
      <div class="muted-copy">${collectionsEscapeHtml(sectionSummary(file.metadata))}</div>
    </section>
  `;

  collectionsElements.fileDetailsDialog.showModal();
}

async function loadCollections() {
  const data = await collectionsJsonFetch("/api/collections/details");
  renderCollections(data.collections);
}

async function refreshCollectionOptions() {
  const data = await collectionsJsonFetch("/api/bootstrap");
  collectionsElements.collectionSelect.innerHTML = data.collections
    .map((collection) => `<option value="${collectionsEscapeHtml(collection.name)}">${collectionsEscapeHtml(collection.name)}</option>`)
    .join("");
}

async function createCollection() {
  const name = collectionsElements.newCollectionInput.value.trim();
  if (!name) {
    return;
  }

  const data = await collectionsJsonFetch("/api/collections", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name }),
  });

  collectionsElements.collectionSelect.innerHTML = data.collections
    .map((collection) => `<option value="${collectionsEscapeHtml(collection.name)}">${collectionsEscapeHtml(collection.name)}</option>`)
    .join("");
  collectionsElements.collectionSelect.value = data.collection.name;
  collectionsElements.newCollectionInput.value = "";
  showToast(`Created collection ${data.collection.name}.`);
}

async function submitUpload(event) {
  event.preventDefault();
  const files = [...collectionsElements.fileInput.files];
  if (!files.length) {
    collectionsElements.uploadResult.textContent = "Choose at least one file.";
    return;
  }

  const formData = new FormData();
  formData.append("collection", collectionsElements.collectionSelect.value);
  formData.append("summarize", String(collectionsElements.summarizeToggle.checked));
  files.forEach((file) => formData.append("files", file));

  collectionsElements.submitUploadBtn.disabled = true;
  collectionsElements.submitUploadBtn.textContent = "Uploading...";
  collectionsElements.uploadResult.innerHTML = "";

  try {
    const response = await fetch("/api/upload", { method: "POST", body: formData });
    const data = await response.json();
    if (!response.ok) {
      throw new Error(data.detail || "Upload failed.");
    }
    renderUploadProgress(collectionsElements.uploadResult, data.job);

    const finalJob = await pollUploadJob(data.job.id, (job) => {
      renderUploadProgress(collectionsElements.uploadResult, job);
    });
    if (finalJob.status !== "completed") {
      throw new Error(finalJob.errors?.[0]?.detail || finalJob.message || "Upload failed.");
    }

    collectionsElements.uploadForm.reset();
    collectionsElements.uploadDialog.close();
    collectionsElements.uploadResult.innerHTML = "";
    await loadCollections();
    showToast(finalJob.message || `Uploaded ${finalJob.completed_files} document(s).`);
  } catch (error) {
    collectionsElements.uploadResult.innerHTML = `<div class="upload-error">${collectionsEscapeHtml(error.message)}</div>`;
  } finally {
    collectionsElements.submitUploadBtn.disabled = false;
    collectionsElements.submitUploadBtn.textContent = "Upload";
  }
}

function bindCollectionsEvents() {
  collectionsElements.uploadBtn.addEventListener("click", async () => {
    await refreshCollectionOptions();
    collectionsElements.uploadDialog.showModal();
  });

  collectionsElements.closeUploadBtn.addEventListener("click", () => {
    collectionsElements.uploadDialog.close();
  });

  collectionsElements.closeFileDetailsBtn.addEventListener("click", () => {
    collectionsElements.fileDetailsDialog.close();
  });

  collectionsElements.uploadForm.addEventListener("submit", (event) => {
    submitUpload(event).catch((error) => {
      collectionsElements.uploadResult.textContent = error.message;
    });
  });

  collectionsElements.createCollectionBtn.addEventListener("click", () => {
    createCollection().catch((error) => showToast(error.message));
  });

  collectionsElements.themeToggleBtn?.addEventListener("click", () => {
    const nextTheme = document.documentElement.getAttribute("data-theme") === "light" ? "dark" : "light";
    setTheme(nextTheme);
  });
}

window.addEventListener("DOMContentLoaded", () => {
  bindCollectionsEvents();
  loadCollections().catch((error) => showToast(error.message));
});

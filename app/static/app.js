const DEFAULT_TEMPERATURE = 0.7;
const DEFAULT_TOP_K = 5;
const STREAM_MAX_TOKENS = 768;

const state = {
  chats: [],
  collections: [],
  activeChatId: null,
  activeCollection: "default",
  messages: [],
  chatModelName: "",
  doclingAvailable: false,
  streaming: false,
  selectedChatId: null,
  strictDocuments: false,
};

const elements = {
  appShell: document.querySelector(".chat-shell"),
  chatsList: document.getElementById("chatsList"),
  collectionsList: document.getElementById("collectionsList"),
  chatTitle: document.getElementById("chatTitle"),
  activeCollectionLabel: document.getElementById("activeCollectionLabel"),
  serverStatus: document.getElementById("serverStatus"),
  memoryBtn: document.getElementById("memoryBtn"),
  messages: document.getElementById("messages"),
  composerForm: document.getElementById("composerForm"),
  messageInput: document.getElementById("messageInput"),
  temperatureInput: document.getElementById("temperatureInput"),
  topKInput: document.getElementById("topKInput"),
  sendBtn: document.getElementById("sendBtn"),
  uploadBtn: document.getElementById("uploadBtn"),
  uploadDialog: document.getElementById("uploadDialog"),
  uploadForm: document.getElementById("uploadForm"),
  closeUploadBtn: document.getElementById("closeUploadBtn"),
  fileInput: document.getElementById("fileInput"),
  collectionSelect: document.getElementById("collectionSelect"),
  chatCollectionSelect: document.getElementById("chatCollectionSelect"),
  strictDocsToggle: document.getElementById("strictDocsToggle"),
  newCollectionInput: document.getElementById("newCollectionInput"),
  createCollectionBtn: document.getElementById("createCollectionBtn"),
  summarizeToggle: document.getElementById("summarizeToggle"),
  uploadResult: document.getElementById("uploadResult"),
  newChatBtn: document.getElementById("newChatBtn"),
  messageTemplate: document.getElementById("messageTemplate"),
  chatMenuDialog: document.getElementById("chatMenuDialog"),
  closeChatMenuBtn: document.getElementById("closeChatMenuBtn"),
  renameChatBtn: document.getElementById("renameChatBtn"),
  clearChatBtn: document.getElementById("clearChatBtn"),
  deleteChatBtn: document.getElementById("deleteChatBtn"),
  themeToggleBtn: document.getElementById("themeToggleBtn"),
  openSearchBtn: document.getElementById("openSearchBtn"),
  searchDialog: document.getElementById("searchDialog"),
  closeSearchBtn: document.getElementById("closeSearchBtn"),
  searchInput: document.getElementById("searchInput"),
  searchResults: document.getElementById("searchResults"),
  sidebarToggleBtn: document.querySelector(".sidebar-toggle-btn"),
  sidebar: document.querySelector(".sidebar"),
  memoryDialog: document.getElementById("memoryDialog"),
  closeMemoryBtn: document.getElementById("closeMemoryBtn"),
  memoryInput: document.getElementById("memoryInput"),
  saveMemoryBtn: document.getElementById("saveMemoryBtn"),
};

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

async function jsonFetch(url, options = {}) {
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) {
    throw new Error(data.detail || "Request failed.");
  }
  return data;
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

function formatNumber(value) {
  return new Intl.NumberFormat().format(value ?? 0);
}

function formatChatMeta(chat) {
  const count = formatNumber(chat.message_count || 0);
  return `${chat.collection_name} · ${count} messages`;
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
            <span>${escapeHtml(file.filename)}</span>
            <span>${filePercent}%</span>
          </div>
          <div class="progress-track progress-track-small">
            <div class="progress-fill" style="width:${filePercent}%"></div>
          </div>
          <div class="progress-meta">${escapeHtml(prettyStage(file.stage))}${file.error ? ` · ${escapeHtml(file.error)}` : ""}</div>
        </div>
      `;
    })
    .join("");

  container.innerHTML = `
    <div class="upload-progress-card">
      <div class="progress-head">
        <div>
          <div class="progress-title">${escapeHtml(job.message || "Uploading files...")}</div>
          <div class="progress-meta">${percent}% - ${job.completed_files || 0}/${job.total_files || 0} files - ${escapeHtml(formatEta(job.estimated_seconds_remaining))}${stageElapsed ? ` - ${escapeHtml(stageElapsed)}` : ""}</div>
          <div class="progress-meta">${percent}% · ${job.completed_files || 0}/${job.total_files || 0} files · ${escapeHtml(formatEta(job.estimated_seconds_remaining))}</div>
        </div>
        <div class="progress-stage">${escapeHtml(prettyStage(job.current_stage))}</div>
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
    const data = await jsonFetch(`/api/upload/${jobId}`);
    const job = data.job;
    onProgress(job);
    if (job.status === "completed" || job.status === "failed") {
      return job;
    }
    await new Promise((resolve) => window.setTimeout(resolve, 900));
  }
}

function autoResizeComposer() {
  elements.messageInput.style.height = "auto";
  const nextHeight = Math.min(elements.messageInput.scrollHeight, 160);
  elements.messageInput.style.height = `${nextHeight}px`;
  elements.messageInput.style.overflowY =
    elements.messageInput.scrollHeight > 160 ? "auto" : "hidden";
}

function scrollMessagesToBottom() {
  requestAnimationFrame(() => {
    elements.messages.scrollTop = elements.messages.scrollHeight;
    if (state.streaming) {
      const reasoningBodies = elements.messages.querySelectorAll(".reasoning-body");
      const lastReasoningBody = reasoningBodies[reasoningBodies.length - 1];
      if (lastReasoningBody) {
        lastReasoningBody.scrollTop = lastReasoningBody.scrollHeight;
      }
    }
  });
}

function getActiveChat() {
  return state.chats.find((chat) => chat.id === state.activeChatId) || null;
}

function setTheme(nextTheme) {
  if (nextTheme === "light") {
    document.documentElement.setAttribute("data-theme", "light");
  } else {
    document.documentElement.removeAttribute("data-theme");
  }
  localStorage.setItem("theme", nextTheme);
}

function syncHeader() {
  const activeChat = getActiveChat();
  elements.chatTitle.textContent = activeChat?.title || "New chat";
  elements.activeCollectionLabel.textContent = `Collection: ${state.activeCollection}`;
  if (elements.collectionSelect) {
    elements.collectionSelect.value = state.activeCollection;
  }
  if (elements.chatCollectionSelect) {
    elements.chatCollectionSelect.value = state.activeCollection;
  }
}

function renderCollections() {
  if (elements.collectionsList) {
    elements.collectionsList.innerHTML = "";
  }
  if (elements.collectionSelect) {
    elements.collectionSelect.innerHTML = "";
  }
  if (elements.chatCollectionSelect) {
    elements.chatCollectionSelect.innerHTML = "";
  }

  state.collections.forEach((collection) => {
    if (elements.collectionsList) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = `collection-card${collection.name === state.activeCollection ? " active" : ""}`;
      button.innerHTML = `
        <div class="collection-name">${escapeHtml(collection.name)}</div>
        <div class="collection-count">${formatNumber(collection.file_count || 0)} files</div>
      `;
      button.addEventListener("click", () => {
        state.activeCollection = collection.name;
        syncHeader();
        renderCollections();
      });
      elements.collectionsList.appendChild(button);
    }

    if (elements.collectionSelect) {
      const option = document.createElement("option");
      option.value = collection.name;
      option.textContent = collection.name;
      elements.collectionSelect.appendChild(option);
    }

    if (elements.chatCollectionSelect) {
      const option = document.createElement("option");
      option.value = collection.name;
      option.textContent = collection.name;
      elements.chatCollectionSelect.appendChild(option);
    }
  });

  syncHeader();
}

function buildChatCard(chat) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = `chat-card${chat.id === state.activeChatId ? " active" : ""}`;
  button.innerHTML = `
    <div class="chat-card-row">
      <div class="chat-card-content">
        <div class="chat-card-title">${escapeHtml(chat.title)}</div>
        <div class="chat-card-meta">${escapeHtml(formatChatMeta(chat))}</div>
      </div>
      <button type="button" class="chat-menu-btn icon-button ghost-button small" aria-label="Chat options">
        <svg viewBox="0 0 24 24" width="15" height="15" fill="currentColor">
          <circle cx="12" cy="5" r="2"></circle>
          <circle cx="12" cy="12" r="2"></circle>
          <circle cx="12" cy="19" r="2"></circle>
        </svg>
      </button>
    </div>
  `;

  button.addEventListener("click", () => {
    loadChat(chat.id).catch((error) => showToast(error.message));
  });

  const menuButton = button.querySelector(".chat-menu-btn");
  menuButton.addEventListener("click", (event) => {
    event.stopPropagation();
    state.selectedChatId = chat.id;
    elements.chatMenuDialog.showModal();
  });

  return button;
}

function renderChats() {
  elements.chatsList.innerHTML = "";

  state.chats.forEach((chat) => {
    elements.chatsList.appendChild(buildChatCard(chat));
  });
}

function buildMetaChips(message) {
  const chips = [];
  if (message.role === "assistant" && state.chatModelName) {
    chips.push(`model: ${state.chatModelName}`);
  }
  if (message.usage?.total_tokens) {
    chips.push(`tokens: ${formatNumber(message.usage.total_tokens)}`);
  }
  if (message.timings?.duration_seconds) {
    chips.push(`time: ${message.timings.duration_seconds}s`);
  }
  if (message.timings?.tokens_per_second) {
    chips.push(`tok/s: ${message.timings.tokens_per_second}`);
  }
  return chips;
}

function buildCitationMarkup(citation) {
  const parts = [];
  if (citation.filename || citation.source_name) {
    parts.push(citation.filename || citation.source_name);
  }
  if (citation.section_label) {
    parts.push(citation.section_label);
  } else if (citation.sheet_name) {
    parts.push(`Sheet ${citation.sheet_name}`);
  }
  if (typeof citation.chunk_index === "number") {
    parts.push(`Chunk ${citation.chunk_index}`);
  }
  return parts.join(" - ");
}

function renderRetrievalDebug(debug) {
  if (!debug || (!debug.candidates?.length && !debug.query_text)) {
    return "";
  }
  const queryTermsMarkup = (debug.query_terms || [])
    .map((term) => `<span class="chip">${escapeHtml(term)}</span>`)
    .join("");
  const candidateMarkup = (debug.candidates || [])
    .map(
      (item) => `
        <div class="retrieval-candidate">
          <div class="retrieval-candidate-head">
            <strong>${escapeHtml(item.filename || "Unknown source")}</strong>
            <span>score ${escapeHtml(String(item.score ?? ""))}</span>
          </div>
          <div class="retrieval-candidate-meta">${escapeHtml(item.section_label || "Section")} - chunk ${escapeHtml(String(item.chunk_index ?? ""))} - ${escapeHtml(item.retrieval_mode || "hybrid")}</div>
          <div class="retrieval-candidate-meta">vector ${escapeHtml(String(item.vector_similarity ?? 0))} - keyword ${escapeHtml(String(item.keyword_score ?? 0))}</div>
          <div class="retrieval-candidate-preview">${escapeHtml(item.preview || "")}</div>
        </div>
      `,
    )
    .join("");

  return `
    <div class="retrieval-summary-grid">
      <div><div class="detail-label">Query</div><div>${escapeHtml(debug.query_text || "")}</div></div>
      <div><div class="detail-label">Token Budget</div><div>${escapeHtml(String(debug.consumed_tokens || 0))} / ${escapeHtml(String(debug.token_budget || 0))}</div></div>
    </div>
    <div class="retrieval-query-terms">${queryTermsMarkup}</div>
    <div class="retrieval-candidate-list">${candidateMarkup}</div>
  `;
}

function renderMessageActions(node, message) {
  const copyBtn = node.querySelector(".action-copy");
  const editBtn = node.querySelector(".action-edit");
  const downloadBtn = node.querySelector(".action-download");
  const deleteBtn = node.querySelector(".action-delete");

  if (copyBtn) {
    copyBtn.addEventListener("click", async () => {
      await navigator.clipboard.writeText(message.content || "");
      showToast("Copied to clipboard.");
    });
  }

  if (downloadBtn) {
    downloadBtn.addEventListener("click", () => {
      const blob = new Blob([message.content || ""], { type: "text/plain" });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = "assistant-message.txt";
      anchor.click();
      URL.revokeObjectURL(url);
    });
  }

  if (message.role !== "user") {
    editBtn?.remove();
  }

  if (message.role === "user") {
    downloadBtn?.remove();
  }

  if (message.role === "assistant") {
    editBtn?.remove();
  }

  if (editBtn && message.role === "user") {
    editBtn.addEventListener("click", () => startMessageEdit(node, message));
  }

  if (deleteBtn) {
    deleteBtn.addEventListener("click", async () => {
      const index = state.messages.indexOf(message);
      if (index === -1) {
        return;
      }

      state.messages.splice(index, 1);
      renderMessages();

      if (message.id) {
        try {
          await fetch(`/api/messages/${message.id}`, { method: "DELETE" });
          await refreshChatsList();
        } catch (error) {
          showToast(`Delete failed: ${error.message}`);
        }
      }
    });
  }
}

function startMessageEdit(node, message) {
  if (node.classList.contains("editing")) {
    return;
  }
  node.classList.add("editing");
  const body = node.querySelector(".message-body");
  const original = escapeHtml(message.content);
  body.innerHTML = `
    <textarea class="inline-editor">${original}</textarea>
    <div class="inline-editor-actions">
      <button type="button" class="ghost-button edit-cancel-btn">Cancel</button>
      <button type="button" class="send-button edit-save-btn">Save and regenerate</button>
    </div>
  `;

  const textarea = body.querySelector("textarea");
  textarea.value = message.content;
  textarea.focus();

  body.querySelector(".edit-cancel-btn").addEventListener("click", () => {
    node.classList.remove("editing");
    renderMessages();
  });

  body.querySelector(".edit-save-btn").addEventListener("click", async () => {
    const nextContent = textarea.value.trim();
    if (!nextContent) {
      return;
    }

    try {
      message.content = nextContent;
      if (message.id) {
        await fetch(`/api/messages/${message.id}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ content: nextContent }),
        });
      }

      const currentIndex = state.messages.indexOf(message);
      const trailingMessages = state.messages.slice(currentIndex + 1);
      for (const item of trailingMessages) {
        if (item.id) {
          await fetch(`/api/messages/${item.id}`, { method: "DELETE" });
        }
      }
      state.messages.splice(currentIndex + 1);
      node.classList.remove("editing");
      renderMessages();
      await refreshChatsList();
      await triggerStreamingAssistantResponse();
    } catch (error) {
      showToast(`Edit failed: ${error.message}`);
      node.classList.remove("editing");
      renderMessages();
    }
  });
}

function renderMessages() {
  elements.messages.innerHTML = "";

  if (!state.messages.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.textContent = "Start a conversation or upload documents to ground your chat.";
    elements.messages.appendChild(empty);
    return;
  }

  state.messages.forEach((message) => {
    const node = elements.messageTemplate.content.firstElementChild.cloneNode(true);
    node.classList.add(`message-${message.role}`);
    if (message.id) {
      node.id = `msg-${message.id}`;
    }

    node.querySelector(".message-role").textContent = message.role;
    node.querySelector(".message-body").textContent = message.content || "";

    const meta = node.querySelector(".message-meta");
    meta.innerHTML = buildMetaChips(message)
      .map((chip) => `<span class="chip">${escapeHtml(chip)}</span>`)
      .join("");

    const citationContainer = node.querySelector(".citations");
    const citations = Array.isArray(message.citations) ? message.citations : [];
    if (citations.length) {
      citations.forEach((citation) => {
        const chip = document.createElement("div");
        chip.className = "citation-chip";
        chip.textContent = buildCitationMarkup(citation);
        if (citation.preview) {
          chip.title = citation.preview;
        }
        citationContainer.appendChild(chip);
      });
    } else {
      citationContainer.remove();
    }

    const retrievalPanel = node.querySelector(".retrieval-panel");
    const retrievalBody = node.querySelector(".retrieval-body");
    const retrievalDebug = message.metadata?.retrieval_debug;
    if (retrievalDebug && (retrievalDebug.candidates?.length || retrievalDebug.query_text)) {
      retrievalBody.innerHTML = renderRetrievalDebug(retrievalDebug);
    } else {
      retrievalPanel.remove();
    }

    const reasoningPanel = node.querySelector(".reasoning-panel");
    const reasoningBody = node.querySelector(".reasoning-body");
    if (message.reasoning) {
      reasoningBody.textContent = message.reasoning;
      if (message.reasoningOpen === undefined && state.streaming && message === state.messages[state.messages.length - 1]) {
        message.reasoningOpen = true;
      }
      reasoningPanel.open = Boolean(message.reasoningOpen);
      reasoningPanel.addEventListener("toggle", () => {
        message.reasoningOpen = reasoningPanel.open;
      });
    } else {
      reasoningPanel.remove();
    }

    renderMessageActions(node, message);
    elements.messages.appendChild(node);
  });

  scrollMessagesToBottom();
}

async function refreshBootstrap() {
  const data = await jsonFetch("/api/bootstrap");
  state.collections = data.collections;
  state.chats = data.chats;
  state.chatModelName = data.settings.chat_model_name;
  state.doclingAvailable = Boolean(data.settings.docling_available);

  if (!state.collections.some((collection) => collection.name === state.activeCollection)) {
    state.activeCollection = data.settings.default_collection;
  }

  renderCollections();
  renderChats();
  syncHeader();
}

async function refreshHealth() {
  try {
    const data = await jsonFetch("/api/health");
    elements.serverStatus.textContent = data.ok ? "Servers online" : "Waiting for llama.cpp";
    elements.serverStatus.classList.toggle("online", data.ok);
  } catch {
    elements.serverStatus.textContent = "Backend unavailable";
    elements.serverStatus.classList.remove("online");
  }
}

async function refreshChatsList() {
  const data = await jsonFetch("/api/chats");
  state.chats = data.chats;
  renderChats();
  syncHeader();
}

async function createChat() {
  const existingEmpty = state.chats.find(
    (chat) => chat.title === "New chat" && (chat.message_count || 0) === 0,
  );

  if (existingEmpty) {
    await loadChat(existingEmpty.id);
    return;
  }

  const data = await jsonFetch("/api/chats", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title: "New chat", collection: state.activeCollection }),
  });

  state.chats = data.chats;
  state.activeChatId = data.chat.id;
  state.activeCollection = data.chat.collection_name;
  state.messages = [];
  if (elements.memoryInput) {
    elements.memoryInput.value = data.chat.pinned_memory || "";
  }
  renderChats();
  renderCollections();
  renderMessages();
  syncHeader();
}

async function loadChat(chatId) {
  const data = await jsonFetch(`/api/chats/${chatId}`);
  state.activeChatId = chatId;
  state.activeCollection = data.chat.collection_name;
  if (elements.memoryInput) {
    elements.memoryInput.value = data.chat.pinned_memory || "";
  }
  state.messages = data.messages.map((message) => ({
    id: message.id,
    role: message.role,
    content: message.content,
    reasoning: message.reasoning || "",
    usage: message.usage || {},
    timings: message.timings || {},
    citations: message.citations || [],
    metadata: message.metadata || {},
  }));
  renderChats();
  renderCollections();
  renderMessages();
  syncHeader();
}

function collectConversationMessages() {
  return state.messages
    .filter((message) => message.role !== "assistant" || message.content.trim() || message.reasoning?.trim())
    .map((message) => ({
      role: message.role,
      content: message.content,
    }));
}

async function consumeEventStream(response, handlers) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { value, done } = await reader.read();
    if (done) {
      break;
    }

    buffer += decoder.decode(value, { stream: true });
    const events = buffer.split("\n\n");
    buffer = events.pop() || "";

    for (const eventBlock of events) {
      const lines = eventBlock.split("\n");
      let eventName = "message";
      const dataLines = [];

      for (const line of lines) {
        if (line.startsWith("event:")) {
          eventName = line.slice(6).trim();
        } else if (line.startsWith("data:")) {
          dataLines.push(line.slice(5).trim());
        }
      }

      const data = dataLines.length ? JSON.parse(dataLines.join("\n")) : {};
      handlers[eventName]?.(data);
    }
  }
}

async function triggerStreamingAssistantResponse() {
  state.streaming = true;
  elements.sendBtn.disabled = true;
  elements.sendBtn.textContent = "Streaming...";

  const assistantMessage = {
    id: null,
    role: "assistant",
    content: "",
    reasoning: "",
    citations: [],
    metadata: {},
    usage: {},
    timings: {},
  };
  state.messages.push(assistantMessage);
  renderMessages();

  try {
    const payload = {
      chat_id: state.activeChatId,
      collection: state.activeCollection,
      temperature: Number(elements.temperatureInput?.value || DEFAULT_TEMPERATURE),
      top_k: Number(elements.topKInput?.value || DEFAULT_TOP_K),
      max_tokens: STREAM_MAX_TOKENS,
      messages: collectConversationMessages(),
      strict_documents: Boolean(elements.strictDocsToggle?.checked),
    };

    const response = await fetch("/api/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });

    if (!response.ok) {
      let errorMessage = "Streaming request failed.";
      try {
        const body = await response.json();
        errorMessage = body.detail || errorMessage;
      } catch {
        // Keep default message.
      }
      throw new Error(errorMessage);
    }

    await consumeEventStream(response, {
      meta(data) {
        assistantMessage.citations = data.citations || [];
        assistantMessage.metadata = { retrieval_debug: data.retrieval_debug || null };
        renderMessages();
      },
      delta(data) {
        assistantMessage.content += data.content || "";
        renderMessages();
      },
      reasoning(data) {
        assistantMessage.reasoning += data.content || "";
        renderMessages();
      },
      done(data) {
        assistantMessage.id = data.message.id;
        assistantMessage.content = data.message.content;
        assistantMessage.reasoning = data.message.reasoning;
        assistantMessage.usage = data.usage || {};
        assistantMessage.timings = data.timings || {};
        assistantMessage.citations = data.citations || [];
        assistantMessage.metadata = { retrieval_debug: data.retrieval_debug || null };

        const index = state.chats.findIndex((chat) => chat.id === data.chat.id);
        if (index >= 0) {
          state.chats[index] = data.chat;
        }
        renderChats();
        renderMessages();
        syncHeader();
      },
      error(data) {
        assistantMessage.content = `Request failed: ${data.detail || "Unknown error."}`;
        renderMessages();
      },
    });
  } catch (error) {
    assistantMessage.content = `Request failed: ${error.message}`;
    renderMessages();
  } finally {
    state.streaming = false;
    elements.sendBtn.disabled = false;
    elements.sendBtn.textContent = "Send";
    await refreshChatsList();
  }
}

async function sendMessage(event) {
  event.preventDefault();
  if (state.streaming) {
    return;
  }

  const content = elements.messageInput.value.trim();
  if (!content) {
    return;
  }

  if (!state.activeChatId) {
    await createChat();
  }

  elements.messageInput.value = "";
  autoResizeComposer();

  const data = await jsonFetch(`/api/chats/${state.activeChatId}/messages`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content, collection: state.activeCollection }),
  });

  state.chats = data.chats;
  state.activeCollection = data.chat.collection_name;
  state.messages.push({
    id: data.message.id,
    role: "user",
    content,
    reasoning: "",
    usage: {},
    timings: {},
    citations: [],
    metadata: {},
  });

  renderChats();
  renderCollections();
  renderMessages();
  syncHeader();

  await triggerStreamingAssistantResponse();
}

async function createCollection() {
  const name = elements.newCollectionInput.value.trim();
  if (!name) {
    return;
  }

  const data = await jsonFetch("/api/collections", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name }),
  });

  state.collections = data.collections;
  state.activeCollection = data.collection.name;
  elements.newCollectionInput.value = "";
  renderCollections();
  syncHeader();
  showToast(`Created collection ${data.collection.name}.`);
}

async function submitUpload(event) {
  event.preventDefault();
  const files = [...elements.fileInput.files];
  if (!files.length) {
    elements.uploadResult.textContent = "Choose at least one file.";
    return;
  }

  const form = new FormData();
  form.append("collection", elements.collectionSelect.value);
  form.append("summarize", String(elements.summarizeToggle.checked));
  files.forEach((file) => form.append("files", file));

  elements.uploadResult.innerHTML = "";

  try {
    const response = await fetch("/api/upload", { method: "POST", body: form });
    const data = await response.json();
    if (!response.ok) {
      throw new Error(data.detail || "Upload failed.");
    }
    renderUploadProgress(elements.uploadResult, data.job);

    const finalJob = await pollUploadJob(data.job.id, (job) => {
      renderUploadProgress(elements.uploadResult, job);
    });
    if (finalJob.status !== "completed") {
      throw new Error(finalJob.errors?.[0]?.detail || finalJob.message || "Upload failed.");
    }

    state.collections = finalJob.collections || state.collections;
    state.activeCollection = finalJob.collection;
    renderCollections();
    syncHeader();
    elements.uploadForm.reset();
    elements.uploadDialog.close();
    elements.uploadResult.innerHTML = "";
    showToast(finalJob.message || `Uploaded ${finalJob.completed_files} document(s).`);
  } catch (error) {
    elements.uploadResult.innerHTML = `<div class="upload-error">${escapeHtml(error.message)}</div>`;
  }
}

async function renameSelectedChat() {
  if (!state.selectedChatId) {
    return;
  }
  const current = state.chats.find((chat) => chat.id === state.selectedChatId);
  const nextTitle = window.prompt("New chat title:", current?.title || "");
  if (!nextTitle || !nextTitle.trim()) {
    return;
  }

  const data = await jsonFetch(`/api/chats/${state.selectedChatId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title: nextTitle.trim() }),
  });

  state.chats = data.chats;
  if (state.activeChatId === data.chat.id) {
    syncHeader();
  }
  renderChats();
  elements.chatMenuDialog.close();
}

async function clearSelectedChat() {
  if (!state.selectedChatId) {
    return;
  }

  await jsonFetch(`/api/chats/${state.selectedChatId}/clear`, { method: "POST" });

  if (state.activeChatId === state.selectedChatId) {
    state.messages = [];
    renderMessages();
  }
  await refreshChatsList();
  elements.chatMenuDialog.close();
  showToast("Chat messages cleared.");
}

async function deleteSelectedChat() {
  if (!state.selectedChatId) {
    return;
  }

  const data = await jsonFetch(`/api/chats/${state.selectedChatId}`, { method: "DELETE" });
  state.chats = data.chats;

  if (state.activeChatId === state.selectedChatId) {
    state.activeChatId = null;
    state.messages = [];
    renderMessages();
    if (state.chats.length) {
      await loadChat(state.chats[0].id);
    } else {
      await createChat();
    }
  } else {
    renderChats();
    syncHeader();
  }

  elements.chatMenuDialog.close();
}

async function searchChats(query) {
  const data = await jsonFetch(`/api/search?q=${encodeURIComponent(query)}`);
  elements.searchResults.innerHTML = "";

  if (!data.chats.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state small";
    empty.textContent = "No matching chats yet.";
    elements.searchResults.appendChild(empty);
    return;
  }

  data.chats.forEach((result) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "search-result-card";
    const snippet = result.content ? result.content.slice(0, 140) : "";
    button.innerHTML = `
      <div class="search-result-title">${escapeHtml(result.chat_title || result.title || "Chat")}</div>
      <div class="search-result-snippet">${escapeHtml(snippet)}${snippet.length === 140 ? "..." : ""}</div>
    `;
    button.addEventListener("click", async () => {
      elements.searchDialog.close();
      elements.searchInput.value = "";
      elements.searchResults.innerHTML = "";
      await loadChat(result.chat_id || result.id);
      if (result.message_id) {
        const target = document.getElementById(`msg-${result.message_id}`);
        if (target) {
          target.scrollIntoView({ behavior: "smooth", block: "center" });
          target.classList.add("message-highlight");
          window.setTimeout(() => target.classList.remove("message-highlight"), 1800);
        }
      }
    });
    elements.searchResults.appendChild(button);
  });
}

async function savePinnedMemory() {
  if (!state.activeChatId) {
    return;
  }
  const pinnedMemory = elements.memoryInput?.value?.trim() || "";
  const data = await jsonFetch(`/api/chats/${state.activeChatId}/memory`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ pinned_memory: pinnedMemory }),
  });
  state.chats = data.chats;
  renderChats();
  elements.memoryDialog?.close();
  showToast("Pinned memory updated.");
}

function bindEvents() {
  elements.composerForm.addEventListener("submit", (event) => {
    sendMessage(event).catch((error) => showToast(error.message));
  });

  elements.newChatBtn.addEventListener("click", () => {
    createChat().catch((error) => showToast(error.message));
  });

  elements.uploadBtn.addEventListener("click", () => elements.uploadDialog.showModal());
  elements.closeUploadBtn.addEventListener("click", () => elements.uploadDialog.close());
  elements.uploadForm.addEventListener("submit", (event) => {
    submitUpload(event).catch((error) => {
      elements.uploadResult.textContent = error.message;
    });
  });

  elements.createCollectionBtn.addEventListener("click", () => {
    createCollection().catch((error) => {
      elements.uploadResult.textContent = error.message;
    });
  });

  elements.chatCollectionSelect?.addEventListener("change", (event) => {
    state.activeCollection = event.target.value;
    syncHeader();
    renderCollections();
  });

  elements.strictDocsToggle?.addEventListener("change", (event) => {
    state.strictDocuments = Boolean(event.target.checked);
  });

  elements.messageInput.addEventListener("input", autoResizeComposer);
  elements.messageInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      elements.composerForm.requestSubmit();
    }
  });

  elements.themeToggleBtn?.addEventListener("click", () => {
    const nextTheme = document.documentElement.getAttribute("data-theme") === "light" ? "dark" : "light";
    setTheme(nextTheme);
  });

  elements.sidebarToggleBtn?.addEventListener("click", () => {
    elements.sidebar.classList.toggle("collapsed");
    elements.appShell?.classList.toggle("sidebar-collapsed");
  });

  elements.openSearchBtn?.addEventListener("click", () => elements.searchDialog.showModal());
  elements.closeSearchBtn?.addEventListener("click", () => elements.searchDialog.close());
  elements.searchInput?.addEventListener("input", (event) => {
    const query = event.target.value.trim();
    if (!query) {
      elements.searchResults.innerHTML = "";
      return;
    }
    searchChats(query).catch((error) => showToast(error.message));
  });

  elements.closeChatMenuBtn?.addEventListener("click", () => elements.chatMenuDialog.close());
  elements.renameChatBtn?.addEventListener("click", () => {
    renameSelectedChat().catch((error) => showToast(error.message));
  });
  elements.clearChatBtn?.addEventListener("click", () => {
    clearSelectedChat().catch((error) => showToast(error.message));
  });
  elements.deleteChatBtn?.addEventListener("click", () => {
    deleteSelectedChat().catch((error) => showToast(error.message));
  });

  elements.memoryBtn?.addEventListener("click", () => {
    if (!state.activeChatId) {
      showToast("Create or open a chat first.");
      return;
    }
    elements.memoryDialog?.showModal();
  });
  elements.closeMemoryBtn?.addEventListener("click", () => elements.memoryDialog?.close());
  elements.saveMemoryBtn?.addEventListener("click", () => {
    savePinnedMemory().catch((error) => showToast(error.message));
  });
}

async function bootstrapApp() {
  bindEvents();
  autoResizeComposer();
  await refreshBootstrap();

  if (!state.doclingAvailable) {
    showToast("Docling is not installed in app/packages yet. Uploads will use the built-in fallback parser until it is installed.");
  }

  if (state.chats.length) {
    await loadChat(state.chats[0].id);
  } else {
    await createChat();
  }

  await refreshHealth();
  window.setInterval(() => {
    refreshHealth().catch(() => {
      // Quiet background refresh.
    });
  }, 4000);
}

window.addEventListener("DOMContentLoaded", () => {
  bootstrapApp().catch((error) => {
    showToast(error.message);
  });
});

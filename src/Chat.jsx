import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import api from "./api";
import MessageContent from "./MessageContent";
import "./Chat.css";

const MODES = {
  general: { label: "General AI", hint: "Ask anything" },
  tutor: { label: "Study Tutor", hint: "Learn from your material" },
};

let tempCounter = -1;

function Spinner({ size = 16 }) {
  return (
    <span className="pw-spinner" style={{ width: size, height: size }} />
  );
}

export default function Chat() {
  const [conversations, setConversations] = useState([]);
  const [activeId, setActiveId] = useState(null);
  const [messages, setMessages] = useState([]);
  const [mode, setMode] = useState(() => {
    try {
      const requested = new URLSearchParams(window.location.search).get("mode");
      return requested === "tutor" ? "tutor" : "general";
    } catch (_) {
      return "general";
    }
  });
  const [input, setInput] = useState("");
  const [isStreaming, setIsStreaming] = useState(false);
  const [loadingConvos, setLoadingConvos] = useState(true);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  const [showScrollDown, setShowScrollDown] = useState(false);
  const [editingId, setEditingId] = useState(null);
  const [editTitle, setEditTitle] = useState("");
  const [error, setError] = useState("");

  // Documents / RAG
  const [showDocs, setShowDocs] = useState(false);
  const [documents, setDocuments] = useState([]);
  const [uploading, setUploading] = useState(false);
  const [uploadMsg, setUploadMsg] = useState("");

  const abortRef = useRef(null);
  const scrollRef = useRef(null);
  const textareaRef = useRef(null);
  const atBottomRef = useRef(true);
  const streamingIdRef = useRef("streaming");

  const apiBase = api.base;

  // ---------- data loading ----------
  const loadConversations = useCallback(async () => {
    try {
      const list = await api.listConversations();
      setConversations(list || []);
    } catch (e) {
      // Non-fatal; show nothing
    } finally {
      setLoadingConvos(false);
    }
  }, []);

  const loadDocuments = useCallback(async () => {
    try {
      const list = await api.listDocuments();
      setDocuments(list || []);
    } catch (_) {
      /* ignore */
    }
  }, []);

  useEffect(() => {
    loadConversations();
    loadDocuments();
  }, [loadConversations, loadDocuments]);

  // ---------- scroll handling ----------
  const scrollToBottom = useCallback((smooth = false) => {
    const el = scrollRef.current;
    if (!el) return;
    el.scrollTo({ top: el.scrollHeight, behavior: smooth ? "smooth" : "auto" });
    atBottomRef.current = true;
    setShowScrollDown(false);
  }, []);

  const handleScroll = () => {
    const el = scrollRef.current;
    if (!el) return;
    const distance = el.scrollHeight - el.scrollTop - el.clientHeight;
    const near = distance < 90;
    atBottomRef.current = near;
    setShowScrollDown(!near);
  };

  useLayoutEffect(() => {
    if (atBottomRef.current) scrollToBottom(false);
  }, [messages, scrollToBottom]);

  // Auto-resize textarea
  useLayoutEffect(() => {
    const ta = textareaRef.current;
    if (!ta) return;
    ta.style.height = "auto";
    ta.style.height = Math.min(ta.scrollHeight, 200) + "px";
  }, [input]);

  // ---------- message helpers ----------
  const updateMessage = useCallback((id, updater) => {
    setMessages((prev) =>
      prev.map((m) =>
        m.id === id
          ? { ...m, ...(typeof updater === "function" ? updater(m) : updater) }
          : m
      )
    );
  }, []);

  const stopGeneration = () => {
    if (abortRef.current) abortRef.current.abort();
  };

  // ---------- conversation actions ----------
  const selectConversation = async (id) => {
    if (isStreaming) stopGeneration();
    if (id === activeId) {
      setSidebarOpen(false);
      return;
    }
    try {
      const detail = await api.getConversation(id);
      setActiveId(id);
      setMode(detail.mode || "general");
      setMessages(
        (detail.messages || []).map((m) => ({
          id: m.id,
          role: m.role,
          content: m.content,
          sources: [],
        }))
      );
      setError("");
      atBottomRef.current = true;
      setSidebarOpen(false);
      requestAnimationFrame(() => scrollToBottom(false));
    } catch (e) {
      setError(e.message);
    }
  };

  const newChat = () => {
    if (isStreaming) stopGeneration();
    setActiveId(null);
    setMessages([]);
    setError("");
    setSidebarOpen(false);
    setInput("");
    atBottomRef.current = true;
    requestAnimationFrame(() => textareaRef.current?.focus());
  };

  const deleteConversation = async (e, id) => {
    e.stopPropagation();
    if (!window.confirm("Delete this conversation?")) return;
    try {
      await api.deleteConversation(id);
      setConversations((prev) => prev.filter((c) => c.id !== id));
      if (id === activeId) newChat();
    } catch (err) {
      setError(err.message);
    }
  };

  const startRename = (e, conv) => {
    e.stopPropagation();
    setEditingId(conv.id);
    setEditTitle(conv.title);
  };

  const commitRename = async (id) => {
    const title = editTitle.trim();
    setEditingId(null);
    if (!title) return;
    try {
      await api.updateConversation(id, { title });
      setConversations((prev) =>
        prev.map((c) => (c.id === id ? { ...c, title } : c))
      );
    } catch (err) {
      setError(err.message);
    }
  };

  const changeMode = async (next) => {
    if (isStreaming) return;
    setMode(next);
    if (activeId) {
      try {
        await api.updateConversation(activeId, { mode: next });
        setConversations((prev) =>
          prev.map((c) => (c.id === activeId ? { ...c, mode: next } : c))
        );
      } catch (_) {
        /* non-fatal */
      }
    }
  };

  // ---------- sending ----------
  const sendMessage = async () => {
    const text = input.trim();
    if (!text || isStreaming) return;

    setError("");
    setInput("");

    const userMsg = { id: tempCounter--, role: "user", content: text, sources: [] };
    const aiId = streamingIdRef.current;
    const aiMsg = { id: aiId, role: "assistant", content: "", sources: [], pending: true };

    setMessages((prev) => {
      const base = prev.filter((m) => m.id !== aiId);
      return [...base, userMsg, aiMsg];
    });
    atBottomRef.current = true;
    setIsStreaming(true);

    const controller = new AbortController();
    abortRef.current = controller;

    try {
      await api.streamChat(
        { conversation_id: activeId, message: text, mode },
        {
          onMeta: (evt) => {
            if (evt.conversation_id && evt.conversation_id !== activeId) {
              setActiveId(evt.conversation_id);
            }
            if (evt.sources && evt.sources.length) {
              updateMessage(aiId, { sources: evt.sources });
            }
          },
          onChunk: (chunk) => {
            updateMessage(aiId, (m) => ({ content: m.content + chunk, pending: true }));
          },
          onDone: (evt) => {
            updateMessage(aiId, { id: evt.message_id, pending: false });
            streamingIdRef.current = "streaming";
          },
          onError: (evt) => {
            updateMessage(aiId, {
              content:
                (evt.message ? `**Error:** ${evt.message}\n\n` : "") +
                "The AI could not complete this response. Please try again.",
              pending: false,
              isError: true,
            });
            loadConversations();
          },
        },
        controller.signal
      );
    } catch (err) {
      if (err.name === "AbortError") {
        // Mark aborted generation as stopped.
        updateMessage(aiId, (m) => ({
          pending: false,
          stopped: true,
          content: m.content || "_Generation stopped._",
        }));
      } else {
        updateMessage(aiId, {
          content: `**Connection error:** ${err.message}`,
          pending: false,
          isError: true,
        });
        setError(err.message);
      }
    } finally {
      setIsStreaming(false);
      abortRef.current = null;
      loadConversations();
      textareaRef.current?.focus();
    }
  };

  const handleKeyDown = (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendMessage();
    }
  };

  // ---------- document upload ----------
  const onUpload = async (e) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    setUploading(true);
    setUploadMsg(`Uploading ${file.name}...`);
    try {
      const res = await api.uploadDocument(file, "General");
      setUploadMsg(res.message || "Document processed.");
      await loadDocuments();
    } catch (err) {
      setUploadMsg(`Upload failed: ${err.message}`);
    } finally {
      setUploading(false);
    }
  };

  const removeDoc = async (id) => {
    try {
      await api.deleteDocument(id);
      await loadDocuments();
    } catch (err) {
      setUploadMsg(`Delete failed: ${err.message}`);
    }
  };

  const activeConversation = conversations.find((c) => c.id === activeId);
  const headerTitle = activeConversation ? activeConversation.title : "New chat";
  const emptyState = messages.length === 0;

  return (
    <div className={`chat-app ${collapsed ? "sidebar-collapsed" : ""}`}>
      {/* Sidebar */}
      <aside className={`sidebar ${sidebarOpen ? "sidebar-open" : ""}`}>
        <div className="sidebar-top">
          <a href="/" className="chat-brand">
            <span className="brand-mark">P</span>
            <span className="chat-brand-text">
              prepwise<span className="brand-period">.</span>
            </span>
          </a>
          <button
            className="icon-btn close-sidebar"
            onClick={() => setSidebarOpen(false)}
            aria-label="Close sidebar"
          >
            ×
          </button>
        </div>

        <button className="new-chat-btn" onClick={newChat}>
          <span className="new-chat-plus">+</span> New chat
        </button>

        <div className="conv-list">
          <div className="conv-list-label">RECENT</div>
          {loadingConvos && <div className="conv-empty">Loading...</div>}
          {!loadingConvos && conversations.length === 0 && (
            <div className="conv-empty">No conversations yet</div>
          )}
          {conversations.map((conv) => (
            <div
              key={conv.id}
              className={`conv-item ${conv.id === activeId ? "active" : ""}`}
              onClick={() => selectConversation(conv.id)}
            >
              {editingId === conv.id ? (
                <input
                  className="conv-rename-input"
                  value={editTitle}
                  autoFocus
                  onClick={(e) => e.stopPropagation()}
                  onChange={(e) => setEditTitle(e.target.value)}
                  onBlur={() => commitRename(conv.id)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") commitRename(conv.id);
                    if (e.key === "Escape") setEditingId(null);
                  }}
                />
              ) : (
                <>
                  <span className="conv-title" title={conv.title}>
                    {conv.title}
                  </span>
                  <span className="conv-actions">
                    <button
                      className="conv-icon"
                      title="Rename"
                      onClick={(e) => startRename(e, conv)}
                    >
                      ✎
                    </button>
                    <button
                      className="conv-icon danger"
                      title="Delete"
                      onClick={(e) => deleteConversation(e, conv.id)}
                    >
                      ×
                    </button>
                  </span>
                </>
              )}
            </div>
          ))}
        </div>

        <div className="sidebar-footer">
          <button
            className="materials-btn"
            onClick={() => {
              setShowDocs(true);
              loadDocuments();
            }}
          >
            <span className="materials-dot" /> Study materials
            {documents.length > 0 && (
              <span className="materials-count">{documents.length}</span>
            )}
          </button>
          <a href="/" className="sidebar-home">
            ← Back to home
          </a>
        </div>
      </aside>

      {sidebarOpen && (
        <div className="sidebar-overlay" onClick={() => setSidebarOpen(false)} />
      )}

      {/* Main */}
      <div className="chat-main">
        <header className="chat-header">
          <button
            className="icon-btn menu-btn"
            onClick={() => setSidebarOpen(true)}
            aria-label="Open sidebar"
          >
            ≡
          </button>
          <button
            className="icon-btn collapse-btn"
            onClick={() => setCollapsed((c) => !c)}
            aria-label="Toggle sidebar"
            title="Toggle sidebar"
          >
            {collapsed ? "»" : "«"}
          </button>

          <div className="chat-header-title">{headerTitle}</div>

          <div className="mode-switch" role="tablist" aria-label="AI mode">
            {Object.entries(MODES).map(([key, m]) => (
              <button
                key={key}
                role="tab"
                aria-selected={mode === key}
                className={`mode-pill ${mode === key ? "active" : ""}`}
                onClick={() => changeMode(key)}
              >
                {m.label}
              </button>
            ))}
          </div>
        </header>

        <div className="chat-scroll" ref={scrollRef} onScroll={handleScroll}>
          <div className="chat-inner">
            {emptyState && (
              <div className="empty-state">
                <div className="empty-logo">✦</div>
                <h1>How can I help you study?</h1>
                <p className="empty-sub">
                  {mode === "tutor"
                    ? "Upload your material, then ask anything — I'll answer with page references."
                    : "Ask a question about code, concepts, math, writing and more."}
                </p>
                <div className="suggestion-grid">
                  {(mode === "tutor"
                    ? [
                        "Explain a difficult topic simply",
                        "Summarize my uploaded material",
                        "Generate MCQs with answers",
                        "Make quick revision notes",
                      ]
                    : [
                        "Explain how async/await works in JS",
                        "Write a Python function to reverse a list",
                        "What is the difference between SQL and NoSQL?",
                        "Give me a 7-day study plan template",
                      ]
                  ).map((s) => (
                    <button
                      key={s}
                      className="suggestion"
                      onClick={() => {
                        setInput(s);
                        textareaRef.current?.focus();
                      }}
                    >
                      {s}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {messages.map((m) => (
              <div
                key={m.id}
                className={`msg-row ${m.role === "user" ? "msg-user" : "msg-ai"}`}
              >
                {m.role === "assistant" && (
                  <div className="msg-avatar ai-avatar">✦</div>
                )}
                <div className={`msg-bubble ${m.role === "user" ? "bubble-user" : "bubble-ai"} ${m.isError ? "bubble-error" : ""}`}>
                  {m.role === "assistant" ? (
                    m.pending && !m.content ? (
                      <div className="typing">
                        <span className="typing-dot" />
                        <span className="typing-dot" />
                        <span className="typing-dot" />
                      </div>
                    ) : (
                      <MessageContent content={m.content} />
                    )
                  ) : (
                    <div className="user-text">{m.content}</div>
                  )}

                  {m.role === "assistant" &&
                    m.sources &&
                    m.sources.length > 0 && (
                      <div className="msg-sources">
                        <span className="sources-label">Sources:</span>
                        {m.sources.map((s, i) => (
                          <span
                            className="source-chip"
                            key={i}
                            title={`${s.filename} · page ${s.page}`}
                          >
                            {s.filename.length > 22
                              ? s.filename.slice(0, 20) + "…"
                              : s.filename}
                            <b> p.{s.page}</b>
                          </span>
                        ))}
                      </div>
                    )}

                  {m.stopped && (
                    <div className="stopped-note">Generation stopped</div>
                  )}
                </div>
              </div>
            ))}
          </div>
        </div>

        {showScrollDown && (
          <button className="scroll-down-btn" onClick={() => scrollToBottom(true)}>
            ↓
          </button>
        )}

        {/* Composer — always anchored to the bottom */}
        <div className="composer-wrap">
          {error && (
            <div className="chat-error" onClick={() => setError("")}>
              {error} <span className="chat-error-close">×</span>
            </div>
          )}
          <div className="composer">
            <textarea
              ref={textareaRef}
              className="composer-input"
              placeholder={
                mode === "tutor"
                  ? "Ask about your study material..."
                  : "Message Prepwise..."
              }
              value={input}
              rows={1}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={handleKeyDown}
            />
            {isStreaming ? (
              <button className="composer-send stop" onClick={stopGeneration}>
                ■ Stop
              </button>
            ) : (
              <button
                className="composer-send"
                onClick={sendMessage}
                disabled={!input.trim()}
              >
                ↑
              </button>
            )}
          </div>
          <div className="composer-hint">
            Enter to send · Shift + Enter for a new line
          </div>
        </div>
      </div>

      {/* Documents modal */}
      {showDocs && (
        <div className="modal-overlay" onClick={() => setShowDocs(false)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <div className="modal-head">
              <h2>Study materials</h2>
              <button className="icon-btn" onClick={() => setShowDocs(false)}>
                ×
              </button>
            </div>
            <p className="modal-sub">
              Upload PDFs to ground the Study Tutor in your own notes. Indexed
              documents are cited with page references.
            </p>

            <label className={`upload-box ${uploading ? "busy" : ""}`}>
              <input
                type="file"
                accept="application/pdf,.pdf"
                onChange={onUpload}
                disabled={uploading}
              />
              {uploading ? (
                <span>
                  <Spinner /> Processing…
                </span>
              ) : (
                <span>Click to upload a PDF</span>
              )}
            </label>

            {uploadMsg && <div className="upload-msg">{uploadMsg}</div>}

            <div className="doc-list">
              {documents.length === 0 && (
                <div className="doc-empty">No documents yet.</div>
              )}
              {documents.map((d) => (
                <div className="doc-item" key={d.id}>
                  <span className="doc-icon">PDF</span>
                  <div className="doc-meta">
                    <span className="doc-name" title={d.filename}>
                      {d.filename}
                    </span>
                    <span className="doc-sub">
                      {d.pages} pages · {d.chunk_count} chunks
                      {d.is_scanned ? " · scanned (OCR needed)" : ""}
                    </span>
                  </div>
                  <button
                    className="conv-icon danger"
                    title="Delete"
                    onClick={() => removeDoc(d.id)}
                  >
                    ×
                  </button>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
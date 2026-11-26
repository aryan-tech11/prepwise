
// Central API client for the Prepwise backend.

// Local development uses FastAPI directly.
// Production uses the same-domain /api route configured in Vercel.
const API_BASE = import.meta.env.DEV
  ? "http://127.0.0.1:8000"
  : "https://prepwise-grkh.vercel.app";

async function jsonFetch(path, options = {}) {
  const res = await fetch(`${API_BASE}${path}`, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });

  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const data = await res.json();
      detail = data.detail || data.error || detail;
    } catch (_) {
      // Ignore non-JSON error responses.
    }
    const err = new Error(detail);
    err.status = res.status;
    throw err;
  }

  if (res.status === 204) return null;
  return res.json();
}

export const api = {
  base: API_BASE,

  // Conversations
  listConversations: () => jsonFetch("/conversations"),
  getConversation: (id) => jsonFetch(`/conversations/${id}`),
  createConversation: (mode = "general", title) =>
    jsonFetch("/conversations", {
      method: "POST",
      body: JSON.stringify({ mode, title }),
    }),
  updateConversation: (id, patch) =>
    jsonFetch(`/conversations/${id}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    }),
  deleteConversation: (id) =>
    jsonFetch(`/conversations/${id}`, { method: "DELETE" }),

  // Chat
  chat: (payload) =>
    jsonFetch("/chat", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  // Documents
  listDocuments: () => jsonFetch("/documents"),
  deleteDocument: (id) =>
    jsonFetch(`/documents/${id}`, { method: "DELETE" }),

  uploadDocument: async (file, subject = "General", onProgress) => {
    const form = new FormData();
    form.append("file", file);
    form.append("subject", subject);

    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", `${API_BASE}/documents/upload`);

      if (xhr.upload && onProgress) {
        xhr.upload.onprogress = (e) => {
          if (e.lengthComputable) {
            onProgress(e.loaded / e.total);
          }
        };
      }

      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300) {
          try {
            resolve(JSON.parse(xhr.responseText));
          } catch (_) {
            reject(new Error("Invalid server response"));
          }
        } else {
          let msg = `Upload failed (${xhr.status})`;
          try {
            msg = JSON.parse(xhr.responseText).detail || msg;
          } catch (_) {
            // Ignore non-JSON error responses.
          }
          reject(new Error(msg));
        }
      };

      xhr.onerror = () =>
        reject(new Error("Network error during upload"));

      xhr.send(form);
    });
  },

  // Stream a chat response over SSE
  async streamChat(payload, handlers = {}, signal) {
    const res = await fetch(`${API_BASE}/chat/stream`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      signal,
    });

    if (!res.ok) {
      let detail = `Request failed (${res.status})`;
      try {
        const data = await res.json();
        detail = data.detail || data.error || detail;
      } catch (_) {
        // Ignore non-JSON error responses.
      }
      const err = new Error(detail);
      err.status = res.status;
      throw err;
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });

      let idx;
      while ((idx = buffer.indexOf("\n\n")) !== -1) {
        const rawEvent = buffer.slice(0, idx);
        buffer = buffer.slice(idx + 2);

        const line = rawEvent
          .split("\n")
          .find((l) => l.startsWith("data:"));

        if (!line) continue;

        const jsonStr = line.slice(5).trim();
        if (!jsonStr) continue;

        let evt;
        try {
          evt = JSON.parse(jsonStr);
        } catch (_) {
          continue;
        }

        if (evt.type === "meta" && handlers.onMeta) {
          handlers.onMeta(evt);
        } else if (evt.type === "chunk" && handlers.onChunk) {
          handlers.onChunk(evt.text);
        } else if (evt.type === "done" && handlers.onDone) {
          handlers.onDone(evt);
        } else if (evt.type === "error" && handlers.onError) {
          handlers.onError(evt);
        }
      }
    }
  },

  // Subjects
  listSubjects: () => jsonFetch("/subjects"),

  // Study plans
  listStudyPlans: () => jsonFetch("/study-plans"),
  getStudyPlan: (id) => jsonFetch(`/study-plans/${id}`),
  generateStudyPlan: (payload) =>
    jsonFetch("/study-plans/generate", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updatePlanTask: (planId, taskId, patch) =>
    jsonFetch(`/study-plans/${planId}/tasks/${taskId}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    }),

  // Quizzes
  listQuizzes: () => jsonFetch("/quizzes"),
  generateQuiz: (subject, topic) =>
    jsonFetch("/quizzes", {
      method: "POST",
      body: JSON.stringify({ subject, topic }),
    }),
  submitQuiz: (attemptId, answers) =>
    jsonFetch(`/quizzes/${attemptId}/submit`, {
      method: "POST",
      body: JSON.stringify({ answers }),
    }),

  // Performance
  getPerformance: () => jsonFetch("/performance"),

  // Simplified learning
  simplify: (payload) =>
    jsonFetch("/simplify", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  // Smart rescheduling
  reschedule: (planId, missedTaskIds) =>
    jsonFetch("/study-reschedule", {
      method: "POST",
      body: JSON.stringify({
        plan_id: planId,
        missed_task_ids: missedTaskIds,
      }),
    }),
};

export default api;

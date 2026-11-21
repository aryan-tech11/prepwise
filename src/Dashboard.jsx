import { useCallback, useEffect, useMemo, useState } from "react";
import api from "./api";
import MessageContent from "./MessageContent";
import "./Dashboard.css";

const TABS = [
  { key: "overview", icon: "✦", label: "AI Study Planner" },
  { key: "learn", icon: "▤", label: "Simplified Learning" },
  { key: "doubt", icon: "◎", label: "AI Doubt Assistant" },
  { key: "quiz", icon: "✓", label: "Daily Practice Quiz" },
  { key: "performance", icon: "▥", label: "Performance Tracking" },
  { key: "reschedule", icon: "↻", label: "Smart Rescheduling" },
];

function localDateStr(d = new Date()) {
  const off = d.getTimezoneOffset();
  const local = new Date(d.getTime() - off * 60000);
  return local.toISOString().slice(0, 10);
}

function formatMinutes(mins) {
  const m = Number(mins) || 0;
  const h = Math.floor(m / 60);
  const r = m % 60;
  if (h && r) return `${h}h ${r}m`;
  if (h) return `${h}h`;
  return `${r}m`;
}

function daysLeft(dateStr) {
  if (!dateStr) return null;
  const target = new Date(dateStr + "T00:00:00");
  const now = new Date(localDateStr() + "T00:00:00");
  return Math.round((target - now) / (1000 * 60 * 60 * 24));
}

function formatDate(dateStr) {
  if (!dateStr) return "No date";
  const d = new Date(dateStr + "T00:00:00");
  if (Number.isNaN(d.getTime())) return dateStr;
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

const TYPE_LABEL = { study: "Study", revision: "Revision", quiz: "Quiz" };

export default function Dashboard({ theme, onToggleTheme }) {
  const [tab, setTab] = useState("overview");
  const [plan, setPlan] = useState(null);
  const [documents, setDocuments] = useState([]);
  const [perf, setPerf] = useState(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [taskBusy, setTaskBusy] = useState(null);

  // Simplified learning state
  const [material, setMaterial] = useState("");
  const [learnTopic, setLearnTopic] = useState("");
  const [learnAnswer, setLearnAnswer] = useState("");
  const [learnStyle, setLearnStyle] = useState("");
  const [learnLoading, setLearnLoading] = useState(false);
  const [learnError, setLearnError] = useState("");

  // Quiz state
  const [quizSubject, setQuizSubject] = useState("");
  const [quizTopic, setQuizTopic] = useState("");
  const [quiz, setQuiz] = useState(null);
  const [quizAnswers, setQuizAnswers] = useState({});
  const [quizResult, setQuizResult] = useState(null);
  const [quizLoading, setQuizLoading] = useState(false);
  const [quizError, setQuizError] = useState("");

  // Reschedule state
  const [missed, setMissed] = useState([]);
  const [reschedLoading, setReschedLoading] = useState(false);
  const [reschedError, setReschedError] = useState("");
  const [reschedResult, setReschedResult] = useState(null);

  const loadAll = useCallback(async () => {
    try {
      const [plans, docs, performance] = await Promise.all([
        api.listStudyPlans(),
        api.listDocuments().catch(() => []),
        api.getPerformance().catch(() => null),
      ]);
      const list = Array.isArray(plans) ? plans : [];
      const active = list.find((p) => p.is_active) || list[0] || null;
      setPlan(active);
      setDocuments(Array.isArray(docs) ? docs : []);
      setPerf(performance);
      if (active && active.subjects.length) {
        setQuizSubject((prev) => prev || active.subjects[0].subject_name);
        setMaterial((prev) => prev || `subject:${active.subjects[0].subject_name}`);
      }
      setLoadError("");
    } catch (err) {
      setLoadError(err.message || "Could not load your dashboard.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  const allTasks = useMemo(() => {
    if (!plan) return [];
    const out = [];
    for (const sub of plan.subjects) {
      for (const t of sub.tasks || []) {
        out.push({ ...t, subjectName: sub.subject_name, examDate: sub.exam_date });
      }
    }
    return out;
  }, [plan]);

  const today = localDateStr();
  const completedTasks = allTasks.filter((t) => t.is_completed).length;
  const totalTasks = allTasks.length;
  const overallPct = totalTasks ? Math.round((completedTasks / totalTasks) * 100) : 0;

  const todayTasks = allTasks.filter((t) => t.due_date === today);
  const upcoming = allTasks
    .filter((t) => !t.is_completed)
    .sort((a, b) => (a.due_date || "9999").localeCompare(b.due_date || "9999"))
    .slice(0, 6);
  const focusTasks = todayTasks.length ? todayTasks : upcoming;

  const materialOptions = useMemo(() => {
    const opts = [];
    if (plan) {
      for (const s of plan.subjects) {
        opts.push({ value: `subject:${s.subject_name}`, label: `${s.subject_name} · subject` });
      }
    }
    for (const d of documents) {
      opts.push({ value: `doc:${d.id}`, label: `${d.filename} · PDF` });
    }
    return opts;
  }, [plan, documents]);

  const toggleTask = async (task) => {
    if (!plan) return;
    setTaskBusy(task.id);
    try {
      await api.updatePlanTask(plan.id, task.id, { is_completed: !task.is_completed });
      await loadAll();
    } catch (err) {
      setLoadError(err.message || "Could not update the task.");
    } finally {
      setTaskBusy(null);
    }
  };

  const runSimplify = async (style) => {
    setLearnLoading(true);
    setLearnStyle(style);
    setLearnError("");
    setLearnAnswer("");
    const payload = { style, topic: learnTopic.trim() };
    if (material.startsWith("subject:")) payload.subject = material.slice(8);
    else if (material.startsWith("doc:")) payload.document_id = Number(material.slice(4));
    try {
      const res = await api.simplify(payload);
      setLearnAnswer(res.answer || "No response.");
    } catch (err) {
      setLearnError(err.message || "Could not generate an explanation.");
    } finally {
      setLearnLoading(false);
    }
  };

  const generateQuiz = async () => {
    setQuizLoading(true);
    setQuizError("");
    setQuiz(null);
    setQuizResult(null);
    setQuizAnswers({});
    try {
      const res = await api.generateQuiz(quizSubject, quizTopic.trim() || quizSubject);
      setQuiz(res);
    } catch (err) {
      setQuizError(err.message || "Could not generate a quiz.");
    } finally {
      setQuizLoading(false);
    }
  };

  const submitQuiz = async () => {
    if (!quiz) return;
    setQuizLoading(true);
    setQuizError("");
    const answers = quiz.questions.map((q) => ({
      question_id: q.id,
      user_answer: quizAnswers[q.id] || "",
    }));
    try {
      const res = await api.submitQuiz(quiz.id, answers);
      setQuizResult(res);
      await loadAll();
    } catch (err) {
      setQuizError(err.message || "Could not submit your quiz.");
    } finally {
      setQuizLoading(false);
    }
  };

  const runReschedule = async () => {
    if (!plan) return;
    setReschedLoading(true);
    setReschedError("");
    setReschedResult(null);
    try {
      const res = await api.reschedule(plan.id, missed);
      setReschedResult(res);
      setMissed([]);
      await loadAll();
    } catch (err) {
      setReschedError(err.message || "Could not reschedule your plan.");
    } finally {
      setReschedLoading(false);
    }
  };

  const selectOverdue = () => {
    const overdue = allTasks
      .filter((t) => !t.is_completed && t.due_date && t.due_date < today)
      .map((t) => t.id);
    setMissed(overdue);
  };

  const toggleMissed = (id) => {
    setMissed((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  const nav = (key) => setTab(key);

  if (loading) {
    return (
      <div className="dash-app dash-loading-screen">
        <div className="dash-spinner" />
        <p>Loading your study dashboard…</p>
      </div>
    );
  }

  const sidebar = (
    <aside className="dash-sidebar">
      <a href="/" className="dash-brand">
        <span className="brand-mark">P</span>
        <span>
          prepwise<span className="brand-period">.</span>
        </span>
      </a>

      <nav className="dash-nav">
        {TABS.map((t) => (
          <button
            key={t.key}
            className={`dash-nav-item ${tab === t.key ? "active" : ""}`}
            onClick={() => nav(t.key)}
          >
            <span className="dash-nav-icon">{t.icon}</span>
            <span>{t.label}</span>
          </button>
        ))}
      </nav>

      <div className="dash-sidebar-footer">
        <a href="/chat" className="dash-side-link">
          ✦ AI Chat
        </a>
        <a href="/study" className="dash-side-link">
          ↥ New study plan
        </a>
      </div>
    </aside>
  );

  return (
    <div className="dash-app">
      {sidebar}
      <main className="dash-main">
        <header className="dash-header">
          <div>
            <span className="dash-eyebrow">YOUR STUDY DASHBOARD</span>
            <h1>{plan ? plan.title : "Prepwise"}</h1>
          </div>
          <div className="dash-header-actions">
            <a href="/chat" className="dash-btn ghost">
              AI Chat
            </a>
            <button className="dash-theme" onClick={onToggleTheme} aria-label="Toggle theme">
              {theme === "dark" ? "☼" : "☾"}
            </button>
          </div>
        </header>

        {loadError && <div className="dash-alert error">{loadError}</div>}

        <div className="dash-content">
          {!plan && (
            <div className="dash-empty">
              <h2>No study plan yet</h2>
              <p>Create a plan from your subjects and materials to unlock your dashboard.</p>
              <a href="/study" className="dash-btn primary">
                Build my study plan
              </a>
            </div>
          )}

          {plan && tab === "overview" && (
            <Overview
              plan={plan}
              overallPct={overallPct}
              completedTasks={completedTasks}
              totalTasks={totalTasks}
              perf={perf}
              focusTasks={focusTasks}
              todayTasks={todayTasks}
              taskBusy={taskBusy}
              onToggleTask={toggleTask}
              onGoTo={nav}
            />
          )}

          {plan && tab === "learn" && (
            <SimplifiedLearning
              materialOptions={materialOptions}
              material={material}
              setMaterial={setMaterial}
              topic={learnTopic}
              setTopic={setLearnTopic}
              answer={learnAnswer}
              activeStyle={learnStyle}
              loading={learnLoading}
              error={learnError}
              onRun={runSimplify}
            />
          )}

          {tab === "doubt" && (
            <DoubtAssistant documents={documents} />
          )}

          {plan && tab === "quiz" && (
            <QuizFeature
              subjects={plan.subjects}
              subject={quizSubject}
              setSubject={setQuizSubject}
              topic={quizTopic}
              setTopic={setQuizTopic}
              quiz={quiz}
              answers={quizAnswers}
              setAnswers={setQuizAnswers}
              result={quizResult}
              loading={quizLoading}
              error={quizError}
              onGenerate={generateQuiz}
              onSubmit={submitQuiz}
            />
          )}

          {tab === "performance" && <Performance perf={perf} onRefresh={loadAll} />}

          {plan && tab === "reschedule" && (
            <Reschedule
              plan={plan}
              tasks={allTasks}
              missed={missed}
              onToggle={toggleMissed}
              onSelectOverdue={selectOverdue}
              onRun={runReschedule}
              loading={reschedLoading}
              error={reschedError}
              result={reschedResult}
            />
          )}
        </div>
      </main>
    </div>
  );
}

function Overview({ plan, overallPct, completedTasks, totalTasks, perf, focusTasks, todayTasks, taskBusy, onToggleTask, onGoTo }) {
  const subjects = plan.subjects || [];
  return (
    <div className="dash-grid">
      <div className="dash-stats">
        <div className="dash-stat">
          <span>Study progress</span>
          <strong>{overallPct}%</strong>
          <div className="dash-track">
            <i style={{ width: `${overallPct}%` }} />
          </div>
        </div>
        <div className="dash-stat">
          <span>Tasks completed</span>
          <strong>
            {completedTasks}<small> / {totalTasks}</small>
          </strong>
        </div>
        <div className="dash-stat">
          <span>Quizzes taken</span>
          <strong>{perf?.total_quizzes ?? 0}</strong>
        </div>
        <div className="dash-stat">
          <span>Average score</span>
          <strong>{Math.round(perf?.average_percentage ?? 0)}%</strong>
        </div>
      </div>

      <div className="dash-two-col">
        <section className="dash-panel">
          <div className="dash-panel-head">
            <div>
              <span className="dash-eyebrow">TODAY'S FOCUS</span>
              <h2>{todayTasks.length ? "Today's tasks" : "Up next"}</h2>
            </div>
            <span className="dash-daily">{formatMinutes(plan.daily_availability_minutes)} / day</span>
          </div>

          {focusTasks.length === 0 && (
            <div className="dash-empty-inline">All tasks complete. Great work!</div>
          )}

          <div className="dash-task-list">
            {focusTasks.map((task) => (
              <div className={`dash-task ${task.is_completed ? "done" : ""}`} key={task.id}>
                <button
                  className={`dash-task-check ${task.is_completed ? "checked" : ""}`}
                  onClick={() => onToggleTask(task)}
                  disabled={taskBusy === task.id}
                  aria-label={task.is_completed ? "Mark incomplete" : "Mark complete"}
                >
                  {task.is_completed ? "✓" : ""}
                </button>
                <div className="dash-task-body">
                  <b>{task.task_title}</b>
                  <small>
                    {task.subjectName} · {TYPE_LABEL[task.task_type] || task.task_type}
                    {task.due_date ? ` · ${formatDate(task.due_date)}` : ""}
                  </small>
                </div>
                <span className={`dash-tag ${task.task_type}`}>
                  {TYPE_LABEL[task.task_type] || task.task_type}
                </span>
              </div>
            ))}
          </div>
        </section>

        <section className="dash-panel">
          <div className="dash-panel-head">
            <div>
              <span className="dash-eyebrow">YOUR SUBJECTS</span>
              <h2>Subjects & exams</h2>
            </div>
          </div>
          <div className="dash-subject-list">
            {subjects.map((s) => {
              const done = (s.tasks || []).filter((t) => t.is_completed).length;
              const total = (s.tasks || []).length;
              const pct = total ? Math.round((done / total) * 100) : 0;
              const dl = daysLeft(s.exam_date);
              return (
                <div className="dash-subject" key={s.id}>
                  <div className="dash-subject-top">
                    <b>{s.subject_name}</b>
                    <span className={`dash-exam ${dl !== null && dl <= 3 ? "soon" : ""}`}>
                      {formatDate(s.exam_date)}
                      {dl !== null ? ` · ${dl <= 0 ? "today" : `${dl}d left`}` : ""}
                    </span>
                  </div>
                  <div className="dash-track small">
                    <i style={{ width: `${pct}%` }} />
                  </div>
                  <small className="dash-subject-meta">
                    {done}/{total} tasks · {formatMinutes(s.allocated_minutes)} planned
                    {s.pages_analyzed ? ` · ${s.pages_analyzed} pages` : ""}
                  </small>
                </div>
              );
            })}
          </div>
          <div className="dash-quick-links">
            <button className="dash-btn ghost" onClick={() => onGoTo("quiz")}>
              Take a quiz
            </button>
            <button className="dash-btn ghost" onClick={() => onGoTo("reschedule")}>
              Reschedule
            </button>
          </div>
        </section>
      </div>
    </div>
  );
}

function SimplifiedLearning({ materialOptions, material, setMaterial, topic, setTopic, answer, activeStyle, loading, error, onRun }) {
  const styles = [
    { key: "explain", label: "Explain simply" },
    { key: "example", label: "Give examples" },
    { key: "keypoints", label: "Key points" },
    { key: "summarize", label: "Summarize material" },
  ];
  return (
    <div className="dash-panel wide">
      <div className="dash-panel-head">
        <div>
          <span className="dash-eyebrow">SIMPLIFIED LEARNING</span>
          <h2>Understand it your way</h2>
        </div>
      </div>
      <p className="dash-muted">
        Pick a subject or uploaded PDF, then ask for a simpler explanation, examples or key points.
      </p>

      <div className="dash-form-row">
        <label className="dash-field">
          <span>Study material</span>
          <select value={material} onChange={(e) => setMaterial(e.target.value)}>
            {materialOptions.length === 0 && <option value="">No materials yet</option>}
            {materialOptions.map((o) => (
              <option value={o.value} key={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </label>
        <label className="dash-field">
          <span>Topic (optional)</span>
          <input
            type="text"
            placeholder="e.g. linked lists"
            value={topic}
            onChange={(e) => setTopic(e.target.value)}
          />
        </label>
      </div>

      <div className="dash-style-buttons">
        {styles.map((s) => (
          <button
            key={s.key}
            className={`dash-btn ${activeStyle === s.key ? "primary" : "ghost"}`}
            onClick={() => onRun(s.key)}
            disabled={loading}
          >
            {s.label}
          </button>
        ))}
      </div>

      {error && <div className="dash-alert error">{error}</div>}
      {loading && (
        <div className="dash-inline-loading">
          <span className="dash-spinner small" /> Prepwise is thinking…
        </div>
      )}
      {answer && !loading && (
        <div className="dash-answer">
          <MessageContent content={answer} />
        </div>
      )}
    </div>
  );
}

function DoubtAssistant({ documents }) {
  return (
    <div className="dash-panel wide">
      <div className="dash-panel-head">
        <div>
          <span className="dash-eyebrow">AI DOUBT ASSISTANT</span>
          <h2>Ask anything, any time</h2>
        </div>
      </div>
      <p className="dash-muted">
        Your doubts are answered in the AI chat. General AI handles any subject; Study Tutor
        grounds answers in your uploaded materials with page references. Your conversation
        history is preserved.
      </p>

      <div className="dash-mode-cards">
        <a className="dash-mode-card" href="/chat?mode=general">
          <div className="dash-mode-icon blue">◎</div>
          <h3>General AI</h3>
          <p>Ask about code, concepts, math, writing and more.</p>
          <span className="dash-mode-cta">Open General AI →</span>
        </a>
        <a className="dash-mode-card" href="/chat?mode=tutor">
          <div className="dash-mode-icon violet">✦</div>
          <h3>Study Tutor</h3>
          <p>Learn from your {documents.length} uploaded material{documents.length === 1 ? "" : "s"} with citations.</p>
          <span className="dash-mode-cta">Open Study Tutor →</span>
        </a>
      </div>
    </div>
  );
}

function QuizFeature({ subjects, subject, setSubject, topic, setTopic, quiz, answers, setAnswers, result, loading, error, onGenerate, onSubmit }) {
  const setAnswer = (qid, letter) => setAnswers((prev) => ({ ...prev, [qid]: letter }));
  const letters = "ABCDEFG";

  return (
    <div className="dash-panel wide">
      <div className="dash-panel-head">
        <div>
          <span className="dash-eyebrow">DAILY PRACTICE QUIZ</span>
          <h2>Test your recall</h2>
        </div>
      </div>

      {!quiz && (
        <>
          <p className="dash-muted">
            Generate a 5-question quiz from your materials. Choose a subject and optionally a topic.
          </p>
          <div className="dash-form-row">
            <label className="dash-field">
              <span>Subject</span>
              <select value={subject} onChange={(e) => setSubject(e.target.value)}>
                {subjects.map((s) => (
                  <option key={s.id} value={s.subject_name}>
                    {s.subject_name}
                  </option>
                ))}
              </select>
            </label>
            <label className="dash-field">
              <span>Topic (optional)</span>
              <input
                type="text"
                placeholder="e.g. normalization"
                value={topic}
                onChange={(e) => setTopic(e.target.value)}
              />
            </label>
          </div>
          <button className="dash-btn primary" onClick={onGenerate} disabled={loading}>
            {loading ? "Generating quiz…" : "Generate quiz"}
          </button>
        </>
      )}

      {error && <div className="dash-alert error">{error}</div>}

      {quiz && !result && (
        <div className="dash-quiz">
          {quiz.questions.map((q, idx) => (
            <div className="dash-question" key={q.id}>
              <p>
                <b>Q{idx + 1}.</b> {q.question_text}
              </p>
              <div className="dash-options">
                {q.options.map((opt, i) => {
                  const letter = letters[i];
                  const selected = answers[q.id] === letter;
                  return (
                    <label key={letter} className={`dash-option ${selected ? "selected" : ""}`}>
                      <input
                        type="radio"
                        name={`q-${q.id}`}
                        checked={selected}
                        onChange={() => setAnswer(q.id, letter)}
                      />
                      <span className="dash-option-letter">{letter}</span>
                      <span>{opt}</span>
                    </label>
                  );
                })}
              </div>
            </div>
          ))}
          <button className="dash-btn primary" onClick={onSubmit} disabled={loading}>
            {loading ? "Submitting…" : "Submit answers"}
          </button>
        </div>
      )}

      {result && (
        <div className="dash-quiz-result">
          <div className="dash-score">
            Score: <strong>{result.score}</strong> / {result.total_questions} ({result.percentage}%)
          </div>
          {result.questions.map((q, idx) => (
            <div className={`dash-question ${q.is_correct ? "correct" : "incorrect"}`} key={q.id}>
              <p>
                <b>Q{idx + 1}.</b> {q.question_text}
              </p>
              <ul className="dash-recap">
                {q.options.map((opt, i) => {
                  const letter = letters[i];
                  const isCorrect = letter === (q.correct_answer || "").trim().toUpperCase();
                  const isUser = letter === (q.user_answer || "").trim().toUpperCase();
                  return (
                    <li key={letter} className={`${isCorrect ? "right" : ""} ${isUser ? "picked" : ""}`}>
                      {letter}. {opt}
                      {isCorrect ? " ✓" : ""}
                      {isUser && !isCorrect ? " ✗ (your answer)" : ""}
                    </li>
                  );
                })}
              </ul>
              {q.explanation && <p className="dash-explain">{q.explanation}</p>}
            </div>
          ))}
          <button className="dash-btn ghost" onClick={onGenerate} disabled={loading}>
            Take another quiz
          </button>
        </div>
      )}
    </div>
  );
}

function Performance({ perf, onRefresh }) {
  if (!perf) {
    return <div className="dash-panel wide"><div className="dash-empty-inline">Loading performance…</div></div>;
  }
  return (
    <div className="dash-panel wide">
      <div className="dash-panel-head">
        <div>
          <span className="dash-eyebrow">PERFORMANCE TRACKING</span>
          <h2>How you're doing</h2>
        </div>
        <button className="dash-btn ghost" onClick={onRefresh}>
          Refresh
        </button>
      </div>

      <div className="dash-stats">
        <div className="dash-stat">
          <span>Quizzes taken</span>
          <strong>{perf.total_quizzes}</strong>
        </div>
        <div className="dash-stat">
          <span>Average score</span>
          <strong>{Math.round(perf.average_percentage)}%</strong>
        </div>
        <div className="dash-stat">
          <span>Tasks completed</span>
          <strong>
            {perf.completed_tasks}<small> / {perf.total_tasks}</small>
          </strong>
        </div>
        <div className="dash-stat">
          <span>Tasks pending</span>
          <strong>{perf.pending_tasks}</strong>
        </div>
      </div>

      <div className="dash-two-col">
        <section>
          <h3 className="dash-subhead">Subject progress</h3>
          {perf.subject_progress.length === 0 && (
            <div className="dash-empty-inline">No subject progress yet.</div>
          )}
          {perf.subject_progress.map((s) => (
            <div className="dash-subject" key={s.subject}>
              <div className="dash-subject-top">
                <b>{s.subject}</b>
                <span>{s.percent}%</span>
              </div>
              <div className="dash-track small">
                <i style={{ width: `${s.percent}%` }} />
              </div>
              <small className="dash-subject-meta">
                {s.completed}/{s.total} tasks · exam {formatDate(s.exam_date)}
              </small>
            </div>
          ))}
        </section>

        <section>
          <h3 className="dash-subhead">Topics needing improvement</h3>
          {perf.weak_topics.length === 0 ? (
            <div className="dash-empty-inline">
              No weak topics yet — take a quiz to see insights.
            </div>
          ) : (
            <ul className="dash-weak">
              {perf.weak_topics.map((w) => (
                <li key={`${w.subject}-${w.topic}`}>
                  <span>{w.topic}</span>
                  <small>{w.subject} · {w.missed} missed</small>
                </li>
              ))}
            </ul>
          )}

          <h3 className="dash-subhead">Recent activity</h3>
          {perf.recent_activity.length === 0 ? (
            <div className="dash-empty-inline">No activity yet.</div>
          ) : (
            <ul className="dash-activity">
              {perf.recent_activity.map((a, i) => (
                <li key={i}>
                  <span className={`dash-act-icon ${a.type}`}>{a.type === "quiz" ? "✓" : "✦"}</span>
                  <div>
                    <b>{a.topic}</b>
                    <small>
                      {a.subject}
                      {a.type === "quiz" ? ` · score ${a.score}/${a.total}` : " · task completed"}
                    </small>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </div>
  );
}

function Reschedule({ plan, tasks, missed, onToggle, onSelectOverdue, onRun, loading, error, result }) {
  const incomplete = tasks
    .filter((t) => !t.is_completed)
    .sort((a, b) => (a.due_date || "9999").localeCompare(b.due_date || "9999"));

  return (
    <div className="dash-panel wide">
      <div className="dash-panel-head">
        <div>
          <span className="dash-eyebrow">SMART RESCHEDULING</span>
          <h2>Missed something? Let's adjust.</h2>
        </div>
      </div>
      <p className="dash-muted">
        Select the tasks you missed or couldn't finish. Prepwise re-spreads your pending work
        across the remaining days and protects the final days before each exam for revision.
      </p>

      <div className="dash-resched-actions">
        <button className="dash-btn ghost" onClick={onSelectOverdue}>
          Select overdue tasks
        </button>
        <span className="dash-muted">{missed.length} selected</span>
      </div>

      {incomplete.length === 0 && (
        <div className="dash-empty-inline">Nothing pending — your plan is on track.</div>
      )}

      <div className="dash-resched-list">
        {incomplete.map((t) => (
          <label className={`dash-resched-item ${missed.includes(t.id) ? "selected" : ""}`} key={t.id}>
            <input
              type="checkbox"
              checked={missed.includes(t.id)}
              onChange={() => onToggle(t.id)}
            />
            <div>
              <b>{t.task_title}</b>
              <small>
                {t.subjectName} · {TYPE_LABEL[t.task_type] || t.task_type} · due{" "}
                {formatDate(t.due_date)}
              </small>
            </div>
          </label>
        ))}
      </div>

      {error && <div className="dash-alert error">{error}</div>}
      {result && (
        <div className="dash-alert success">
          Adjusted your schedule — {result.rescheduled_task_ids.length} task(s) moved,{" "}
          {result.protected_revision_days} revision day(s) protected.
        </div>
      )}

      <button
        className="dash-btn primary"
        onClick={onRun}
        disabled={loading || missed.length === 0}
      >
        {loading ? "Rescheduling…" : "Generate adjusted schedule"}
      </button>
    </div>
  );
}


import { useEffect, useState } from "react";
import Login from "./Login";
import StudyDetails from "./StudyDetails";
import Chat from "./Chat";
import Dashboard from "./Dashboard";
import api from "./api";

const features = [
  {
    icon: "✦",
    title: "AI Study Planner",
    description:
      "Turn your exam dates, subjects and study hours into a realistic day-by-day study plan.",
    tone: "blue",
  },
  {
    icon: "▤",
    title: "Simplified Learning",
    description:
      "Understand difficult topics with simple explanations, examples and important key points.",
    tone: "violet",
  },
  {
    icon: "◎",
    title: "AI Doubt Assistant",
    description:
      "Ask questions and get helpful answers based on your uploaded study materials.",
    tone: "blue",
  },
  {
    icon: "✓",
    title: "Daily Practice Quiz",
    description:
      "Test your knowledge with daily quizzes, instant feedback and answer explanations.",
    tone: "violet",
  },
  {
    icon: "▥",
    title: "Performance Tracking",
    description:
      "Track your quiz scores, learning progress and topics that need more attention.",
    tone: "blue",
  },
  {
    icon: "↻",
    title: "Smart Rescheduling",
    description:
      "Missed a study task? Prepwise adjusts your plan while protecting revision time.",
    tone: "violet",
  },
];

function App() {
  const [theme, setTheme] = useState(() => {
    return localStorage.getItem("prepwise-theme") || "dark";
  });

  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [hasPlan, setHasPlan] = useState(false);

  const pathname = window.location.pathname;
  const isStudyPage = pathname === "/study";
  const isLoginPage = pathname === "/login";
  const isChatPage = pathname === "/chat";

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("prepwise-theme", theme);
  }, [theme]);

  useEffect(() => {
    if (isStudyPage || isLoginPage || isChatPage) return undefined;
    let cancelled = false;
    api
      .listStudyPlans()
      .then((plans) => {
        if (cancelled) return;
        const list = Array.isArray(plans) ? plans : [];
        setHasPlan(list.some((p) => p.is_active && (p.subjects || []).length > 0));
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [isStudyPage, isLoginPage, isChatPage]);

  const toggleTheme = () =>
    setTheme((current) => current === "dark" ? "light" : "dark");

  if (isChatPage) return <Chat />;
  if (isStudyPage) return <StudyDetails />;
  if (isLoginPage) return <Login />;
  if (hasPlan) return <Dashboard theme={theme} onToggleTheme={toggleTheme} />;

  return (
    <div className="app-shell">
      <header className="site-header">
        <a className="brand" href="#home" aria-label="Prepwise home">
          <span className="brand-mark">P</span>
          <span>prepwise<span className="brand-period">.</span></span>
        </a>

        <button
          className="mobile-menu-button"
          aria-label="Toggle navigation"
          aria-expanded={mobileMenuOpen}
          onClick={() => setMobileMenuOpen((open) => !open)}
        >
          {mobileMenuOpen ? "✕" : "☰"}
        </button>

        <nav className={`nav-links ${mobileMenuOpen ? "nav-open" : ""}`}>
          <a href="#features" onClick={() => setMobileMenuOpen(false)}>Features</a>
          <a href="#how-it-works" onClick={() => setMobileMenuOpen(false)}>How it works</a>
          <a href="/chat">AI Chat</a>
          <a href="/study">Study Planner</a>
          <a href="#about" onClick={() => setMobileMenuOpen(false)}>About</a>
        </nav>

        <div className="header-actions">
          <button
            className="theme-toggle"
            onClick={toggleTheme}
            aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} mode`}
          >
            <span>{theme === "dark" ? "☼" : "☾"}</span>
            <span className="theme-label">
              {theme === "dark" ? "Light mode" : "Dark mode"}
            </span>
          </button>

          <a className="login-link" href="/login">Log in</a>
          <a className="button button-small button-primary" href="/study">
            Get started <span>↗</span>
          </a>
        </div>
      </header>

      <main>
        <section className="hero section-wrap" id="home">
          <div className="hero-copy">
            <div className="eyebrow">
              <span className="eyebrow-dot"></span>
              YOUR PERSONAL AI STUDY COMPANION
            </div>

            <h1>Make every study session <span>count.</span></h1>

            <p className="hero-description">
              Upload your notes, set your exam dates, and let Prepwise turn
              everything into a clear plan you can actually follow.
            </p>

            <div className="hero-actions">
              <a className="button button-primary button-large" href="/study">
                Build my study plan <span>↗</span>
              </a>
              <a className="text-button" href="#how-it-works">
                See how it works <span>↓</span>
              </a>
            </div>

            <div className="hero-note">
              <span className="avatar-stack">
                <i>A</i><i>R</i><i>S</i>
              </span>
              <span>Less planning stress. More confident learning.</span>
            </div>
          </div>

          <div className="preview-wrap" aria-label="Preview of the Prepwise study dashboard">
            <div className="preview-glow"></div>

            <div className="dashboard-preview">
              <div className="preview-topbar">
                <div className="window-dots"><i></i><i></i><i></i></div>
                <span>YOUR STUDY OVERVIEW</span>
                <span className="preview-status"><b></b> On track</span>
              </div>

              <div className="preview-content">
                <div className="preview-greeting">
                  <div>
                    <span className="muted-label">TUESDAY, 12 NOVEMBER</span>
                    <h3>Good evening, student <span>✦</span></h3>
                  </div>
                  <div className="streak-pill">✧ 4 day streak</div>
                </div>

                <div className="preview-stats">
                  <div className="stat-card">
                    <span>Study progress</span>
                    <strong>68%</strong>
                    <div className="progress-track">
                      <i style={{ width: "68%" }}></i>
                    </div>
                  </div>
                  <div className="stat-card">
                    <span>Study time</span>
                    <strong>2h 40m</strong>
                    <small>Today's focus time</small>
                  </div>
                  <div className="stat-card">
                    <span>Tasks left</span>
                    <strong>03</strong>
                    <small>Keep your momentum</small>
                  </div>
                </div>

                <div className="preview-lower">
                  <div className="today-card">
                    <div className="card-heading">
                      <div>
                        <span className="muted-label">YOUR PLAN</span>
                        <h4>Today's learning</h4>
                      </div>
                      <span className="tiny-link">View plan ↗</span>
                    </div>

                    <div className="task-row">
                      <span className="task-check done">✓</span>
                      <div>
                        <b>Database normalization</b>
                        <small>Concepts · 25 min</small>
                      </div>
                      <span className="task-tag complete">Done</span>
                    </div>

                    <div className="task-row">
                      <span className="task-check">2</span>
                      <div>
                        <b>Functional dependencies</b>
                        <small>Examples · 35 min</small>
                      </div>
                      <span className="task-tag current">Next</span>
                    </div>

                    <div className="task-row">
                      <span className="task-check">3</span>
                      <div>
                        <b>Quick practice quiz</b>
                        <small>10 questions · 15 min</small>
                      </div>
                      <span className="task-tag">Quiz</span>
                    </div>
                  </div>

                  <div className="ai-card">
                    <div className="ai-icon">✦</div>
                    <span className="muted-label">PREPWISE AI</span>
                    <h4>Need a hand?</h4>
                    <p>Ask anything about what you're learning today.</p>
                    <div className="fake-prompt">
                      Ask your study question... <span>↑</span>
                    </div>
                  </div>
                </div>
              </div>
            </div>

            <div className="floating-chip">
              <span>✦</span> Your plan, made personal
            </div>
          </div>
        </section>

        <section className="trust-strip">
          <p>BUILT FOR THE WAY STUDENTS LEARN TODAY</p>
          <div>
            <span>PDFs & notes</span><i></i>
            <span>Personalized plans</span><i></i>
            <span>AI-powered learning</span><i></i>
            <span>Daily progress</span>
          </div>
        </section>

        <section className="features-section section-wrap" id="features">
          <div className="section-heading">
            <div className="eyebrow">A BETTER WAY TO PREPARE</div>
            <h2>Everything you need to feel <span>exam-ready.</span></h2>
            <p>
              From the first upload to your final revision, Prepwise helps you
              stay focused on what matters.
            </p>
          </div>

          <div className="feature-grid">
            {features.map((feature) => (
              <article className="feature-card" key={feature.title}>
                <div className={`feature-icon ${feature.tone}`}>
                  {feature.icon}
                </div>
                <h3>{feature.title}</h3>
                <p>{feature.description}</p>
                <a href="/study">Explore feature <span>↗</span></a>
              </article>
            ))}
          </div>
        </section>

        <section className="workflow-section" id="how-it-works">
          <div className="section-wrap workflow-inner">
            <div className="section-heading">
              <div className="eyebrow">SIMPLE FROM DAY ONE</div>
              <h2>Four steps to a <span>clearer plan.</span></h2>
              <p>
                No more wondering what to study next. Prepwise helps you move
                forward one day at a time.
              </p>
            </div>

            <div className="steps-grid">
              <div className="step">
                <span className="step-number">01</span>
                <div className="step-icon">↥</div>
                <h3>Upload your materials</h3>
                <p>Add PDFs, presentations, documents or notes from your courses.</p>
              </div>
              <div className="step">
                <span className="step-number">02</span>
                <div className="step-icon">▦</div>
                <h3>Set your exam dates</h3>
                <p>Tell Prepwise when your exams are and how much time you can study.</p>
              </div>
              <div className="step">
                <span className="step-number">03</span>
                <div className="step-icon">✦</div>
                <h3>Get your AI plan</h3>
                <p>Receive a personalized schedule with simple daily learning tasks.</p>
              </div>
              <div className="step">
                <span className="step-number">04</span>
                <div className="step-icon">✓</div>
                <h3>Learn and improve</h3>
                <p>Ask questions, take quizzes and track your progress as you go.</p>
              </div>
            </div>
          </div>
        </section>

        <section className="cta-section section-wrap" id="get-started">
          <div className="cta-card">
            <div className="cta-orb"></div>
            <div className="eyebrow">YOUR NEXT STUDY SESSION STARTS HERE</div>
            <h2>Study with a plan.<br /><span>Show up with confidence.</span></h2>
            <p>
              Make your study time count with a plan built around your exams
              and your learning pace.
            </p>
            <a className="button button-primary button-large" href="/study">
              Get started <span>↗</span>
            </a>
            <small>Early concept preview · Account features coming soon</small>
          </div>
        </section>
      </main>

      <footer className="site-footer" id="about">
        <div className="footer-content">
          <div className="footer-main">
            <div className="footer-brand">
              <a className="brand" href="#home">
                <span className="brand-mark">P</span>
                <span>prepwise<span className="brand-period">.</span></span>
              </a>

              <p>
                Your personal AI study companion.
                Learn smarter, prepare better and
                achieve your academic goals.
              </p>
            </div>

            <div className="footer-links">
              <div>
                <h4>Explore</h4>
                <a href="#home">Home</a>
                <a href="#features">Features</a>
                <a href="#how-it-works">How it works</a>
              </div>

              <div>
                <h4>Get started</h4>
                <a href="/study">Build your study plan</a>
                <a href="#get-started">Early access</a>
              </div>
            </div>
          </div>

          <div className="footer-bottom">
            <span>© 2026 Prepwise. All rights reserved.</span>
            <span>Made for students <b>✦</b></span>
          </div>
        </div>
      </footer>
    </div>
  );
}

export default App;

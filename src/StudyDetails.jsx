import { useState } from "react";
import api from "./api";
import "./StudyDetails.css";

const emptySubject = () => ({
  key: Math.random().toString(36).slice(2),
  name: "",
  examDate: "",
  files: [],
});

export default function StudyDetails() {
  const [subjects, setSubjects] = useState([emptySubject()]);
  const [hours, setHours] = useState("4");
  const [minutes, setMinutes] = useState("0");

  const [loading, setLoading] = useState(false);
  const [statusMessage, setStatusMessage] = useState("");
  const [error, setError] = useState("");

  const totalMinutes = (Number(hours) || 0) * 60 + (Number(minutes) || 0);

  const addSubject = () => setSubjects((prev) => [...prev, emptySubject()]);

  const removeSubject = (index) => {
    setSubjects((prev) => (prev.length === 1 ? prev : prev.filter((_, i) => i !== index)));
  };

  const updateSubject = (index, field, value) => {
    setSubjects((prev) =>
      prev.map((s, i) => (i === index ? { ...s, [field]: value } : s))
    );
  };

  const handleFiles = (index, selectedFiles) => {
    const pdfFiles = Array.from(selectedFiles).filter(
      (file) => file.type === "application/pdf" || file.name.toLowerCase().endsWith(".pdf")
    );
    if (pdfFiles.length === 0) return;
    setSubjects((prev) =>
      prev.map((s, i) =>
        i === index ? { ...s, files: [...s.files, ...pdfFiles] } : s
      )
    );
  };

  const removeFile = (subjectIndex, fileIndex) => {
    setSubjects((prev) =>
      prev.map((s, i) =>
        i === subjectIndex
          ? { ...s, files: s.files.filter((_, fi) => fi !== fileIndex) }
          : s
      )
    );
  };

  const formatMinutes = (mins) => {
    const h = Math.floor(mins / 60);
    const m = mins % 60;
    if (h && m) return `${h}h ${m}m`;
    if (h) return `${h}h`;
    return `${m}m`;
  };

  const validate = () => {
    if (subjects.length === 0) return "Add at least one subject.";
    for (let i = 0; i < subjects.length; i += 1) {
      const s = subjects[i];
      if (!s.name.trim()) return `Subject ${i + 1} needs a name.`;
      if (!s.examDate) return `Subject ${i + 1} needs an exam date.`;
    }
    if (!Number.isInteger(Number(hours)) && hours !== "") return "Hours must be a whole number.";
    if (Number(minutes) < 0 || Number(minutes) > 59)
      return "Minutes must be between 0 and 59.";
    if (totalMinutes < 15) return "Set at least 15 minutes of daily availability.";
    const totalFiles = subjects.reduce((sum, s) => sum + s.files.length, 0);
    if (totalFiles === 0)
      return "Upload at least one PDF so your plan can be built from your materials.";
    return "";
  };

  const handleGenerate = async (e) => {
    e.preventDefault();
    const validationError = validate();
    if (validationError) {
      setError(validationError);
      setStatusMessage("");
      return;
    }

    setError("");
    setLoading(true);
    setStatusMessage("Preparing your study materials...");

    try {
      const resolvedSubjects = [];

      for (const subject of subjects) {
        const documentIds = [];
        let pagesAnalyzed = 0;

        for (let f = 0; f < subject.files.length; f += 1) {
          const file = subject.files[f];
          setStatusMessage(
            `Uploading ${file.name} (${subject.name}) — ${f + 1}/${subject.files.length}...`
          );
          const res = await api.uploadDocument(file, subject.name.trim());
          if (res && res.document && res.document.id) {
            documentIds.push(res.document.id);
            pagesAnalyzed += res.document.pages || 0;
          }
        }

        resolvedSubjects.push({
          subject_name: subject.name.trim(),
          exam_date: subject.examDate,
          document_ids: documentIds,
          pages_analyzed: pagesAnalyzed,
        });
      }

      setStatusMessage("Building your personalized daily study plan...");
      const plan = await api.generateStudyPlan({
        title: "My Study Plan",
        daily_availability_minutes: totalMinutes,
        subjects: resolvedSubjects,
      });

      setStatusMessage(
        `Plan ready — ${plan.total_subjects} subjects, ${formatMinutes(
          totalMinutes
        )} per day. Redirecting to your dashboard...`
      );
      window.location.assign("/");
    } catch (err) {
      setError(err.message || "Could not generate your study plan.");
      setStatusMessage("");
      setLoading(false);
    }
  };

  return (
    <div className="study-page">
      <nav className="study-nav">
        <a href="/" className="study-logo">
          Prepwise<span>.</span>
        </a>
        <div className="study-nav-links">
          <a href="/chat" className="study-back">
            AI Chat ✦
          </a>
          <a href="/" className="study-back">
            Back to Home
          </a>
        </div>
      </nav>

      <main className="study-container">
        <div className="study-heading">
          <span className="study-tag">YOUR STUDY JOURNEY</span>
          <h1>
            Let's plan your <span>success.</span>
          </h1>
          <p>Add your subjects, exam dates, materials and daily study time.</p>
        </div>

        <form className="study-form" onSubmit={handleGenerate}>
          <div className="study-section-title">
            <h2>Your subjects</h2>
            <p>Each subject needs an exam date. Upload one or more PDFs per subject.</p>
          </div>

          {subjects.map((subject, index) => (
            <div className="subject-card" key={subject.key}>
              <div className="subject-card-heading">
                <h3>Subject {index + 1}</h3>
                {subjects.length > 1 && (
                  <button
                    type="button"
                    className="remove-subject"
                    onClick={() => removeSubject(index)}
                  >
                    Remove subject ×
                  </button>
                )}
              </div>

              <div className="subject-row">
                <div className="study-field">
                  <label>Subject name</label>
                  <input
                    type="text"
                    placeholder="e.g. Database Management"
                    value={subject.name}
                    onChange={(e) => updateSubject(index, "name", e.target.value)}
                  />
                </div>
                <div className="study-field">
                  <label>Exam date</label>
                  <input
                    type="date"
                    min={new Date().toISOString().split("T")[0]}
                    value={subject.examDate}
                    onChange={(e) => updateSubject(index, "examDate", e.target.value)}
                  />
                </div>
              </div>

              <div className="upload-area">
                <div className="upload-icon">↑</div>
                <h4>Upload {subject.name || "subject"} PDFs</h4>
                <p>Select one or multiple PDF files.</p>

                <label className="upload-button">
                  Choose PDF files
                  <input
                    type="file"
                    accept=".pdf,application/pdf"
                    multiple
                    onChange={(e) => {
                      handleFiles(index, e.target.files);
                      e.target.value = "";
                    }}
                  />
                </label>

                {subject.files.length > 0 && (
                  <div className="uploaded-files">
                    <strong>Uploaded files ({subject.files.length})</strong>
                    {subject.files.map((file, fileIndex) => (
                      <div className="uploaded-file" key={`${file.name}-${fileIndex}`}>
                        <span className="pdf-icon">PDF</span>
                        <span className="file-name" title={file.name}>
                          {file.name}
                        </span>
                        <button
                          type="button"
                          onClick={() => removeFile(index, fileIndex)}
                          aria-label={`Remove ${file.name}`}
                        >
                          ×
                        </button>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          ))}

          <button type="button" className="add-subject" onClick={addSubject}>
            + Add another subject
          </button>

          <div className="study-divider"></div>

          <div className="study-section-title">
            <h2>Daily availability</h2>
            <p>How much time can you study each day? Enter hours and minutes.</p>
          </div>

          <div className="availability-inputs">
            <div className="avail-field">
              <label>Hours</label>
              <input
                type="number"
                min="0"
                max="24"
                value={hours}
                onChange={(e) => setHours(e.target.value)}
                placeholder="0"
              />
            </div>
            <div className="avail-field">
              <label>Minutes</label>
              <input
                type="number"
                min="0"
                max="59"
                value={minutes}
                onChange={(e) => setMinutes(e.target.value)}
                placeholder="0"
              />
            </div>
          </div>

          <div className="avail-summary">
            <strong>{formatMinutes(totalMinutes)}</strong> per day ·{" "}
            <span>{totalMinutes} minutes</span>
            <small>e.g. 2 hours 30 minutes, 45 minutes, or 4 hours</small>
          </div>

          {error && <div className="form-error">{error}</div>}

          <button type="submit" className="generate-button" disabled={loading}>
            {loading ? "Building your plan..." : "Generate My Study Plan →"}
          </button>
        </form>

        {statusMessage && (
          <div className={`status-message ${loading ? "loading" : ""}`}>
            {loading && <span className="spinner"></span>}
            <p>{statusMessage}</p>
          </div>
        )}
      </main>
    </div>
  );
}

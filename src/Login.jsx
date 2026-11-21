
import "./styles.css";

function Login() {
  return (
    <div className="login-page">
      <div className="login-card">

        <a href="/" className="brand login-brand">
          <span className="brand-mark">P</span>
          <span>prepwise<span className="brand-period">.</span></span>
        </a>

        <div className="login-heading">
          <h1>Welcome back</h1>
          <p>Continue your journey towards smarter learning.</p>
        </div>

        <form onSubmit={(e) => e.preventDefault()}>
          <div className="login-field">
            <label>Email address</label>
            <input
              type="email"
              placeholder="Enter your email"
              required
            />
          </div>

          <div className="login-field">
            <label>Password</label>
            <input
              type="password"
              placeholder="Enter your password"
              required
            />
          </div>

          <a href="#" className="forgot-password">
            Forgot password?
          </a>

          <button type="submit" className="login-submit">
            Log in <span>→</span>
          </button>
        </form>

        <div className="login-divider">
          <span></span> OR <span></span>
        </div>

        <button className="google-login" type="button">
          <span>G</span> Continue with Google
        </button>

        <p className="signup-text">
          Don't have an account? <a href="/signup">Sign up</a>
        </p>

        <a href="/" className="back-home">← Back to homepage</a>

      </div>
    </div>
  );
}

export default Login;

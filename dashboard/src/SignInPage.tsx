import { useState, type SubmitEvent } from "react";
import { useNavigate } from "react-router";
import { signIn } from "./auth";

export function SignInPage() {
  const navigate = useNavigate();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [notice, setNotice] = useState("");

  async function submit(event: SubmitEvent) {
    event.preventDefault();
    setNotice("");
    try {
      await signIn(email, password);
      await navigate("/");
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "Sign in failed.");
    }
  }

  return (
    <section className="panel">
      <header className="page-header">
        <h2>Sign in</h2>
        <p>Use the email and password UnderCover gave you.</p>
      </header>
      <form
        className="dispatch"
        onSubmit={(event) => {
          void submit(event);
        }}
      >
        <label>
          Email
          <input
            type="email"
            value={email}
            autoComplete="username"
            onChange={(event) => {
              setEmail(event.target.value);
            }}
          />
        </label>
        <label>
          Password
          <input
            type="password"
            value={password}
            autoComplete="current-password"
            onChange={(event) => {
              setPassword(event.target.value);
            }}
          />
        </label>
        <button type="submit">Sign in</button>
      </form>
      {notice ? <p className="notice">{notice}</p> : null}
    </section>
  );
}

import { useState, type FormEvent } from "react";
import { passwordLogin, signInProblem, type SignedInUser } from "../platformAuth";

/** Shown only when the platform could not sign the person in by itself. */
export function SignIn({ onSignedIn }: { onSignedIn: (u: SignedInUser) => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(signInProblem());

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErr(null);
    try {
      onSignedIn(await passwordLogin(email.trim(), password));
    } catch (x) {
      setErr((x as Error).message);
      setBusy(false);
    }
  }

  return (
    <main className="boot sign-in">
      <h1>Sign in to Dataviv AI OS</h1>
      <p>Use your platform e-mail and password, or open this app from the platform to sign in automatically.</p>
      <form onSubmit={submit}>
        <label>
          E-mail
          <input type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} />
        </label>
        <label>
          Password
          <input
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </label>
        {err && (
          <p className="sign-in-error" role="alert">
            {err}
          </p>
        )}
        <button className="btn btn-primary" disabled={busy}>
          {busy ? "Signing in" : "Sign in"}
        </button>
      </form>
    </main>
  );
}

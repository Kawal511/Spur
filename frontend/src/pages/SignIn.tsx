import { useEffect, useState, type FormEvent } from "react";
import { useSignIn } from "../api/hooks";

export function SignIn() {
  const signIn = useSignIn();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  useEffect(() => { document.title = "Sign in - Spur"; }, []);
  const send = (event: FormEvent) => {
    event.preventDefault();
    signIn.mutate({ username, password }, { onError: () => { setPassword(""); document.getElementById("password")?.focus(); } });
  };
  return (
    <main className="si">
      <p className="lead">Case work against money laundering</p>
      <div className="logo">
        <svg role="img" aria-label="Spur" viewBox="0 0 430 142">
          <g fill="none" stroke="#16181B" strokeWidth="26">
            <path d="M78 13H31.5A18.5 18.5 0 0 0 31.5 50H56A18.5 18.5 0 0 1 56 87H6" />
            <path d="M115 142V50A37 37 0 1 1 152 87" />
            <path d="M223 0V50A37 37 0 0 0 297 50V0M297 0V100" />
            <path d="M341 0V100" /><path d="M341 100V50A37 37 0 0 1 378 13H430" />
          </g>
        </svg>
        <span className="track" aria-hidden="true" /><span className="stop" aria-hidden="true" />
      </div>
      <div className="motto">
        <h1>Money leaves a trail.<br />Follow it.</h1>
        <p>A spur is a track that leaves the main line. In German, it means trail.</p>
      </div>
      <form className="si-card" onSubmit={send}>
        <h2>Sign in</h2>
        <div>
          <label className="name" htmlFor="username">Username</label>
          <input id="username" className="field" autoComplete="username" autoCapitalize="none" spellCheck={false} required
            value={username} onChange={(event) => setUsername(event.target.value)} />
        </div>
        <div>
          <label className="name" htmlFor="password">Password</label>
          <input id="password" className="field" type="password" autoComplete="current-password" required
            aria-describedby={signIn.isError ? "problem" : undefined} aria-invalid={signIn.isError || undefined}
            value={password} onChange={(event) => setPassword(event.target.value)} />
        </div>
        {signIn.isError && <p id="problem" role="alert" className="wrong">{signIn.error.message}</p>}
        <button type="submit" className="btn dark" disabled={signIn.isPending}>{signIn.isPending ? "Signing in" : "Sign in"}</button>
        <p className="dim">Forgot your password? Ask your administrator. Customers and payments here are synthetic.</p>
      </form>
    </main>
  );
}

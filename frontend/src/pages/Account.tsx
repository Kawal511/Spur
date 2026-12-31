import { useState, type FormEvent } from "react";
import type { Me } from "../api/client";
import { useChangePassword } from "../api/hooks";
import { Panel, Title } from "../components/ui";
import { sentence } from "../lib/format";

const EMPTY = { current: "", new: "", again: "" };

export function Account({ me }: { me: Me }) {
  const change = useChangePassword();
  const [typed, setTyped] = useState(EMPTY);
  const differs = typed.again !== "" && typed.new !== typed.again;
  const send = (event: FormEvent) => {
    event.preventDefault();
    if (typed.new === typed.again) change.mutate({ current: typed.current, new: typed.new });
  };
  const field = (id: keyof typeof EMPTY, name: string, filled: string) => (
    <div>
      <label className="name" htmlFor={id}>{name}</label>
      <input id={id} className="field" type="password" required autoComplete={filled} minLength={id === "current" ? undefined : 12}
        value={typed[id]} onChange={(event) => setTyped({ ...typed, [id]: event.target.value })} />
    </div>
  );
  return (
    <>
      <header style={{ marginBottom: 20 }}><Title>Account</Title><p className="dim" style={{ marginTop: 4 }}>{me.username}, {sentence(me.role).toLowerCase()}</p></header>
      <div style={{ maxWidth: 480 }}>
        <Panel title="Change password" sub="At least 12 characters. You then sign in again on every device">
          <form className="stack" onSubmit={send}>
            <input type="hidden" name="username" autoComplete="username" value={me.username} readOnly />
            {field("current", "Current password", "current-password")}
            {field("new", "New password", "new-password")}
            {field("again", "New password again", "new-password")}
            {differs && <p role="alert" className="wrong">The two new passwords are different.</p>}
            {change.isError && <p role="alert" className="wrong">{change.error.message}</p>}
            <button type="submit" className="btn main" disabled={change.isPending || differs}>Change password</button>
          </form>
        </Panel>
      </div>
    </>
  );
}

import { useState, type FormEvent } from "react";
import type { Me, NewUser } from "../api/client";
import { useAddUser, useStopUser, useUsers } from "../api/hooks";
import { Failed, Loading, Panel, Table, Title } from "../components/ui";
import { sentence } from "../lib/format";

const EMPTY: NewUser = { username: "", password: "", role: "analyst" };

export function People({ me }: { me: Me }) {
  const users = useUsers(), add = useAddUser(), stop = useStopUser();
  const [typed, setTyped] = useState(EMPTY), [asking, setAsking] = useState<number | null>(null);
  const send = (event: FormEvent) => { event.preventDefault(); add.mutate(typed, { onSuccess: () => setTyped(EMPTY) }); };
  return (
    <>
      <header style={{ marginBottom: 20 }}><Title>People</Title><p className="dim" style={{ marginTop: 4 }}>Who may use Spur. Administrators manage people and cannot see cases.</p></header>
      <div className="cols">
        <Panel title="Accounts" flush>
          {users.isPending ? <div className="panel-body"><Loading what="people" /></div> : users.isError ? <div className="panel-body"><Failed error={users.error} again={() => void users.refetch()} /></div> : (
            <Table name="Accounts" head={["Username", "Role", "Sign-in", <span className="sr">Action</span>]} keys={users.data.map((user) => user.user_id)}
              rows={users.data.map((user) => [user.username, sentence(user.role), user.active ? "Allowed" : "Stopped",
                user.active && user.username !== me.username ? (asking === user.user_id
                  ? <span className="row"><button type="button" className="btn dark" onClick={() => { stop.mutate(user.user_id); setAsking(null); }}>Yes, stop {user.username}</button><button type="button" className="btn side" onClick={() => setAsking(null)}>Cancel</button></span>
                  : <button type="button" className="btn side little" aria-label={`Stop sign-in of ${user.username}`} onClick={() => setAsking(user.user_id)}>Stop sign-in</button>) : ""])} />
          )}
          {stop.isError && <p role="alert" className="wrong panel-body">{stop.error.message}</p>}
        </Panel>
        <Panel title="Add a person">
          <form className="stack" onSubmit={send}>
            <div><label className="name" htmlFor="new-name">Username</label><input id="new-name" className="field" required autoComplete="off" autoCapitalize="none" pattern="[a-z][a-z0-9._\-]{2,31}" title="3 to 32 small letters, numbers, dots or dashes, starting with a letter" value={typed.username} onChange={(e) => setTyped({ ...typed, username: e.target.value })} /></div>
            <div><label className="name" htmlFor="new-password">Password</label><input id="new-password" className="field" type="password" required minLength={12} autoComplete="new-password" aria-describedby="password-help" value={typed.password} onChange={(e) => setTyped({ ...typed, password: e.target.value })} /><p id="password-help" className="small" style={{ marginTop: 6 }}>At least 12 characters</p></div>
            <div><label className="name" htmlFor="new-role">Role</label><select id="new-role" className="field" value={typed.role} onChange={(e) => setTyped({ ...typed, role: e.target.value as NewUser["role"] })}><option value="analyst">Analyst, decides cases</option><option value="manager">Manager, only reads</option><option value="admin">Administrator, manages people</option></select></div>
            {add.isError && <p role="alert" className="wrong">{add.error.message}</p>}{add.isSuccess && <p role="status">{add.data.username} can sign in now.</p>}
            <button type="submit" className="btn main" disabled={add.isPending}>Add</button>
          </form>
        </Panel>
      </div>
    </>
  );
}

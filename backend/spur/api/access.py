"""Login sessions and roles. The server decides what each person may do."""

import hashlib
import hmac
import json
import re
import secrets
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, Cookie, Depends, Header, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from spur.api.passwords import MIN_LENGTH, hash_password, password_matches, weakness
from spur.db.connection import connect
from spur.settings import Settings

COOKIE = "spur_session"
SESSION_HOURS = 8
MAX_FAILURES = 5
PersonRole = Literal["analyst", "manager", "admin"]
USERNAME = re.compile(r"[a-z][a-z0-9._-]{2,31}")
router = APIRouter(tags=["access"])


def database() -> Iterator[psycopg.Connection]:
    """Save changes before the answer is sent, so a failed save is never reported as a success."""
    with connect("app") as conn:
        yield conn


Database = Annotated[psycopg.Connection, Depends(database, scope="function")]


@dataclass(frozen=True)
class Person:
    user_id: int
    username: str
    role: PersonRole
    csrf_token: str


class Credentials(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)


class SignedIn(BaseModel):
    username: str
    role: PersonRole
    csrf_token: str


class NewUser(BaseModel):
    username: str = Field(pattern=f"^{USERNAME.pattern}$")
    password: str = Field(min_length=MIN_LENGTH, max_length=256)
    role: PersonRole


class NewPassword(BaseModel):
    current: str = Field(max_length=256)
    new: str = Field(max_length=256)


class User(BaseModel):
    user_id: int
    username: str
    role: PersonRole
    active: bool


def fingerprint(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8", "surrogatepass")).hexdigest()


def signed_in(
    request: Request,
    db: Database,
    spur_session: Annotated[str | None, Cookie()] = None,
    x_csrf_token: Annotated[str | None, Header()] = None,
) -> Person:
    """Find the person behind the cookie. Changes also need the token that only our page knows."""
    row = db.execute(
        """SELECT user_id, username, role, csrf_token
           FROM ops.sessions JOIN ops.users USING (user_id)
           WHERE token_hash = %s AND expires_at > now() AND active""",
        (fingerprint(spur_session or ""),),
    ).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Please sign in.")
    person = Person(*row)
    changes = request.method not in ("GET", "HEAD", "OPTIONS")
    if changes and not hmac.compare_digest(
        (x_csrf_token or "").encode(), person.csrf_token.encode()
    ):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "This request could not be confirmed. Reload the page."
        )
    return person


SignedInPerson = Annotated[Person, Depends(signed_in)]


def role_needed(*roles: PersonRole):  # noqa: ANN201
    def check(person: SignedInPerson) -> Person:
        if person.role not in roles:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, f"Only these roles can do this: {', '.join(roles)}."
            )
        return person

    return Depends(check)


def add_login_event(db: psycopg.Connection, kind: str, username: str, user_id: int | None) -> None:
    messages = {"login": "Signed in", "logout": "Signed out", "login_failed": "Sign-in failed",
                "password_changed": "Changed the password"}  # fmt: skip
    db.execute(
        "INSERT INTO ops.audit_events (user_id, kind, message, detail) VALUES (%s, %s, %s, %s)",
        (user_id, kind, messages[kind], json.dumps({"username": username})),
    )


def stop_guessing(db: psycopg.Connection, username: str) -> None:
    """Count wrong passwords for one name. The lock makes guesses at the same time wait."""
    db.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"login:{username}",))
    failures = db.execute(
        """SELECT count(*) FROM ops.audit_events
           WHERE kind = 'login_failed' AND detail->>'username' = %s
               AND happened_at > now() - interval '15 minutes'""",
        (username,),
    ).fetchone()[0]
    if failures >= MAX_FAILURES:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many wrong passwords. Wait 15 minutes, then try again.",
        )


@router.post("/auth/login")
def login(credentials: Credentials, response: Response, db: Database) -> SignedIn:
    """Start a session. Too many wrong passwords pause sign-in for that name for 15 minutes.

    Text that cannot be a username is not stored, because it may be a password typed too early.
    """
    username = credentials.username.strip().lower()
    wrong = HTTPException(
        status.HTTP_401_UNAUTHORIZED, "The username or password is wrong. Try again."
    )
    if not USERNAME.fullmatch(username):
        password_matches(credentials.password, None)
        raise wrong
    stop_guessing(db, username)
    row = db.execute(
        "SELECT user_id, role, password_hash FROM ops.users WHERE username = %s AND active",
        (username,),
    ).fetchone()
    if not password_matches(credentials.password, row[2] if row else None):
        add_login_event(db, "login_failed", username, None)
        db.commit()
        raise wrong
    token, csrf_token = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    db.execute("DELETE FROM ops.sessions WHERE expires_at < now()")
    db.execute(
        """INSERT INTO ops.sessions (token_hash, csrf_token, user_id, expires_at)
           VALUES (%s, %s, %s, now() + make_interval(hours => %s))""",
        (fingerprint(token), csrf_token, row[0], SESSION_HOURS),
    )
    add_login_event(db, "login", username, row[0])
    response.set_cookie(
        COOKIE, token, max_age=SESSION_HOURS * 3600, httponly=True, samesite="strict",
        secure=Settings().cookie_secure,
    )  # fmt: skip
    return SignedIn(username=username, role=row[1], csrf_token=csrf_token)


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    response: Response,
    db: Database,
    person: SignedInPerson,
    spur_session: Annotated[str, Cookie()],
) -> None:
    db.execute("DELETE FROM ops.sessions WHERE token_hash = %s", (fingerprint(spur_session),))
    add_login_event(db, "logout", person.username, person.user_id)
    response.delete_cookie(COOKIE)


@router.get("/auth/me")
def who_am_i(person: SignedInPerson) -> SignedIn:
    return SignedIn(username=person.username, role=person.role, csrf_token=person.csrf_token)


def save_password(db: psycopg.Connection, user_id: int, username: str, password: str) -> None:
    """Whoever knew the old password is signed out everywhere."""
    db.execute(
        "UPDATE ops.users SET password_hash = %s WHERE user_id = %s",
        (hash_password(password), user_id),
    )
    db.execute("DELETE FROM ops.sessions WHERE user_id = %s", (user_id,))
    add_login_event(db, "password_changed", username, user_id)


@router.post("/auth/password", status_code=status.HTTP_204_NO_CONTENT)
def change_password(typed: NewPassword, db: Database, person: SignedInPerson) -> None:
    """A stolen session is not enough: the current password is needed too."""
    stop_guessing(db, person.username)
    saved = db.execute(
        "SELECT password_hash FROM ops.users WHERE user_id = %s", (person.user_id,)
    ).fetchone()[0]
    if not password_matches(typed.current, saved):
        add_login_event(db, "login_failed", person.username, person.user_id)
        db.commit()
        raise HTTPException(status.HTTP_409_CONFLICT, "The current password is wrong.")
    if problem := weakness(typed.new, person.username):
        raise HTTPException(status.HTTP_409_CONFLICT, problem)
    save_password(db, person.user_id, person.username, typed.new)


def create_user(db: psycopg.Connection, user: NewUser, by: int | None = None) -> int | None:
    """Return the new ID, or nothing if the name is taken."""
    row = db.execute(
        """INSERT INTO ops.users (username, password_hash, role) VALUES (%s, %s, %s)
           ON CONFLICT DO NOTHING RETURNING user_id""",
        (user.username, hash_password(user.password), user.role),
    ).fetchone()
    if row is None:
        return None
    db.execute(
        "INSERT INTO ops.audit_events (user_id, kind, message, detail) VALUES (%s, %s, %s, %s)",
        (by, "user_created", f"Created the {user.role} {user.username}", "{}"),
    )
    return row[0]


@router.get("/users", dependencies=[role_needed("admin")])
def list_users(db: Database) -> list[User]:
    rows = db.execute("SELECT user_id, username, role, active FROM ops.users ORDER BY username")
    return [User(user_id=r[0], username=r[1], role=r[2], active=r[3]) for r in rows]


@router.post("/users", status_code=status.HTTP_201_CREATED)
def add_user(user: NewUser, db: Database, admin: Annotated[Person, role_needed("admin")]) -> User:
    if problem := weakness(user.password, user.username):
        raise HTTPException(status.HTTP_409_CONFLICT, problem)
    user_id = create_user(db, user, admin.user_id)
    if user_id is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "That username is taken. Choose another.")
    return User(user_id=user_id, username=user.username, role=user.role, active=True)


@router.post("/users/{user_id}/deactivate", status_code=status.HTTP_204_NO_CONTENT)
def deactivate_user(
    user_id: int, db: Database, admin: Annotated[Person, role_needed("admin")]
) -> None:
    """Stop someone signing in, and end their sessions at once. Their history stays."""
    if user_id == admin.user_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "You cannot deactivate your own account.")
    row = db.execute(
        "UPDATE ops.users SET active = false WHERE user_id = %s RETURNING username", (user_id,)
    ).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This user does not exist.")
    db.execute("DELETE FROM ops.sessions WHERE user_id = %s", (user_id,))
    db.execute(
        "INSERT INTO ops.audit_events (user_id, kind, message) VALUES (%s, %s, %s)",
        (admin.user_id, "user_deactivated", f"Deactivated {row[0]}"),
    )

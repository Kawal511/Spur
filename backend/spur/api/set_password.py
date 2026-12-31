"""Give someone a new password from the command line, for example after they forgot it."""

import argparse

from spur.api.access import save_password
from spur.api.add_user import ask_password
from spur.api.passwords import weakness
from spur.db.connection import connect


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("username")
    username = parser.parse_args().username.lower()
    with connect("app") as conn:
        row = conn.execute(
            "SELECT user_id FROM ops.users WHERE username = %s", (username,)
        ).fetchone()
        if row is None:
            raise SystemExit("This user does not exist.")
        password = ask_password()
        if problem := weakness(password, username):
            raise SystemExit(problem)
        save_password(conn, row[0], username, password)
    print(f"Saved. {username} was signed out everywhere and can use the new password now.")


if __name__ == "__main__":
    main()

"""Create a user from the command line. Needed once, for the first admin."""

import argparse
import getpass

from pydantic import ValidationError

from spur.api.access import NewUser, create_user
from spur.api.passwords import weakness
from spur.db.connection import connect


def ask_password() -> str:
    password = getpass.getpass("Password (at least 12 characters): ")
    if password != getpass.getpass("Again: "):
        raise SystemExit("The passwords are different. Nothing was saved.")
    return password


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("username")
    parser.add_argument("role", choices=["analyst", "manager", "admin"])
    options = parser.parse_args()
    password = ask_password()
    try:
        user = NewUser(username=options.username, password=password, role=options.role)
    except ValidationError as error:
        raise SystemExit("; ".join(f"{e['loc'][0]}: {e['msg']}" for e in error.errors())) from None
    if problem := weakness(user.password, user.username):
        raise SystemExit(problem)
    with connect("app") as conn:
        if create_user(conn, user) is None:
            raise SystemExit("That username is taken.")
    print(f"Created {user.role} {user.username}")


if __name__ == "__main__":
    main()

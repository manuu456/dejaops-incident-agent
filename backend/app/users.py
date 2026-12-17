import argparse
from getpass import getpass

from sqlalchemy.exc import IntegrityError

from .auth import create_user, LoginSession, User
from .db import Base, SessionLocal, engine


def main() -> None:
    parser = argparse.ArgumentParser(description="Provision a DéjàOps account")
    parser.add_argument("email")
    parser.add_argument("--role", choices=["admin", "operator", "viewer"], required=True)
    args = parser.parse_args()
    password = getpass("Password: ")
    if getpass("Confirm password: ") != password:
        parser.error("Passwords differ")

    Base.metadata.create_all(bind=engine, tables=[User.__table__, LoginSession.__table__])
    try:
        with SessionLocal.begin() as db:
            create_user(db, args.email, password, args.role)
    except ValueError as exc:
        parser.error(str(exc))
    except IntegrityError:
        parser.error("An account with that email already exists")
    print(f"Created {args.role} account")


if __name__ == "__main__":
    main()

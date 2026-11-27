import argparse
import getpass
import os
import re

from psycopg import connect
from psycopg.errors import UniqueViolation
from psycopg.rows import dict_row

from app.security import create_password_hash

EMAIL_PATTERN = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}$")


def main():
    parser = argparse.ArgumentParser(description="Create or update an Aarohan attendance account.")
    parser.add_argument("--email", required=True, help="Account email address")
    operation = parser.add_mutually_exclusive_group(required=True)
    operation.add_argument("--role", choices=("admin", "kiosk"))
    operation.add_argument("--disable", action="store_true", help="Deactivate the account")
    args = parser.parse_args()
    email = args.email.strip().lower()
    if not EMAIL_PATTERN.fullmatch(email):
        parser.error("Enter a valid email address.")

    database_url = os.environ.get("DATABASE_ADMIN_URL", "").strip()
    if not database_url:
        parser.error("Set DATABASE_ADMIN_URL before running this command.")

    if args.disable:
        with connect(database_url) as connection:
            result = connection.execute(
                "UPDATE public.app_users SET is_active = FALSE WHERE email = %s",
                (email,),
            )
        if result.rowcount == 0:
            parser.error("No account exists with that email address.")
        print(f"Account deactivated: {email}.")
        return

    password = getpass.getpass("Account password (12+ characters): ")
    confirmation = getpass.getpass("Confirm password: ")
    if not 12 <= len(password) <= 128:
        parser.error("Password must contain between 12 and 128 characters.")
    if password != confirmation:
        parser.error("Passwords do not match.")
    try:
        with connect(database_url, row_factory=dict_row) as connection:
            connection.execute(
                """
                INSERT INTO public.app_users (email, password_hash, role)
                VALUES (%s, %s, %s)
                ON CONFLICT (email) DO UPDATE
                  SET password_hash = EXCLUDED.password_hash,
                      role = EXCLUDED.role,
                      is_active = TRUE
                """,
                (email, create_password_hash(password), args.role),
            )
    except UniqueViolation:
        parser.error("Could not create or update this account.")
    print(f"Account ready: {email} ({args.role}).")


if __name__ == "__main__":
    main()

"""Accounts from the command line, for whoever has this computer.

    python -m dashboard.users create-superadmin      the first account (asks for a name and a password)
    python -m dashboard.users reset-password NAME    a forgotten password; also switches the account on again
    python -m dashboard.users list

--password-stdin takes the password from standard input: the QGIS plugin asks for it in its own window.

The messages are in English because a Windows console does not draw Arabic properly.
"""
import argparse
import getpass
import os
import sys

from .prepare.build import load_config
from .server.accounts import MIN_PASSWORD, NAME, Accounts


def users_file(cfg, override=None):
    return override or os.path.join(cfg["data_dir"], "users.sqlite")


def ask_password():
    print(f"Password (at least {MIN_PASSWORD} characters). Nothing shows while you type.")
    first = getpass.getpass("Password: ")
    if len(first) < MIN_PASSWORD:
        sys.exit(f"Too short. Nothing was changed.")
    if getpass.getpass("Password again: ") != first:
        sys.exit("The two passwords differ. Nothing was changed.")
    return first


def read_password():
    first = sys.stdin.readline().rstrip("\r\n")
    if len(first) < MIN_PASSWORD:
        sys.exit("Too short. Nothing was changed.")
    return first


def main(argv=None):
    default = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dashboard.json")
    p = argparse.ArgumentParser(prog="python -m dashboard.users")
    p.add_argument("command", choices=["create-superadmin", "reset-password", "list"])
    p.add_argument("username", nargs="?")
    p.add_argument("--config", default=default)
    p.add_argument("--users-db")
    p.add_argument("--password-stdin", action="store_true")
    a = p.parse_args(argv)
    password = read_password if a.password_stdin else ask_password
    accounts = Accounts(users_file(load_config(a.config), a.users_db))
    if a.command == "list":
        for u in accounts.users():
            print(f"{u['username']:<30} {u['role']:<7} {'on' if u['active'] else 'off'}")
        if accounts.empty():
            print("No accounts yet.")
        return
    name = (a.username or input("User name (English letters or digits, for example sara): ")).strip().lower()
    if not NAME.fullmatch(name):
        sys.exit("A user name is 3 to 30 English letters or digits, and may have . - _")
    if a.command == "create-superadmin":
        if accounts.find(name):
            sys.exit("That user name is taken. For a forgotten password use: reset-password " + name)
        accounts.create(name, password(), "super", must_change=False)
        print(f"Super admin '{name}' created.")
    else:
        if not accounts.find(name):
            sys.exit("No account with that user name. See: python -m dashboard.users list")
        accounts.reset_from_command(name, password())
        print(f"Password of '{name}' changed. Restart the dashboard to end any open sessions.")


if __name__ == "__main__":
    main()

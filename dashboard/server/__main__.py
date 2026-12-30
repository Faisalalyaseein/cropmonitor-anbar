"""python -m dashboard.server [--port 8765] [--no-browser] [--config dashboard.json] [--users-db file] [--edits-db file]"""
import argparse
import os
import sys
import webbrowser

from ..prepare.build import load_config
from ..users import users_file
from .accounts import Accounts
from .app import Server
from .data import Data
from .edits import Edits


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    default = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "dashboard.json")
    p = argparse.ArgumentParser()
    p.add_argument("--config", default=default)
    p.add_argument("--port", type=int)
    p.add_argument("--no-browser", action="store_true")
    p.add_argument("--users-db", help="accounts file, instead of users.sqlite in the data folder")
    p.add_argument("--edits-db", help="file of entered crops, instead of edits.sqlite in the data folder")
    a = p.parse_args()
    cfg = load_config(a.config)
    port = a.port or int(cfg.get("port", 8765))
    print("reading the prepared data ...", flush=True)
    try:
        data = Data(cfg)
        accounts = Accounts(users_file(cfg, a.users_db))
        path = a.edits_db or os.path.join(cfg["data_dir"], "edits.sqlite")
        edits = Edits(path, cfg["crops"], data.pieces, data.contract_ids)
        copy = edits.backup(os.path.join(os.path.dirname(os.path.abspath(path)), "backups"))
        login = bool(cfg.get("login", False))
        server = Server(data, port, accounts, edits, login=login, config_path=os.path.abspath(a.config))
    except FileNotFoundError as e:
        sys.exit(str(e))
    except OSError as e:
        sys.exit(f"Port {port} is not free ({e}). Is the dashboard already running? Otherwise use --port.")
    url = f"http://127.0.0.1:{port}/"
    if copy:
        print(f"copy of the entered data: {copy}")
    if edits.orphans():
        print(f"{edits.orphans()} labelled fields are not in the prepared data any more (kept in the file).")
    print(f"dashboard: {url}   (Ctrl+C stops it)", flush=True)
    if login and accounts.empty():
        print("No accounts yet. In another window run:  python -m dashboard.users create-superadmin", flush=True)
    if not a.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

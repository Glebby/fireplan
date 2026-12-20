"""``fireplan`` command-line tool."""

from __future__ import annotations

import argparse
import getpass
import json
import secrets
import sys
from pathlib import Path

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def _alembic_config(database_url: str | None = None):  # type: ignore[no-untyped-def]
    from alembic.config import Config

    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    if database_url:
        cfg.set_main_option("sqlalchemy.url", database_url)
    return cfg


def cmd_migrate(_: argparse.Namespace) -> None:
    from alembic import command

    command.upgrade(_alembic_config(), "head")


def cmd_hash_password(_: argparse.Namespace) -> None:
    from fireplan.security.passwords import hash_password

    password = getpass.getpass("Password: ")
    if len(password) < 12:
        sys.exit("Use at least 12 characters.")
    if getpass.getpass("Repeat: ") != password:
        sys.exit("Passwords do not match.")
    print(hash_password(password))


def cmd_gen_secret(_: argparse.Namespace) -> None:
    print(secrets.token_urlsafe(48))


def cmd_export_openapi(args: argparse.Namespace) -> None:
    from pydantic import SecretStr

    from fireplan.config import Settings
    from fireplan.main import create_app

    # Schema generation needs no real configuration.
    settings = Settings(secret_key=SecretStr("x" * 32), log_json=False)
    schema = create_app(settings).openapi()
    text = json.dumps(schema, indent=2, sort_keys=True) + "\n"
    if args.output == "-":
        sys.stdout.write(text)
    else:
        Path(args.output).write_text(text, encoding="utf-8", newline="\n")


def cmd_seed_demo(args: argparse.Namespace) -> None:
    import asyncio

    from fireplan.config import get_settings
    from fireplan.db import create_engine, create_sessionmaker
    from fireplan.demo import DemoExists, seed_demo

    async def run() -> None:
        engine = create_engine(get_settings().database_url)
        try:
            async with create_sessionmaker(engine)() as db:
                await seed_demo(db, email=args.email, replace=args.replace)
                await db.commit()
        finally:
            await engine.dispose()

    try:
        asyncio.run(run())
    except DemoExists as exc:
        sys.exit(f"{exc}. Re-run with --replace to delete that household and reseed.")
    print(f"Demo household created. Sign in as {args.email} (e.g. as the local admin).")


def cmd_worker(_: argparse.Namespace) -> None:
    from fireplan.config import get_settings
    from fireplan.jobs.worker import main as worker_main

    worker_main(get_settings())


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="fireplan")
    sub = parser.add_subparsers(required=True)

    sub.add_parser("migrate", help="apply database migrations").set_defaults(func=cmd_migrate)
    sub.add_parser("hash-password", help="hash a local admin password").set_defaults(
        func=cmd_hash_password
    )
    sub.add_parser("gen-secret", help="generate a FIREPLAN_SECRET_KEY").set_defaults(
        func=cmd_gen_secret
    )
    sub.add_parser("worker", help="run background jobs (prices, FX, valuations)").set_defaults(
        func=cmd_worker
    )
    p = sub.add_parser("seed-demo", help="create a fictional demo household")
    p.add_argument("--email", default="demo@example.com", help="admin login of the demo household")
    p.add_argument(
        "--replace",
        action="store_true",
        help="if the email already has a household, DELETE that household first",
    )
    p.set_defaults(func=cmd_seed_demo)
    p = sub.add_parser("export-openapi", help="write the OpenAPI schema as JSON")
    p.add_argument("output", nargs="?", default="-")
    p.set_defaults(func=cmd_export_openapi)

    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()

# Backups

fireplan keeps everything in Postgres, including the original files you import. There are two
ways to get it out:

| | `pg_dump` | JSON export (Settings → Export and import) |
|---|---|---|
| What | The whole database: every household, logins, job history, IBKR Flex tokens (encrypted) | One household's data, minus logins, invitations, derived data and secrets ([ADR 0012](adr/0012-household-export.md)) |
| Restores into | An empty database (or over the old one) | A new, empty household; never merged |
| Versions | Same or newer fireplan (the backend migrates on start) | Any fireplan that reads the file's `format_version` |
| Use it for | Regular backups, moving the server, disaster recovery | Moving a household to another deployment, a readable copy you own, starting over |

Use `pg_dump` for regular backups. It's the only one that keeps IBKR Flex tokens, and it
restores exactly. Use the JSON export to move between deployments or to keep a portable copy.

## `pg_dump` with Docker Compose

Run these in the directory with `docker-compose.yml`.

Back up (custom format, compressed):

```sh
docker compose exec -T postgres pg_dump -U fireplan -Fc fireplan > fireplan-$(date +%F).dump
```

Keep the `.env` too (or at least `FIREPLAN_SECRET_KEY`). IBKR Flex tokens in the dump are
encrypted with it. Restored with another key, the sync can't read them and you enter them again.
Keep the dump somewhere other than the server, and treat it as sensitive: it holds your whole
financial history.

A nightly cron entry, keeping 30 days:

```sh
0 3 * * * cd /srv/fireplan && docker compose exec -T postgres pg_dump -U fireplan -Fc fireplan > backups/fireplan-$(date +\%F).dump && find backups -name 'fireplan-*.dump' -mtime +30 -delete
```

Restore (replaces everything in the database). Stop the app first, so nothing writes while
the restore runs:

```sh
docker compose stop web worker backend
docker compose exec -T postgres pg_restore -U fireplan -d fireplan --clean --if-exists --no-owner < fireplan-YYYY-MM-DD.dump
docker compose start backend worker web
```

To check a dump without touching the live data, restore it into a scratch database:

```sh
docker compose exec postgres createdb -U fireplan fireplan_check
docker compose exec -T postgres pg_restore -U fireplan -d fireplan_check --no-owner < fireplan-YYYY-MM-DD.dump
docker compose exec postgres psql -U fireplan -d fireplan_check -c "SELECT count(*) FROM transactions"
docker compose exec postgres dropdb -U fireplan fireplan_check
```

## JSON export and import

In Settings, an admin can:
- **Export household:** downloads `fireplan-household-YYYY-MM-DD.json`.
- **Import a household export:** only into a household with no data yet. On a new deployment
  that's the household created at your first sign-in.

The file includes:
- The household's settings and people.
- Providers, accounts with their tags, valuations and held sync rows.
- Instruments with their symbols, allocation and every price.
- Transactions.
- Imports, with their original files (base64) and staged rows.
- Planner scenarios, including pinned pots.

It leaves out:
- Logins and invitations: re-invite members afterwards.
- IBKR Flex tokens: enter them again in Settings → Providers.
- Data that is rebuilt: daily valuations (a revalue runs after the import), job history and the
  online lookup cache.

Every object gets a new ID on import, so the same file can be imported on several deployments.
The whole file is checked before anything is written, and the import runs in one transaction:
a bad file changes nothing. Files are limited to 100 MB. Use `pg_dump` for anything bigger.

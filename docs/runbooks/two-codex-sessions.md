# Two Codex CLI sessions

Use exactly two interactive terminals, with independent worktrees of this
repository. The original checkout stays on `main` for integration and does not
need a third Codex session. Existing diagnostic worktrees are unrelated.

| Area | Sibling working folder | Branch | Local development URL |
| --- | --- | --- | --- |
| Complaints | `HB-Biogas-Telegram-Bot-complaints` | `codex/complaints` | http://127.0.0.1:8001 |
| Portal | `HB-Biogas-Telegram-Bot-portal` | `codex/portal` | http://127.0.0.1:8002 |

## Open or resume

Run from the original repository in two separate PowerShell terminals:

```powershell
# Terminal 1
.\scripts\start_codex_session.ps1 Complaints

# Terminal 2
.\scripts\start_codex_session.ps1 Portal
```

Use the same command with `-Resume` to continue the latest session in that
area's folder. Codex's default resume filtering uses the current directory;
do not add `--all` or run an unscoped `resume --last` from the original checkout.
Close an existing session before resuming its area. Omit `-Resume` to start a
fresh conversation without changing the area's files or branch.

`-Check` validates the folder, branch, dependencies and local database target
without opening an interactive Codex session. These commands do not change
Codex authentication, model selection or permission settings. The launcher
restores the caller's environment and directory when it exits.

The two sessions have separate conversation histories. Give each one its own
issue and relevant context. They can inspect the same repository history, but
one session does not automatically receive the other's new work or messages.

## Scope and shared changes

- Complaints owns its Mini App and related complaint services, imports,
  reporting, evidence, publication and tests.
- Portal owns its Mini App and related intake, pipeline, visits, decisions,
  orders, reporting, publication and tests.
- Both must read the existing root `AGENTS.md`. Shared models, migrations,
  configuration, UI helpers and the UI review registry are not exclusive to
  either area. Change them only when needed and list them in the handoff.
- Each session commits only its reviewed task on its own branch. Neither
  should switch the other worktree's branch or edit the other's working files.
- Worktrees isolate code edits, not external services or credentials. Production
  reads/writes, imports and deployments retain the repository's existing rules.

## Local environments and tests

Each worktree has its own ignored `.env`, `.venv`, `node_modules`, SQLite file
and `test-results` folder. No production `.env`, credentials or customer data
are copied. Python uses the pinned requirements and the supported 3.12 runtime;
Node dependencies use `npm ci` from the root lockfile. Browser frontend
dependencies are separate and only needed when a task actually targets that
frontend. The normal Telegram tests use the root dependencies.

The launcher forces an area-local SQLite URL and clears inherited PostgreSQL
test selection. It activates that area's Python environment for the child
session. Use `.venv/Scripts/python.exe` for Django. For a development
server, run `manage.py migrate` on the local database, then
`manage.py runserver 127.0.0.1:8001` for Complaints or `127.0.0.1:8002` for Portal.
No development server is started automatically. Local data is synthetic;
Telegram authentication and independent workflow authorization remain enabled.

PostgreSQL-only tests use `config.settings_test_postgres` and a loopback server.
Set `TEST_DATABASE_URL` inside the relevant session to a dedicated database
named `jbl_complaints_test` or `jbl_portal_test`, then use the existing
`scripts/test_postgres.ps1` helper with focused test labels. Its database helper
can prepare the named database with an appropriately authorized local test
role. Django also derives distinct test database names from those URLs. Never
run both sessions against the same PostgreSQL test database.

## Integrate completed work

Stop edits in the area being integrated and commit its tested changes. From
one terminal, use the original clean `main` checkout to merge the completed
branch. Merge one area at a time; inspect overlapping shared files and resolve
any Django migration branches with a checked-in merge migration. Run the
affected checks on the combined result before any separately requested push
or deployment. Do not have both sessions merge into `main` concurrently.

Before the next task, merge the updated `main` into each clean area branch,
one at a time. Existing work in progress must be committed or otherwise
explicitly preserved before updating that branch. Do not reset or clean it.

## Recreate missing worktrees

From the original clean checkout, after verifying the paths are unused:

```powershell
git worktree add -b codex/complaints ../HB-Biogas-Telegram-Bot-complaints main
git worktree add -b codex/portal ../HB-Biogas-Telegram-Bot-portal main
```

If an area branch already exists, use `git worktree add <path> <branch>` instead
of `-b`; never overwrite an existing folder or active worktree. Create each
`.venv` using `uv venv --python 3.12 .venv`, install its pinned requirements with
`uv pip install --python .venv/Scripts/python.exe -r requirements.txt`, and run
`npm ci`. Add a local-only `.env` with a newly generated Django secret, DEBUG
enabled, loopback hosts/origins and that worktree's SQLite URL. Leave real
provider credentials unset and email delivery disabled. Then run the launcher
with `-Check` for each area.

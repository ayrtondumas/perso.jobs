# perso.jobs

Job-search tracker for `jobs.tonton.company`: a multi-user MCP server and website. The specification is in [AGENTS.md](AGENTS.md).

- `GET /health` is public.
- `GET /login` offers Google sign-in and email + password login. `GET /signup` creates a password account. Any Google account with a verified email can create a tenant; password accounts get a separate `local_<uuid>` tenant. The website uses a signed HttpOnly session cookie.
- `POST /mcp` is the Streamable HTTP MCP server. Each user creates a personal Bearer token on `/tokens`. `post_job` creates `proposed` jobs unless `already_applied` is `true`, which logs an already-submitted application as `applied`.
- `/` is the signed-in user's board of accepted applications, with a `/suggested` inbox (`/proposed` redirects there), job history, a month calendar, and `/tokens` for MCP credentials. A signed-in user with no jobs yet sees a first-login MCP setup page on `/`; `/?board=1` opens the empty board. The signed-in user can permanently delete a job from `/jobs/<job_id>` (`POST /jobs/<job_id>/delete`). MCP has no delete tool.
- `/static/bulma.min.css` and `/static/app.css` are vendored stylesheets served by the Lambda. Mingzat is self-hosted as `/static/mingzat-latin-400.woff2` and `/static/mingzat-latin-ext-400.woff2`.

The website UI uses Bulma `bulma@1.0.4` (MIT, https://bulma.io), vendored as `src/jobs/static/bulma.min.css`. Typography uses Mingzat (SIL OFL 1.1). See `src/jobs/static/README.md`.

## Runtime parameters

The Lambda reads these SSM parameters in `eu-north-1` at runtime:

- `/jobs/auth/google/client`
- `/jobs/auth/google/secret`
- `/jobs/session-secret`

Create or rotate them with `scripts/create-secrets.sh`. Provide `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` in the environment. The script never prints secret values. `/jobs/session-secret` must exist in SSM before the Lambda can sign sessions.

Google Cloud OAuth redirect URI:

`https://jobs.tonton.company/auth/google/callback`

```bash
uv run pytest -q
```

Pull requests run the tests. A merge to `main` deploys `infra/` with OpenTofu, using a short-lived AWS role.

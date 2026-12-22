# perso.jobs

Job-search tracker for `jobs.tonton.company`: an MCP server for a bot and a private website. The specification is in [AGENTS.md](AGENTS.md).

- `GET /health` is public.
- `POST /mcp` is the Streamable HTTP MCP server for the ops bot (`Authorization: Bearer` with `/jobs/ops-token`). `post_job` creates `proposed` jobs unless `already_applied` is `true`, which logs an already-submitted application as `applied`.
- `/` is the private website: Kanban board of accepted applications, a `/suggested` inbox for jobs waiting for review (`/proposed` redirects there), job history, and a month calendar of meetings and application events. Login uses `/jobs/user-secret`.
- `/static/bulma.min.css` and `/static/app.css` are vendored stylesheets served by the Lambda.

The website UI uses Bulma `bulma@1.0.4` (MIT, https://bulma.io), vendored as `src/jobs/static/bulma.min.css`. See `src/jobs/static/README.md`.

```bash
uv run pytest -q
```

Pull requests run the tests. A merge to `main` deploys `infra/` with OpenTofu, using a short-lived AWS role.

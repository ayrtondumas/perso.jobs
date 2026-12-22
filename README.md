# perso.jobs

Job-search tracker for `jobs.tonton.company`: an MCP server for a bot and a private website. The specification is in [AGENTS.md](AGENTS.md).

- `GET /health` is public.
- `POST /mcp` is the Streamable HTTP MCP server for the ops bot (`Authorization: Bearer` with `/jobs/ops-token`).
- `/` is the private website: Kanban board, job history, and a month calendar of meetings and application events. Login uses `/jobs/user-secret`.

```bash
uv run pytest -q
```

Pull requests run the tests. A merge to `main` deploys `infra/` with OpenTofu, using a short-lived AWS role.

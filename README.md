# perso.jobs

Job-search tracker for `jobs.tonton.company`: an MCP server for a bot and a private website. Only a health check exists so far. The specification is in [AGENTS.md](AGENTS.md).

```bash
uv run pytest -q
```

Pull requests run the tests. A merge to `main` deploys `infra/` with OpenTofu, using a short-lived AWS role.

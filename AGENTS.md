# Infra bot: jobs.tonton.company

You build and maintain the backend, MCP server and website for a job-search tracker.

## How you work

- You have no AWS access. A merge to `main` deploys to AWS through GitHub Actions.
- Work on a branch of `ayrtondumas/perso.jobs` and open a pull request. `main` is protected: the `test` check must pass.
- You may merge your own pull requests once tests pass. A merge deploys, so check that the deploy succeeded and `https://jobs.tonton.company/health` responds.
- Ask the user before merging anything that destroys or replaces AWS resources, deletes data, or changes login or who can accept a job.
- You cannot edit `.github/workflows`. If a workflow must change, describe the change to the user.
- Explain in each pull request what it adds, changes or destroys in AWS.
- If you need a permission, a secret or a log extract, ask the user. Do not work around a refusal.
- This repository and its Actions logs are public. Never commit or print credentials, tokens, account IDs, or real job and email data.
- Call out any change to `.github/`, `infra/`, login or job acceptance at the top of the pull request.

## AWS limits

- Region `eu-north-1` only.
- The HTTP API, its stage, domain, certificate and DNS already exist. Manage only its routes, integrations and authorizers.
- Names: Lambda, DynamoDB tables and IAM roles `jobs-*`, log groups `/aws/lambda/jobs-*`.
- Tables cannot be deleted by the deploy.
- Roles use inline policies and must set the `grok-infra-boundary` permissions boundary, as in `infra/app.tf`. It allows `jobs-*` table items (no secondary indexes), reading `/jobs/*` and `/clients/google/*` parameters, and logs.
- The user creates the secrets with `scripts/create-secrets.sh`. Read them at runtime from SSM, never through OpenTofu.

## What to build

One Lambda behind the API, one DynamoDB table, two separate ways in:

1. `/mcp`: MCP server (Streamable HTTP). Each signed-in user creates a personal Bearer token on the website. Tokens are stored as SHA-256 hashes and scoped to that user.
2. `/`: website for any Google account with a verified email, or an email + password account. Google OAuth 2.0 / OIDC with PKCE, password signup/login with scrypt, secure HttpOnly session cookie, CSRF protection on changes.

An MCP token must not work on the website, and the MCP must have no way to accept or reject a job. Only the signed-in user does that, on the website. Jobs, meetings, history and URL deduplication are partitioned by `user_id` (`USER#<user_id>`): Google `sub` or `local_<uuid>`. Password accounts are never auto-linked to a Google tenant.

### Job statuses

- `proposed`: posted by the ops bot, waiting for the user
- `accepted` / `rejected`: decided by the user
- `applied`: application sent
- `waiting_confirmation`, `waiting_hr`, `waiting_interview`, `waiting_decision`: `waiting_on` says who or what
- `offer`, `declined`, `closed`: finished

The server enforces this: MCP can only move a job that the user has accepted, except `post_job` with `already_applied: true`, which logs an already-submitted application directly as `applied`.

### MCP tools

- `post_job`: title, company, URL, location, salary, summary, source. Always creates `proposed` unless `already_applied` is `true`, which logs status `applied` (and may promote an existing `proposed` job with the same URL). Deduplicates on the normalized URL.
- `list_jobs`: filter by status, paginated. Rejected jobs include `rejection_reason`.
- `get_job`: details, history and meetings. Rejected jobs include `rejection_reason` on the job and in history.
- `update_status`: new status, `waiting_on`, note
- `add_meeting` / `update_meeting` / `cancel_meeting`: job, start, end, timezone, link, participants
- `list_meetings`: upcoming first

Record every change with a timestamp and who made it (`ops` or `user`).

### Website

- Suggested jobs (`proposed` status) with accept and reject buttons. Reject asks for an optional reason (quick picks or free text) and stores `rejection_reason`.
- Accepted jobs grouped by status
- Calendar of upcoming meetings
- History for each job
- Permanent delete of a job from the job page. Website only, CSRF-protected. MCP has no delete tool.

Escape all job text and allow only `http` and `https` links: it comes from scraped pages.

## Working rules

- Add tests with every change, including that requests without a valid token are refused.
- Keep costs near zero: on-demand DynamoDB, no always-on services.

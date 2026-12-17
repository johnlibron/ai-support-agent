# Production connectors

Out of the box the agent only reads the GitHub repository. Connectors give it read-only access to the systems behind production. Each one is **off until you add its settings** to `.env`; nothing else needs to change.

```bash
uv run support-agent connectors     # which are on, and what each still needs
```

```
on   database     Read-only SQL on a Postgres database (a read replica, ideally)
off  logs         ...  (set LOGS_BACKEND)
```

Every connector is read-only, and its results are treated as customer data: secrets, `password=…` values, email addresses and phone numbers are masked before the model sees them (see [Secrets](github-setup.md#secrets)).

Install the extras a connector needs with `uv sync --extra <name>`, or everything with `uv sync --all-extras`.

## Database (Postgres)

`uv sync --extra database`

| Setting | Required | Default | |
|---|---|---|---|
| `DATABASE_URL` | yes | | `postgresql://user:password@host:5432/db` |
| `DATABASE_MAX_ROWS` | | `200` | Rows returned per query |
| `DATABASE_TIMEOUT_MS` | | `5000` | Statement and lock timeout |
| `DATABASE_HIDDEN_COLUMNS` | | passwords, tokens, keys, card and tax numbers, email, phone, address, birth date | Regex of column names the agent may not query and that are masked in results |

Tools: `db_list_tables`, `db_describe_table`, `db_run_sql`.

The model writes its own `SELECT`s, because the useful questions during an incident are the ones nobody prepared a query for. The safety comes from layers, strongest first:

1. **A read-only database user, on a read replica.** This is the real boundary; set it up before anything else:

   ```sql
   create role support_agent login password '...' connection limit 3;
   alter role support_agent set default_transaction_read_only = on;
   alter role support_agent set statement_timeout = '5s';
   grant connect on database app to support_agent;
   grant usage on schema public to support_agent;
   grant select on all tables in schema public to support_agent;
   -- take personal columns away entirely, for example:
   revoke select on users from support_agent;
   grant select (id, created_at, status) on users to support_agent;
   ```

2. **A read-only transaction.** Every query runs inside `BEGIN READ ONLY … ROLLBACK` with `statement_timeout` and `lock_timeout`, tagged `application_name=support-agent` so it shows up in `pg_stat_activity` and audit logs. Tested against Postgres 16: an `INSERT` that skips the SQL check still fails with "cannot execute INSERT in a read-only transaction".
3. **A SQL check before it runs** (parsed with [sqlglot](https://github.com/tobymao/sqlglot)): exactly one statement; `SELECT`, `WITH` and `UNION` only; no data-modifying CTEs, `SELECT INTO`, `FOR UPDATE`, `SET` or transactions; no dangerous functions (`pg_sleep`, `dblink`, `pg_read_file`, `nextval`, `set_config`, advisory locks…); no hidden columns, even in a `WHERE`.
4. **Caps on what comes back**: 200 rows and about 60 KB, with hidden columns masked by name.
5. **The prompt** asks the model to describe a table before querying it and to select only what it needs. This is the weakest layer and only guidance.

## Logs

One tool, `search_logs`, newest entries first, over one of two backends. Loki also gets `list_log_labels`, so the model can find the right `app` or `service` label before searching.

| Setting | Required | Default | |
|---|---|---|---|
| `LOGS_BACKEND` | yes | | `loki` or `gcp` |
| `LOGS_DEFAULT_HOURS` | | `24` | Window when the model gives none |
| `LOGS_MAX_HOURS` | | `168` | Longest window it may ask for |
| `LOGS_MAX_ENTRIES` | | `100` | Entries per search |

### Grafana Loki

| Setting | Required | |
|---|---|---|
| `LOKI_URL` | yes | e.g. `http://loki:3100` or your Grafana Cloud Loki URL |
| `LOKI_USER` + `LOKI_TOKEN` | | Basic auth (Grafana Cloud: the stack's user ID and an access policy token with `logs:read`) |
| `LOKI_TOKEN` alone | | Sent as a bearer token |
| `LOKI_TENANT` | | `X-Scope-OrgID` for a multi-tenant Loki |
| `LOKI_MAX_GB` | | `10`: the most one query may read |

Before each search the agent asks Loki's index how many bytes the stream selector covers in that window, and refuses anything over `LOKI_MAX_GB`. Broad log queries are the easiest way for an agent to run up a bill.

### Google Cloud Logging

`uv sync --extra gcp`

| Setting | Required | |
|---|---|---|
| `GCP_PROJECT` | yes | The project whose logs to search |

It uses Application Default Credentials: run `gcloud auth application-default login` on your machine, or run the agent as a service account. That identity needs only **Logs Viewer** (`roles/logging.viewer`) on the project.

## Helpdesk tickets

Tools: `helpdesk_get_ticket` (the ticket and its latest 20 comments) and `helpdesk_search` (other customers with the same problem). Mention a ticket in Slack, `@support-agent ticket 4211: checkout fails`, and the model reads it first.

| Setting | Required | |
|---|---|---|
| `HELPDESK` | yes | `zendesk` or `freshdesk` |
| `ZENDESK_SUBDOMAIN`, `ZENDESK_EMAIL`, `ZENDESK_API_TOKEN` | for Zendesk | Admin Center → Apps and integrations → Zendesk API → add an API token. Use an agent account with the lightest role that can read tickets. |
| `FRESHDESK_DOMAIN`, `FRESHDESK_API_KEY` | for Freshdesk | `acme` for `acme.freshdesk.com`; the key is under Profile settings → View API key |

Another helpdesk is one class with `ticket()` and `search()` in [`connectors/helpdesk.py`](../src/support_agent/connectors/helpdesk.py).

## Jira

Tools: `jira_get_issue` (description and latest 15 comments, flattened from Atlassian's document format) and `jira_search` (JQL).

| Setting | Required | |
|---|---|---|
| `JIRA_BASE_URL` | yes | `https://your-site.atlassian.net` |
| `JIRA_EMAIL` | yes | The account the token belongs to |
| `JIRA_API_TOKEN` | yes | [id.atlassian.com → Security → API tokens](https://id.atlassian.com/manage-profile/security/api-tokens). A scoped token with `read:jira-work` is enough. |

Both connectors only read. The agent never comments on or changes a ticket.

## Cloud Run deployments

`uv sync --extra gcp`

Tools: `list_services` and `list_deployments`. For a service, the newest revisions with when each was deployed, how much traffic it serves, whether it is ready, and the git commit it was built from. The model can then tell whether the problem began with a deployment, and compare the running commit with the default branch.

| Setting | Required | |
|---|---|---|
| `CLOUD_RUN_REGION` | yes | e.g. `us-central1` |
| `CLOUD_RUN_PROJECT` | yes, or `GCP_PROJECT` | The project the services run in |
| `CLOUD_RUN_SERVICES` | | Comma-separated allow-list; leave empty for every service in the region |

The commit is read, in order, from a revision label or annotation named `commit-sha` (or `git-sha`, `git_commit`…), an environment variable `COMMIT_SHA`, `GIT_SHA`, `GIT_COMMIT` or `SOURCE_VERSION`, or an image tag that looks like a SHA. The simplest way to make it reliable is to deploy with `gcloud run deploy … --labels commit-sha=$COMMIT_SHA`.

Credentials work as for Cloud Logging (Application Default Credentials), and are only looked up when a tool is first used. The identity needs **Cloud Run Viewer** (`roles/run.viewer`) and nothing else.

## Least privilege, in one place

| Connector | Give the agent | Never give it |
|---|---|---|
| Database | a `SELECT`-only role on a read replica, personal columns revoked | the app's own user, or the primary |
| Loki | a read-only token for the production tenant | a token that can push or delete |
| Cloud Logging | `roles/logging.viewer` | `roles/logging.admin`, private logs viewer |
| Zendesk / Freshdesk | an agent account with the lightest role that reads tickets | an admin token |
| Jira | a token scoped to `read:jira-work` | a token from an admin account |
| Cloud Run | `roles/run.viewer` | `roles/run.developer` or anything that deploys |

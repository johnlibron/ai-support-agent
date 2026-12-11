# Create the Slack app

The agent connects to Slack over **Socket Mode**: it opens an outgoing WebSocket to Slack, so it needs no public URL, no tunnel and no server. Everything here works on Slack's free plan.

## 1. Get a workspace to play in

Use a workspace you own, not your employer's. Making one is free at <https://slack.com/get-started>. Create a channel for testing, for example `#support-sandbox`.

## 2. Create the app from the manifest

1. Open <https://api.slack.com/apps> and click **Create New App**.
2. Choose **From a manifest**, pick your workspace, and choose YAML.
3. Paste the contents of [`manifest.yml`](../manifest.yml), click **Next**, then **Create**.

The manifest sets everything you would otherwise click through by hand:

| Setting | Why |
|---|---|
| `socket_mode_enabled: true` | Events arrive over a WebSocket instead of HTTP requests to your server. |
| `bot_events: app_mention` | Slack sends an event when someone writes `@support-agent ...` in a channel the bot is in. |
| `app_mentions:read` | Permission to receive those mentions. |
| `chat:write` | Permission to post replies. |
| `reactions:write` | Permission to add the 👀 and ✅ reactions that show progress. |
| `interactivity.is_enabled` | Lets clicks on the report's **Open draft PR** buttons reach the agent. With Socket Mode they arrive over the same WebSocket, so no Request URL is needed. |

When you change the manifest later, paste the new version under **App Manifest** in the app's settings and reinstall the app if Slack asks.

## 3. Make the two tokens

| Token | Where | Starts with | Goes in |
|---|---|---|---|
| App-level token | **Basic Information** → **App-Level Tokens** → **Generate Token and Scopes**. Name it `socket`, add the `connections:write` scope. | `xapp-` | `SLACK_APP_TOKEN` |
| Bot token | **Install App** → **Install to Workspace** → **Allow**, then copy **Bot User OAuth Token**. | `xoxb-` | `SLACK_BOT_TOKEN` |

```bash
cp .env.example .env   # then paste both tokens into .env
```

`.env` is git-ignored. Never commit tokens. If one leaks, regenerate it on the same page.

## 4. Run it and invite the bot

```bash
uv run support-agent run
```

You should see `⚡️ Bolt app is running!`. In Slack, in your test channel:

```
/invite @support-agent
@support-agent checkout returns 500 when the cart has a discount code
```

The bot adds 👀 to your message, answers in a thread and adds ✅ when it is done. Mention it with nothing else and it asks what is wrong.

## How an event flows

```mermaid
sequenceDiagram
    participant U as You in Slack
    participant S as Slack
    participant A as support-agent (your machine)
    A->>S: open WebSocket (xapp- token)
    U->>S: @support-agent checkout returns 500
    S->>A: app_mention event
    A->>S: ack (Bolt does this for you)
    A->>S: reactions.add, chat.postMessage (xoxb- token)
    S->>U: reply in the thread
```

## Troubleshooting

| Symptom | Fix |
|---|---|
| `invalid_auth` on start | The bot token is wrong or the app was reinstalled. Copy the current `xoxb-` token again. |
| Starts, but mentions do nothing | The bot is not in the channel (`/invite @support-agent`), or `app_mention` is missing under **Event Subscriptions**. |
| `missing_scope` in the log | A scope was added to the manifest after install. Reinstall the app from **Install App**. |
| Two replies for one mention | Two copies of the agent are running. Socket Mode spreads events across every open connection. |

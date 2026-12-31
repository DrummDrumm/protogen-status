# Protogen Systems · Plugin Status

Keeps one message in the staff-only **#plugin-status** Discord channel up to date, every 30 minutes, for each plugin:

| | Where it comes from |
|---|---|
| 🟢 **Live** | The commit PluginHub ships: `CometWorks/se1-pulsar-hub/Plugins/<plugin>.xml` (the hub, formerly StarCpt/PluginHub) |
| 🟡 **Submitted** | Your open pull requests on PluginHub that change that plugin's file |
| 🔵 **In development** | Commits in the plugin's repo newer than the live one |
| 📢 **Announced** | The version recorded in `announced.json` (what Discord was told) |

Versions are read from each repo's `Directory.Build.props` or `ClientPlugin/BuildVersion.cs`.

The message is **edited in place**, so the channel doesn't fill up. When something changes, a short note is posted under it:
- 🚀 an update **went live** on PluginHub (reminder to announce it)
- 📤 a new update was **submitted** to PluginHub

Turn the notes off with `"post_changes": false` in `plugins.json`.

## Setup (about 10 minutes)

### 1. Create the repo
1. On GitHub, create a new repository, for example **protogen-status**.
   - **Public** is recommended: Actions minutes are free and unlimited. Nothing in it is secret (the webhook goes in a secret, below).
   - **Private** works too, but uses about 1,500 of the free 2,000 Actions minutes a month. Change the schedule to hourly (`7 * * * *`) to halve that.
2. Upload every file from this folder, **including the hidden `.github` folder**. GitHub's web uploader can skip hidden folders, so check that `.github/workflows/status.yml` is there. If it's missing, use **Add file → Create new file**, type `.github/workflows/status.yml` as the name and paste the contents.

### 2. Create the Discord webhook
1. In Discord, hover over **#plugin-status** and click **⚙️ Edit Channel → Integrations → Webhooks → New Webhook**.
2. Name it **Plugin Status** and click **Copy Webhook URL**.
3. Keep the URL private: anyone who has it can post in the channel.

### 3. Add the webhook as a secret
1. In the GitHub repo, go to **Settings → Secrets and variables → Actions → New repository secret**.
2. Name: `DISCORD_WEBHOOK`. Value: the webhook URL. Save.

### 4. Allow the workflow to save its state
**Settings → Actions → General → Workflow permissions** → choose **Read and write permissions** → Save.
(The workflow saves the Discord message ID in `state.json` so it can edit the same message every time.)

### 5. Run it
1. Open the **Actions** tab. If GitHub asks, click **I understand my workflows, go ahead and enable them**.
2. Click **Plugin status → Run workflow**.
3. The status message appears in #plugin-status within a minute. **Pin it.**

From then on it updates itself every 30 minutes.

## Day to day

**After you announce a release in #announcements**, edit `announced.json` on GitHub (the ✏️ button) and set that plugin's version, for example:

```json
"Suit HUD": "0.2.1",
```

Committing the change refreshes the board straight away. Until you do, that plugin shows **📢 Needs announcement** whenever PluginHub has a newer version than the one you recorded.

**New plugin?** Add a line to `plugins.json` with its name, its PluginHub file name and its repo. It shows as ⚪ *Not on PluginHub* until its PR is opened or merged.

**Other people's PRs** aren't counted. Only PRs by the accounts in `"authors"` in `plugins.json` are.

## Troubleshooting

| Problem | Fix |
|---|---|
| Run fails with `DISCORD_WEBHOOK is not set` | Step 3: check the secret's name exactly |
| Run fails at **Save state** with a 403 | Step 4: workflow permissions must be Read and write |
| A second status message appeared | The old one was deleted, or `state.json` was reset. Delete the extra message and pin the new one |
| Board stopped updating | GitHub pauses scheduled workflows in repos with no activity for 60 days. Open **Actions** and re-enable it |
| A plugin shows ⚠️ Check failed | Usually a renamed repo or PluginHub file. Fix its entry in `plugins.json` |

Testing locally: `python status.py --dry-run` prints the message instead of posting it. Set `GITHUB_TOKEN` to a personal token first to avoid GitHub's low anonymous rate limit.

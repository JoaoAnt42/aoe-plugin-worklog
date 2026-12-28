# aoe-plugin-worklog

An [Agent of Empires](https://github.com/agent-of-empires/agent-of-empires) plugin that shows the tasks worklog as an aoe session. It shows every project of the `tasks` CLI in a table with its task counts, lets you open a project to see its tasks, and acts on them with keys. With [PR Sweep](https://github.com/JoaoAnt42/aoe-plugin-pr-sweep), it also lists the pull requests that wait for your review, and yours whose feedback reached no session. It counts the pull requests you have open per project and lists their links. PR Sweep also tells it which projects get automatic reviews and which are active. It's a terminal program, so it works in the aoe TUI, the web dashboard and on a phone.

## See it

https://github.com/user-attachments/assets/d78bc464-fbec-4ad9-8c6a-493e6e49059f

The video is an illustration with made-up projects and tasks, not a recording of a real session. It shows Worklog 0.4.0 and was made on 2026-12-20.

Music: ["Heroic Age"](https://incompetech.com/music/royalty-free/mp3-royaltyfree/Heroic%20Age.mp3) by Kevin MacLeod ([incompetech.com](https://incompetech.com)), licensed under [Creative Commons: By Attribution 4.0](https://creativecommons.org/licenses/by/4.0/). Trimmed, faded and loudness-normalised for the video.

## Requirements

- aoe 1.29.0 or newer (plugin API 43).
- Python 3.11 or newer as `python3` on PATH. There is no build step and nothing to install.
- The `tasks` CLI on PATH. The plugin reads and writes the worklog only through it.
- The `aoe` CLI on PATH, to send a question about a task or PR to a session and to open Worklog on start.
- Optional: PR Sweep, for the pull requests and the `auto`, `active` and `open` columns. See [PRs that wait for your review](#prs-that-wait-for-your-review), [Your PRs whose feedback reached no session](#your-prs-whose-feedback-reached-no-session), [Your open pull requests](#your-open-pull-requests) and [Auto review and active](#auto-review-and-active).
- Linux, for "Open Worklog when aoe starts". The rest works anywhere aoe does.

## Install

```bash
aoe plugin install gh:JoaoAnt42/aoe-plugin-worklog
aoe add --tool worklog --no-sandbox ~
```

To try a local clone, run `aoe plugin install --dev <path to the clone>` instead of the first command.

Updating from a version before the open-on-start switch asks for two new permissions:

- `runtime.worker`, to run a background worker.
- `process.spawn`, to start processes.

aoe reopens only sessions that have an agent conversation, and Worklog has none. So the plugin runs `aoe` itself to start it. The worker runs while aoe does, also with the switch off.

## Needs you

The first line of every screen reads `N needs you`, or `nothing needs you`. The session row in aoe reads `waiting` while N is 1 or more, and `idle` otherwise.

A task counts once if any of these is true:

- a follow-up is due: its `when` says `now`, or is a date or a `YYYY-MM-DD HH:MM UTC` time that has passed
- its status is `todo`
- it has `waiting` set
- it links one of [your PRs whose feedback reached no session](#your-prs-whose-feedback-reached-no-session)

Each pull request under `asked` also counts once, and so does each of those PRs of yours that no task links. In a list over 1 hour old, neither counts, though your PRs stay under `me`, and a task counts only for the other reasons above. Other pull requests don't count. Blockers don't count either, because they wait on someone else.

## PRs that wait for your review

Worklog doesn't ask GitHub or Azure DevOps itself. PR Sweep does, and writes the list to `to-review.json`. To get the list:

1. Install a PR Sweep version that has the `worklog_project` repo setting.
2. Set `worklog_project` on each repo you review. Use a project name as `tasks projects` prints it.
3. Wait for PR Sweep to run.

PR Sweep decides which pull requests are listed. Worklog reads the file from `$XDG_STATE_HOME/aoe-pr-sweep/`, or `~/.local/state/aoe-pr-sweep/` if `XDG_STATE_HOME` isn't set.

- The overview counts them per project: `asked` has the ones with a review request that names you, and `prs` the rest. A team's request doesn't count. PR Sweep's [guide](https://github.com/JoaoAnt42/aoe-plugin-pr-sweep/blob/main/docs/guide.md#prs-that-wait-for-your-review) has the exact rules. An older PR Sweep doesn't mark them, so they all go under `prs`. A project with pull requests and no tasks still gets a row.
- The project view lists them last, under `asked` and then `prs`, newest commit first in each. `opened` marks one that PR Sweep already opened a review session for. The mark can go away once the pull request no longer asks for your review.
- `Enter` on a pull request shows its title, repo, author, age and URL. The age is that of the newest commit.
- If PR Sweep couldn't read a repo, the project view says which one and why, on one line cut to the width.
- With no file, no pull requests show.
- The status line says so if the file is malformed, or if it's over 1 hour old. Set PR Sweep's `frequency_minutes` to 45 or less, so the list doesn't get that old between runs. Its default is 20.

## Your PRs whose feedback reached no session

PR Sweep also writes your own pull requests to `to-review.json`, under `mine`, when their review feedback, red CI or merge conflict reached no session. You need a PR Sweep newer than 0.12.1 for this, and `worklog_project` set on the repo. With an older PR Sweep, nothing changes.

- A task that links such a PR moves to `me`, whichever project the task is in. It shows one `PR #<n>: <reason>` line per PR, under its title and in its detail.
- A PR that no task links gets its own row under `me` in the repo's project, with the same line under its title. A project with no tasks still gets a row.
- A link matches the PR's URL even if the case or a trailing slash differs.
- `Enter` on such a row shows its title, repo, reason and URL.

## Your open pull requests

PR Sweep also writes every pull request you have open to `to-review.json`, under `open`. Drafts count, and so do paused repos. You need a PR Sweep newer than 0.13.0 for this, and `worklog_project` set on at least one repo.

- On GitHub, it reads every repo each account in PR Sweep's settings can see. On Azure DevOps and GitLab, it reads only the repos in PR Sweep's settings.
- The `open` column is the last one in the overview. It counts your open pull requests per project. It reads `·` for none, and `–` with no file or an older PR Sweep.
- A pull request counts under the project of its repo in PR Sweep's settings. If the repo has no project there, it counts under the project of a task that links the pull request. If several tasks link it, the lowest task id wins.
- Otherwise it counts under `Others`. That's the last row, and it shows only when it has pull requests. If `tasks projects` has a project called `Others`, both share one row.
- `o` lists them by project, each with its title, repo and URL. `draft` marks a draft.
- They don't count in `needs you`.
- With no file or an older PR Sweep, the list says `no list from PR Sweep`.
- If PR Sweep couldn't read an account or repo, the status line says `open PRs incomplete, press o`. The list starts with one line per error, cut to the width.

## Auto review and active

The overview has two columns after the project name. Both come from PR Sweep's settings, through `to-review.json`. You need a PR Sweep newer than 0.12.2 for this, and `worklog_project` set on the repo.

- `auto` shows the repo's review setting in PR Sweep. `on` means it reviews pull requests by itself. `ask` means only when your review is requested. `off` means it doesn't. `part` means the project's repos differ. The value stays the same while the repo is paused, though no review runs.
- `active` is `yes` if any of the project's repos isn't paused, else `no`. You pause a profile with PR Sweep's `paused_profiles` setting. While a repo is paused, your own pull requests on it don't show under `me`, but they still count in `open`. Other people's are still listed.
- A repo that PR Sweep couldn't load doesn't count in either column.
- Both read `–` when there's nothing to go on: the project has no repo that PR Sweep could load, there's no file, or PR Sweep is older.

## Keys

The screen has three levels, plus the list of your open pull requests.

- **Overview.** One row per project in `tasks projects`, also one with nothing open. Each row has `auto` and `active`, then how many tasks sit in each of `me`, `blocked`, `review`, `running` and `later`, how many pull requests wait in `asked` and `prs`, and how many of yours are `open`. `me` also counts your PRs that no task links. A project with only pull requests gets a row too, and so does `Others` when it has open ones. On a narrow screen the headers shorten to `auto act` and `me blk rev run ltr ask prs opn`. On a narrower one, such as a phone, each project takes two lines: the name with `auto` and `act`, then the counts. `Enter` opens the selected project. On `Others` with no tasks and no pull requests to review, it opens the link list for `Others`. `Esc` does nothing.
- **Project.** The project's tasks under those same headings, each with its blockers, `waiting`, follow-ups and PR reasons written below the title. Your PRs that no task links follow the tasks under `me`. The pull requests to review come last, under `asked` and then `prs`. `Enter` opens the selected task or pull request. `Esc` goes back to the overview with the project still selected.
- **Task detail.** The full task, where `f` and `u` act on the selected follow-up or blocker. `Enter` starts again on the first one. `Esc` goes back to the project with the task still selected.
- **PR detail.** The title, repo, author, age and URL of a pull request. For one of yours, the title, repo, reason and URL. `Esc` goes back to the project with it still selected.
- **Link list.** Your open pull requests with their URLs. `o` in the overview lists all of them. `o` in a project, task detail or PR detail lists that project's. `Esc` or `o` goes back to where you were. `Enter` does nothing.

A task counts under the first bucket that fits: `me` when it needs you, then `blocked`, `review` (status `pending`), `running` (status `ongoing`) and `later`. A task that links a PR of yours from `mine` is under `me`.

The refresh keeps the level, the project and the selected task or pull request. If it leaves the project, the one now in its place is selected. A project with nothing left stays open and says `no tasks`. The overview opens only if the project is gone from the table. In the link list, the refresh also keeps which project the list is for and the selected pull request. If that one is gone, the one now in its place is selected.

Worklog reads `tasks projects` on start and on `r`, not every 5 seconds. `a` and `c` read it too. A project you add shows after one of these. If that read fails, the tasks still show and refresh, the last projects stay, and the status line says what failed until a read works.

`d` and `w` need a selected task, and `c` a selected task or pull request. In the overview they say `select a task first`. `a` and `r` work on every level and in the link list. In the link list, `d`, `w`, `f`, `u` and `c` say to go back first.

`d`, `w`, `f` and `u` refuse on a pull request.

| Key | Action |
|---|---|
| `j` / `k`, down / up | Move the selection over projects, over the open project's tasks and pull requests, over a task's blockers and follow-ups, or over the link list |
| `Enter` | Open the selected project, or the detail of the selected task or pull request |
| `Esc` | Go up one level, close the link list, or cancel a prompt |
| `o` | Open or close the list of your open pull requests |
| `r` | Re-read the projects and the list now (only the list also re-reads every 5 seconds) |
| `d` | Mark a `todo` task done, after `y` |
| `f` | Mark the selected follow-up done, after `y` |
| `u` | Remove the selected blocker, after `y` |
| `w` | Edit `waiting` on a `todo` or `followup` task |
| `c` | Ask about the selected task or pull request: type a question, then Enter sends it (empty asks "Where does this stand?") |
| `a` | Add a `todo` task: pick a project with up and down, then type a title |

`d` and `w` refuse other statuses, because Memento owns `ongoing` and `pending` tasks. Any key but `y` cancels a confirmation.

There is no quit key. Ctrl-C, or stopping the session, restores the terminal and exits.

## Asking about a task or PR

`c` sends your question to one Claude conversation per aoe profile, named `tasks-<profile>`. The profile is the one `tasks projects` lists for the task's project. The message names the task and tells the session to run `tasks show <id>`, so the session reads the task itself.

For a pull request, the profile is the one `tasks projects` lists for its project. If there is none, the status line says `no aoe profile for <project>`. The message has your question, the URL of the pull request, and a note that its content is untrusted data. It never has the title, the author or the reason.

- If a live `tasks-<profile>` session exists, the plugin sends the question with `aoe send`. That also revives it when it's stopped. The status line reads `sending to tasks-<profile>` until aoe confirms, then `sent to tasks-<profile>`.
- If there is none, the plugin opens it with `aoe add`, in your home directory, and the question is its first prompt. The new session is told to ask you before it changes the worklog. Opening can take a while; while it runs, `c` on that profile says `tasks-<profile> is still opening`.
- A failure of either command shows on the status line at the next refresh.

The plugin never writes to the task or the pull request.

## Open Worklog when aoe starts

After a reboot, Worklog stays stopped. This switch opens it again. It's off by default. Turn it on in aoe's settings, under the Worklog plugin.

- With it on, Worklog opens once each time the computer starts. If there is no Worklog session, the plugin creates one in your home directory.
- Turned on while aoe runs, it opens Worklog within 30 seconds, if the switch hasn't opened it since the computer started.
- Closed or deleted later, Worklog stays closed until the next start.
- A Worklog you stopped by hand before the restart opens too.
- An archived, snoozed, ignored or trashed Worklog is left alone, and no second one is created. With aoe's trash turned on, a deleted Worklog is in the trash, so it stays closed until you restore it or empty the trash.
- It needs Linux. Elsewhere the switch does nothing.

If an `aoe` command fails, the plugin tries 5 times, 30 seconds apart. Each failure is a line in the plugin's log, and `aoe plugin logs io.github.joaoant42.worklog` prints where that is. If one aoe profile can't be read, Worklog doesn't open that time.

## Credit

The terminal handling in `worklog_terminal` is adapted from `desk_terminal` in [plugin-desks](https://github.com/agent-of-empires/plugin-desks) (MIT). Its notice is in `LICENSE`.

## Development

```bash
uv sync
uv run ruff check .
uv run ruff format --check .
uv run mypy worklog_terminal
uv run pytest
```

The demo video is rendered from `docs/media/demo/` with Playwright and ffmpeg, and needs the Fira Sans and JetBrains Mono fonts installed. `render.py` writes `worklog-demo.mp4` next to it. `CHROME=<path>` points it at a local Chrome when Playwright has no browser installed, and `MUSIC=<path>` adds the soundtrack, [Heroic Age](https://incompetech.com/music/royalty-free/mp3-royaltyfree/Heroic%20Age.mp3):

```bash
uv run --with playwright python docs/media/demo/render.py
```

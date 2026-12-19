# aoe-plugin-worklog

An [Agent of Empires](https://github.com/agent-of-empires/agent-of-empires) plugin that shows the tasks worklog as an aoe session. It lists the tasks from the `tasks` CLI, grouped by project and then by status, and acts on them with keys. It's a terminal program, so it works in the aoe TUI, the web dashboard and on a phone.

## Requirements

- aoe 1.29.0 or newer (plugin API 43).
- Python 3.11 or newer as `python3` on PATH. There is no build step and nothing to install.
- The `tasks` CLI on PATH. The plugin reads and writes the worklog only through it.
- The `aoe` CLI on PATH, to send a question about a task to a session.

## Install

```bash
aoe plugin install gh:JoaoAnt42/aoe-plugin-worklog
aoe add --tool worklog ~
```

To try a local clone, run `aoe plugin install --dev <path to the clone>` instead of the first command.

## Needs you

The first line of the screen reads `N needs you`, or `nothing needs you`. The session row in aoe reads `waiting` while N is 1 or more, and `idle` otherwise.

A task counts once if any of these is true:

- a follow-up is due: its `when` says `now`, or is a date or a `YYYY-MM-DD HH:MM UTC` time that has passed
- its status is `todo`
- it has `waiting` set

Blockers don't count, because they wait on someone else.

## Keys

| Key | Action |
|---|---|
| `j` / `k`, down / up | Move the selection over tasks (in the detail view, over blockers and follow-ups) |
| `Enter` | Open the selected task's detail |
| `Esc` | Back to the list, or cancel a prompt |
| `n` | Show only the tasks that need you, or show all |
| `r` | Re-read the list now (it also re-reads every 5 seconds) |
| `d` | Mark a `todo` task done, after `y` |
| `f` | Mark the selected follow-up done, after `y` |
| `u` | Remove the selected blocker, after `y` |
| `w` | Edit `waiting` on a `todo` or `followup` task |
| `c` | Ask about the selected task: type a question, then Enter sends it (empty asks "Where does this stand?") |
| `a` | Add a `todo` task: pick a project with up and down, then type a title |

`d` and `w` refuse other statuses, because Memento owns `ongoing` and `pending` tasks. Any key but `y` cancels a confirmation.

There is no quit key. Ctrl-C, or stopping the session, restores the terminal and exits.

## Asking about a task

`c` sends your question to one Claude conversation per aoe profile, named `tasks-<profile>`. The profile is the one `tasks projects` lists for the task's project. The message names the task and tells the session to run `tasks show <id>`, so the session reads the task itself.

- If a live `tasks-<profile>` session exists, the plugin sends the question with `aoe send`. That also revives it when it's stopped. The status line reads `sending to tasks-<profile>` until aoe confirms, then `sent to tasks-<profile>`.
- If there is none, the plugin opens it with `aoe add`, in your home directory, and the question is its first prompt. The new session is told to ask you before it changes the worklog. Opening can take a while; while it runs, `c` on that profile says `tasks-<profile> is still opening`.
- A failure of either command shows on the status line at the next refresh.

The plugin never writes to the task.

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

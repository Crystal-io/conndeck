# ConnDeck

**A captain's deck for your AI agents: see every Claude Code session across all your machines.**

[Русская версия](README.ru.md)

ConnDeck is a local dashboard for people who run many Claude Code sessions, scheduled agents and background scripts. One page shows who is waiting for you, what broke, what is running and what it costs.

- **Deck**: sessions waiting for an answer, failures, running subagents, upcoming runs, spend and plan limits
- **Tasks**: progress read from ticket files, checklists and roadmaps in your projects
- **Processes**: Claude sessions, Windows scheduled tasks, project programs, action log
- **Models, skills, stack**: what is installed and where it is really used
- **Other machines**: sessions, spend and tasks reported by your other computers over Tailscale
- **Start and stop agents**: here or on another computer that has allowed it; view only by default
- **Read and answer agents**: conversation, questions and permission requests in one window; a separate opt-in on each computer
- **Alerts**: Windows notifications when an agent waits, fails or spends too fast

You can start, stop and pause your scheduled tasks, and stop Claude sessions and project programs, on the main computer.

## Requirements

Windows 10 or later, Python 3.12 or later (tested on 3.14), Claude Code. No Python packages. The interface is in Russian for now.

## Quick start

```powershell
git clone https://github.com/Crystal-io/conndeck.git
cd conndeck
Copy-Item examples my -Recurse
.\start.cmd
```

Edit `my/agents.json` and set `project_roots` to the folder with your projects. The page opens at http://127.0.0.1:8790.

## Privacy

- The page listens on `127.0.0.1` only and never calls a model.
- Your settings live in `my/`, collected data in `data/`. Git ignores both.
- Conversation text is not stored, except the first 90 characters of headless runs, used to recognise the agent.
- Other machines send times, tokens, names and statuses, not conversations. See [docs/MACHINES.ru.md](docs/MACHINES.ru.md) (Russian).

## Limits

- Costs are estimates at API prices, not charges.
- ConnDeck reads Claude's local files, whose format may change between versions.

ConnDeck is an independent project, not affiliated with Anthropic. [MIT license](LICENSE).

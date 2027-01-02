---
description: "Use to give an AI assistant the right context of your service: `CLAUDE.md` and `AGENTS.md`, `tempest bundle`, `tempest pr-prompt` and the docs as Markdown."
---

# Work with AI

Use so an AI assistant answers about **your** code and the **current** SDK, not about what it
remembers from training.

| You want | Use |
| --- | --- |
| The agent to know the project's rules | [`CLAUDE.md` and `AGENTS.md`](#the-agent-reads-the-project) |
| To paste the code of a route, a service or a task in a chat | [`tempest bundle`](#paste-code-in-a-chat) |
| To paste a page of these docs | [Copy as Markdown](#give-the-docs-to-the-ai) |
| The pull request description written | [`tempest pr-prompt`](#describe-the-pull-request) |
| To know whether the AI's change made something worse | [`tempest check` and `tempest bench`](#check-what-the-ai-wrote) |

## The agent reads the project

`tempest new` writes two files the agent reads on its own: Claude Code reads `CLAUDE.md`;
Codex and Cursor, `AGENTS.md`.

- **`CLAUDE.md`**: the layers, the order of the steps of a feature, what not to reimplement
  and what "done" means.
- **`AGENTS.md`**: points at `CLAUDE.md`. There is no second copy to go stale.

Did a project rule change? Change `CLAUDE.md`, and every agent reads the new one.

## Paste code in a chat

When the assistant has no access to the repository, send only what matters:

```bash
tempest bundle-route "GET /api/orders" --copy          # from a route
tempest bundle src.services:OrderService --copy        # from a class
tempest bundle src.tasks.orders:close_orders --copy    # from a task or a consumer
tempest bundle src.services.order -o order.md          # from a whole module, to a file
```

Both commands follow what the starting point uses, inside your project, and gather the files
in Markdown, by layer. `bundle` reads the code without importing or running it.

`--copy` puts the result in the clipboard with `pbcopy` (macOS), `clip.exe` (Windows and
WSL), `wl-copy` or `xclip` (Linux), and says how many tokens it takes. It is an estimate:
four characters per token. Too big? `--max-depth 1` follows a single hop.

!!! warning "It is your source code"
    No `.env` goes in, but a password written in a `.py` does. Read it before pasting it in
    a third-party service.

## Give the docs to the AI

- **One page:** the **Copy as Markdown** button at the top of every page of these docs.
  Without JavaScript, it opens the file.
- **All the docs:** give the assistant the address of
  [`llms.txt`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/llms.txt), the index
  with one line per page.
  [`llms-core.txt`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/llms-core.txt)
  has installation, architecture and tutorial in a single file.

## Describe the pull request

```bash
tempest pr-prompt | claude -p
```

`pr-prompt` gathers the repository's pull request template, the commits, the list of changed
files and an excerpt of up to ten of them (`--full` takes them all, whole). The output is text: any assistant takes it. See
[Integrations, agents and the OpenAPI contract](cli/integrations.md).

## Check what the AI wrote

```bash
tempest check                                          # lint, types, layers and tests
tempest bench "GET /api/orders" --compare base.json    # fails if it runs more queries
```

The generated `CLAUDE.md` tells the agent to run `tempest check` before finishing. To keep
the AI from bringing an N+1, use
[`assert_no_repeated_queries`](testing/database.md#n1-in-a-test-assert_no_repeated_queries)
in the route's test.

## Memory and rules across projects

`tempest new` leaves the project ready for two third-party tools. Neither is a dependency of
the SDK: without them, the files do nothing.

- **[ai-memory](https://github.com/akitaonrails/ai-memory)** keeps decisions and findings
  across sessions and agents. The generated `.ai-memory.toml` says whose memory it is, turns on
  the summary when a session opens and keeps `.env` out of the capture.
- **[playbook](https://github.com/Hermeson69/playbook)** takes your rules and skills to every
  Claude Code project. Its `lembrar`, `handoff` and `aprender` skills use ai-memory when it is
  connected. What the project already defines beats the playbook, so the generated `CLAUDE.md`
  still rules. It is written in Portuguese.

`CLAUDE.md` has three sections for this: **Business rules** and **Known pitfalls**, which you
fill in as the project grows, and **Project memory**, which tells the agent how to use it.

!!! note "ai-memory captures what you do in the session"
    If you installed it in `allowlist` mode, `.ai-memory.toml` is what allows the capture in
    this project. Don't want it? Create with `tempest new orders --no-agent-memory`, or delete
    the file.

An existing project: run `ai-memory project init` at its root.

## Recap

- `CLAUDE.md` is the source of the rules; `AGENTS.md` takes the other agents to it.
- `tempest bundle` and `bundle-route`, with `--copy`, take the right code to a chat.
- The page's button and `llms.txt` take the docs.
- `tempest check` and `tempest bench` check the answer.

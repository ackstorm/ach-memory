# Installing ach-memory on a host

Five supported hosts. Each installs with its own native plugin command; there is
nothing of ours to run first. The plugin *is* this repository: one tree, one
skill, one set of hook scripts, and a manifest per host at the root
(`.claude-plugin/`, `.codex-plugin/`, `.antigravity-plugin/`, `package.json`).

```bash
claude   plugin marketplace add ackstorm/ach-memory
claude   plugin install ach-memory@ach-memory

codex    plugin marketplace add ackstorm/ach-memory
codex    plugin add ach-memory@ach-memory

opencode plugin add ach-memory@git+https://github.com/ackstorm/ach-memory.git        # OpenCode 2
opencode plugin ach-memory@git+https://github.com/ackstorm/ach-memory.git --global   # OpenCode 1
pi       install git:github.com/ackstorm/ach-memory
agy      plugin install https://github.com/ackstorm/ach-memory                        # Antigravity
```

OpenCode 2's `plugin add` always installs globally and records the spec under
`plugins` in `~/.config/opencode/opencode.json`. A plugin it cannot load is
skipped without a word in the UI: `opencode run --standalone --print-logs "hi"`
prints `loading plugin` for each one, or `failed to load plugin`.

Re-running the install command does not update Claude Code or Codex: both keep
their marketplace snapshot. Refresh it first:

```bash
claude plugin marketplace update ach-memory && claude plugin update ach-memory@ach-memory
codex  plugin marketplace upgrade ach-memory && codex  plugin add ach-memory@ach-memory
```

Re-running the install command is the update path for pi. OpenCode 1 caches the git spec as an npm dependency and never re-resolves it, so
its update is:

```bash
rm -rf ~/.cache/opencode/packages/ach-memory@git+https:
opencode plugin ach-memory@git+https://github.com/ackstorm/ach-memory.git --global
```

To pin a version, append `#v0.5.0` to the opencode git spec; the other three
follow their marketplace or package source.

## Installing opencode from the service

OpenCode 2's `plugin add` refuses a URL (`Plugin target must be an npm registry
package or Git package specifier`), so this path is OpenCode 1 only.

OpenCode 1 accepts a URL as a plugin entry and hands it to bun, which expects an
`npm pack` tarball — the same mechanism as a git spec, over plain HTTPS. The
service serves its own bundle at `/plugin`:

```bash
opencode plugin https://api.<domain>/ach-memory/plugin --global
```

No git, no registry, and no way for the bundle to disagree with the service it
talks to: the tarball is packed from the tree the running image was built from.
Caching works exactly as it does for the git spec, so the update path is the
same shape:

```bash
rm -rf "$HOME/.cache/opencode/packages/https:/api.<domain>/ach-memory/plugin"
opencode plugin https://api.<domain>/ach-memory/plugin --global
```

There is no version in the URL: the endpoint always serves whatever release is
deployed. Pin by installing the git spec with a tag instead.

## No version pin, anywhere

Every host hands its plugin an absolute path to the checkout it installed: the
plugin root. The stdio proxy is built from that same checkout —

```
uvx --from "${CLAUDE_PLUGIN_ROOT}" python -m memory.cli mcp
```

— so the proxy always matches the plugin, and updating the plugin updates the
proxy. Earlier releases pinned a git tag into the MCP config instead, which the
host then froze at install time; that is how installs ended up stranded on
0.3.1, and one on a tag that no longer existed.

## Connection

The stdio proxy and `ach-memory context load` look for the service in this order:
`ACH_MEMORY_URL`; else, with `ach-cli` installed and signed in, the Hub of its default
profile (`<hub>/mcp/ach-memory`) with `ach-cli token` as the credential; else
`http://localhost:8000/mcp/`. No host config names an endpoint.

To set it yourself, put these in your shell profile so every agent process inherits them:

```bash
export ACH_MEMORY_URL=https://api.<domain>/ach-memory/mcp/
export ACH_MEMORY_API_KEY=<token from your identity provider>
# export ACH_MEMORY_HEADER=Authorization   # only if a proxy blocks the default header
```

`ACH_MEMORY_URL` is the MCP endpoint, used verbatim. `ACH_MEMORY_API_KEY` is whatever credential your
identity provider issues; the service mints none.

A short-lived token cannot sit in a variable. Name the command that prints it
instead; the proxy runs it before every request and it wins over
`ACH_MEMORY_API_KEY`. Through the ACKstorm LiteLLM gateway, with your `ach`
login:

```bash
export ACH_MEMORY_URL=https://api.ackstorm.ai/mcp/ach-memory
export ACH_MEMORY_TOKEN_COMMAND="ach-cli token"   # sh runs it: name the binary, not an alias
```

Optional: `ACH_MEMORY_IDLE_INTERVAL` is how long, in seconds, a checkout may go without
a retain before the next prompt carries a reminder, and how long that reminder
then stays quiet. Unset means `1800` (30 minutes).

## What each host gets

| | Claude Code | Codex | opencode | pi | Antigravity |
|---|---|---|---|---|---|
| MCP tools | `mcp.json` | `codex-mcp.json` | plugin `config` hook | extension calls `pi.registerMcpServer` | `mcp_config.json` |
| Skill | `skills/` | `skills/` | plugin `config` hook | `package.json` `pi.skills` | `.antigravity-plugin/plugin.json` `skills` |
| Standing context at start | `SessionStart` | `SessionStart` | `chat.system.transform` | `before_agent_start` | `SessionStart` (`hooks.json`) |
| Standing context after compaction | `SessionStart` runs again (source `compact`) | `SessionStart` runs again (source `compact`, root sessions) | stays in the system prompt | stays in the system prompt | ❌ no compaction event |
| Subagent activation | `SubagentStart` | `SubagentStart` | ❌ no subagent event | ❌ no subagent event | ❌ no subagent event |
| Retain nudge before compaction | `PreCompact` | `PreCompact` | `session.compacting` | ❌ not wired | ❌ no compaction event |
| Idle retain nudge | `UserPromptSubmit` | `UserPromptSubmit` | `chat.message` | `before_agent_start` → `message` | ❌ not wired |

The opencode column names the OpenCode 1 hooks. On OpenCode 2 the same rows
come from `mcp.transform`, `skill.transform` and the session hooks `context`,
`compaction` and `prompt`.

opencode and pi compute the standing context once, when the plugin loads, and
add it to every system prompt; a compaction summarizes the messages, not the
system prompt, so it survives. A pin made during the session shows from the
next session on.

opencode has no subagent lifecycle event; pi has none either. pi's
`session_before_compact` can only cancel or replace the whole compaction (its
result is `{cancel?, compaction?}`; `customInstructions` is read-only input),
so there is no way to add the retain nudge to its summarizer.

Codex expands nothing in a plugin's MCP config (`${PLUGIN_ROOT}`, `${HOME}` and
`${VAR:-default}` all reach the process verbatim) and hands the server only the
variables `env_vars` names. So `codex-mcp.json` runs `sh`, which finds the
installed copy of this release under `${CODEX_HOME:-~/.codex}/plugins/cache/*/ach-memory/<version>`
(`make release-bump` writes the version) and starts the proxy from it; the
server keeps the session folder as its cwd, which is how it names the project.
Codex runs a plugin's hooks only once you trust them (`/hooks`).

pi loads every install it is given in one process, a project's before the
user's. The first copy of the extension to load runs and the others stay idle,
so a project install wins over a global one and the context loads once. It
registers the server for the session with `pi.registerMcpServer` and removes the
`ach-memory` entry older releases wrote to `~/.pi/agent/mcp.json`, because an
entry there wins over a registration; an entry of another shape is left alone.
A pi without `registerMcpServer` still gets that entry written.

Antigravity reads its own files at the plugin root: `hooks.json` (one named hook
per entry) and `mcp_config.json`, where it expands `${PLUGIN_ROOT}` and nothing
else. It runs both in the plugin folder and names the session folder only in the
hook's stdin, so `antigravity-session-start.sh` moves there before loading the
context, and prints it as protojson (`{"injectSteps":[{"systemMessage":...}]}`):
Antigravity ignores plain stdout. Antigravity starts the MCP server in the plugin
folder and advertises MCP roots but never answers `roots/list`; it does pass down
`PWD`, the folder agy was started in, so `mcp_config.json` runs `python -m
memory.cli mcp --in-pwd`, which moves there before naming the project. A copy
installed for the user (`~/.gemini/config/plugins/`) then names the session's
project like one inside the workspace (`.agents/plugins/`). Neither a shell
wrapper nor uv's `ach-memory` launcher can carry `PWD`: both run `sh`, which
resets it to its own folder. `PWD` belongs to the agy process, so one process
serving several workspaces would name the first for all of them.

Claude Code and Codex share the three hook scripts under `hooks/scripts/` but
need separate hook files, because each expands only its own plugin-root
variable: `${CLAUDE_PLUGIN_ROOT}` in `hooks/hooks.json`, `${PLUGIN_ROOT}` in
`hooks/codex-hooks.json`. `tests/test_plugins.py` asserts this, along with every
declared manifest path.

## What the hooks do

- `session-start.sh` — prints the activation policy, then loads bounded standing
  context for the resolved project/user scope. When the load fails it says so once
  and silences `idle-nudge.sh` in that folder until a later session start loads.
- `subagent-start.sh` — announces the ach-memory skill to a spawned subagent;
  makes no network call.
- `pre-compact.sh` — nudges the agent to retain durable claims before context is
  compacted.
- `idle-nudge.sh <session-id>` — the retain nudge, for the host's "user submitted
  a prompt" event: prints its text only when the session is older than
  `ACH_MEMORY_IDLE_INTERVAL` and nothing has been retained for this checkout in
  that long, then not again for that long in the
  same session. The stdio proxy stamps every successful `retain` under the same
  key, so an agent that saves on its own never sees it. Free: it rides into the
  turn the user just started.

Nothing hooks the host's "turn finished" event. Until 0.7.1 a `Stop` hook
nudged there, but `Stop` has no way to reach the model except a blocking
decision, which the host then reports as a hook error — and the three
emulations for hosts without `Stop` each cost a whole extra turn. The idle
nudge covers the same ground on a supported path and costs nothing, so the
turn-finished nudge is gone rather than reworked.

## Verify

```bash
claude mcp list          # ach-memory should show as connected
codex mcp list           # same, with the plugin's own entry and no stale one
agy plugin list          # ach-memory (enabled): 1 skill, 1 MCP server, 1 hook
```

Then ask the agent to recall something, or run the proxy's own loader directly:

```bash
uvx --from <plugin root> ach-memory context load
```

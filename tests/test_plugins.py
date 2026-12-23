"""Every host this repo claims to support must actually be installable.

The plugin bundle is the repository root: `claude plugin install`,
`codex plugin add`, `opencode plugin` and `pi install` all take this tree as-is,
so a broken manifest is a host that silently gets no memory. Before 0.5.0 the
marketplace pointed at one host's subdirectory and the others shipped copies
nobody installed; nothing failed, because nothing asserted the wiring.
"""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
VERSION = (ROOT / "src" / "memory" / "__init__.py").read_text().split('"')[1]

MANIFESTS = (
    ".claude-plugin/marketplace.json",
    ".claude-plugin/plugin.json",
    ".codex-plugin/plugin.json",
    ".antigravity-plugin/plugin.json",
    "mcp.json",
    "codex-mcp.json",
    "hooks/hooks.json",
    "hooks/codex-hooks.json",
    "hooks.json",
    "mcp_config.json",
    "hooks/activation.subagent.json",
    "package.json",
)

HOOK_SCRIPTS = (
    "session-start.sh", "subagent-start.sh", "pre-compact.sh", "idle-nudge.sh", "antigravity-session-start.sh",
)

# Claude Code and Codex both expand their own plugin-root variable and nothing
# else. A hook that names the wrong one resolves to an empty path and dies.
HOOK_FILES = {"hooks/hooks.json": "CLAUDE_PLUGIN_ROOT", "hooks/codex-hooks.json": "PLUGIN_ROOT"}


def load(relative: str) -> dict:
    return json.loads((ROOT / relative).read_text())


@pytest.mark.parametrize("relative", MANIFESTS)
def test_manifest_is_valid_json(relative):
    assert isinstance(load(relative), dict)


def test_marketplace_source_is_the_repository_root():
    """`source: "./"` is what lets one tree serve every host."""
    (entry,) = load(".claude-plugin/marketplace.json")["plugins"]
    assert entry["source"] == "./"


@pytest.mark.parametrize("relative", (".claude-plugin/plugin.json", ".codex-plugin/plugin.json"))
def test_plugin_manifest_declares_paths_that_exist(relative):
    manifest = load(relative)
    for key in ("skills", "mcpServers", "hooks"):
        declared = manifest.get(key)
        if declared:
            assert (ROOT / declared.lstrip("./")).exists(), f"{relative}: {key} -> {declared}"


def test_codex_manifest_declares_what_codex_cannot_discover():
    """Claude Code finds `hooks/`, `skills/` and the MCP file by convention; Codex does not."""
    manifest = load(".codex-plugin/plugin.json")
    assert manifest["hooks"] == "./hooks/codex-hooks.json"
    assert manifest["mcpServers"] == "./codex-mcp.json"
    assert manifest["skills"] == "./skills/"


@pytest.mark.parametrize("relative,variable", HOOK_FILES.items())
def test_hooks_name_their_own_plugin_root_and_point_at_real_scripts(relative, variable):
    other = "PLUGIN_ROOT" if variable == "CLAUDE_PLUGIN_ROOT" else "CLAUDE_PLUGIN_ROOT"
    for event, groups in load(relative)["hooks"].items():
        for entry in (hook for group in groups for hook in group["hooks"]):
            command = entry["command"]
            assert f"${{{variable}}}" in command, f"{relative}: {event} does not use {variable}"
            if variable == "PLUGIN_ROOT":  # substring of the Claude name, so check explicitly
                assert f"${{{other}}}" not in command, f"{relative}: {event} uses {other}"
            script = command.split("/hooks/scripts/")[1].strip('"')
            assert (ROOT / "hooks" / "scripts" / script).exists()


def test_both_hosts_get_the_same_events():
    assert load("hooks/hooks.json")["hooks"].keys() == load("hooks/codex-hooks.json")["hooks"].keys()


def run_hook(script: str, payload: str, tmp_path: Path, uvx: str = "exit 1", **env: str) -> str:
    # A failing `uvx` shadow makes the script print its own fallback text, deterministically.
    (tmp_path / "uvx").write_text(f"#!/bin/sh\n{uvx}\n")
    (tmp_path / "uvx").chmod(0o755)
    full_env = {**os.environ, "XDG_CACHE_HOME": str(tmp_path), "PATH": f"{tmp_path}:{os.environ['PATH']}", **env}
    return subprocess.run(
        [str(ROOT / "hooks" / "scripts" / script)],
        input=payload,
        capture_output=True,
        text=True,
        env=full_env,
        cwd=tmp_path,
        check=True,
    ).stdout


def test_session_start_says_when_no_context_was_loaded(tmp_path):
    """The activation text announces the purpose, pins and index; without them the agent must hear why."""
    unreachable = "ach-memory is not reachable in this session"
    assert unreachable in run_hook("session-start.sh", "", tmp_path)  # uvx fails
    (tmp_path / "uvx").write_text("#!/bin/sh\necho '### Project purpose'\n")
    loaded = subprocess.run([str(ROOT / "hooks" / "scripts" / "session-start.sh")], capture_output=True, text=True,
                            env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "ACH_MEMORY_API_KEY": "",
                                 "ACH_MEMORY_TOKEN_COMMAND": ""},
                            check=True).stdout
    assert "### Project purpose" in loaded and unreachable not in loaded


def test_a_session_first_prompt_gets_one_recall_instruction(tmp_path):
    """No network call: the hook prints the instruction itself, once per session."""
    def prompt(payload: str) -> str:
        return run_hook("idle-nudge.sh", payload, tmp_path, ACH_MEMORY_IDLE_INTERVAL="600")

    first = prompt('{"session_id": "s1"}')
    assert first.startswith("Before starting, run one ach-memory recall")
    assert prompt('{"session_id": "s1"}') == ""
    assert prompt('{"session_id": "s2"}') == first
    assert prompt("{}") == ""  # no session id: no way to tell the first prompt


def test_the_idle_clock_counts_from_the_start_of_the_session(tmp_path):
    def prompt(payload: str) -> str:
        return run_hook("idle-nudge.sh", payload, tmp_path, ACH_MEMORY_IDLE_INTERVAL="600")

    cache = tmp_path / "ach-memory"
    cache.mkdir()
    (cache / ("retain-" + str(tmp_path).replace("/", "_"))).write_text("0")  # nothing retained for ages
    assert "recall" in prompt('{"session_id": "s1"}')
    assert prompt('{"session_id": "s1"}') == ""
    (cache / "idle-s1").write_text("0")  # the session started ages ago
    assert "for over 30 minutes" in prompt('{"session_id": "s1"}')


def test_no_nudge_in_a_folder_whose_session_start_did_not_load(tmp_path):
    def prompt(session: str) -> str:
        return run_hook("idle-nudge.sh", json.dumps({"session_id": session}), tmp_path)

    run_hook("session-start.sh", "", tmp_path)  # uvx fails
    assert prompt("s1") == prompt("s1") == ""
    run_hook("session-start.sh", "", tmp_path, uvx="echo '### Project purpose'")
    assert "recall" in prompt("s2")


def test_idle_nudge_fires_only_when_nothing_was_retained_and_once_per_window(tmp_path):
    """The proxy stamps retains under the same key; a fresh checkout starts the clock instead of nagging."""
    def idle(payload: str) -> str:
        return run_hook("idle-nudge.sh", payload, tmp_path, ACH_MEMORY_IDLE_INTERVAL="600")

    cache = tmp_path / "ach-memory"
    stamp = cache / ("retain-" + str(tmp_path).replace("/", "_"))

    assert "recall" in idle('{"session_id": "s1"}')  # first prompt: the recall instruction, clock starts
    assert stamp.exists()
    assert idle('{"session_id": "s1"}') == ""  # just retained, as far as the clock knows
    stamp.write_text("0")  # nothing retained for ages
    (cache / "idle-s1").write_text("0")  # in a session that started ages ago
    assert "for over 30 minutes" in idle('{"session_id": "s1"}')
    assert idle('{"session_id": "s1"}') == ""  # marked as sent for this session
    stamp.write_text(str(10**10))  # a retain just happened
    (cache / "idle-s1").write_text("0")
    assert idle('{"session_id": "s1"}') == ""


def test_opencode_nudge_part_carries_the_ids_opencode_validates(tmp_path):
    """A part without `id`/`sessionID`/`messageID` throws in `createUserMessage`.

    opencode validates every part of the user message before it sends anything,
    so a malformed synthetic part kills the turn client-side: the user sees
    "unexpected server error", the gateway logs no request at all, and only the
    first prompt of a session is hit -- the one the idle clock lets through.
    """
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")

    (tmp_path / "uvx").write_text("#!/bin/sh\nexit 0\n")
    (tmp_path / "uvx").chmod(0o755)
    stamp = tmp_path / "ach-memory" / ("retain-" + str(tmp_path).replace("/", "_"))
    stamp.parent.mkdir(parents=True, exist_ok=True)
    stamp.write_text("0")  # nothing retained for ages: the nudge fires

    script = tmp_path / "run.mjs"
    script.write_text(
        f'import {{ AchMemoryPlugin }} from "{ROOT / "opencode.js"}";\n'
        "const plugin = await AchMemoryPlugin({ directory: process.cwd() });\n"
        'const output = { message: { id: "msg_1", sessionID: "ses_1" }, parts: [] };\n'
        'await plugin["chat.message"]({ sessionID: "ses_1" }, output);\n'
        "console.log(JSON.stringify(output.parts));\n"
    )
    result = subprocess.run(
        [node, str(script)],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env={**os.environ, "XDG_CACHE_HOME": str(tmp_path), "PATH": f"{tmp_path}:{os.environ['PATH']}",
             "ACH_MEMORY_IDLE_INTERVAL": "600"},
        check=True,
    )

    (part,) = json.loads(result.stdout)
    assert part["text"].startswith("\n\n<system-reminder>\nBefore starting, run one ach-memory recall")
    assert part["text"].endswith("\n</system-reminder>")
    assert part["sessionID"] == "ses_1"
    assert part["messageID"] == "msg_1"
    assert part["id"]


def run_opencode_plugin(tmp_path, body: str) -> dict:
    """Run `body` in node against the plugin's default export, bound as `plugin`."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")

    (tmp_path / "uvx").write_text('#!/bin/sh\necho "context of $PWD"\n')
    (tmp_path / "uvx").chmod(0o755)
    stamp = tmp_path / "ach-memory" / ("retain-" + str(tmp_path).replace("/", "_"))
    stamp.parent.mkdir(parents=True, exist_ok=True)
    stamp.write_text("0")  # nothing retained for ages: the nudge fires

    script = tmp_path / "run.mjs"
    script.write_text(f'import plugin from "{ROOT / "opencode.js"}";\n{body}')
    result = subprocess.run(
        [node, str(script)],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env={**os.environ, "XDG_CACHE_HOME": str(tmp_path), "PATH": f"{tmp_path}:{os.environ['PATH']}",
             "ACH_MEMORY_IDLE_INTERVAL": "600"},
        check=True,
    )
    return json.loads(result.stdout)


def test_pi_runs_one_copy_and_registers_its_server_for_the_session(tmp_path):
    """pi loads a project and a global install side by side, project first. The first copy owns the
    session; the server is registered, not written to the user-wide mcp.json, where an entry of the
    same name would win over the registration."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    copies = []
    for name in ("project", "global"):
        extension = tmp_path / name / ".pi" / "extensions" / "ach-memory.js"
        extension.parent.mkdir(parents=True)
        shutil.copy(ROOT / ".pi" / "extensions" / "ach-memory.js", extension)
        copies.append(extension)
    agent = tmp_path / "agent"
    agent.mkdir()
    legacy = {"command": "uvx", "args": ["--from", "/old/copy", "ach-memory", "mcp", "--url", "http://x/mcp/"]}
    (agent / "mcp.json").write_text(json.dumps({"mcpServers": {"ach-memory": legacy, "other": {"url": "https://o"}}}))
    script = tmp_path / "run.mjs"
    script.write_text(
        f'import first from "{copies[0]}";\nimport second from "{copies[1]}";\n'
        """
const fake = () => { const p = { servers: {}, events: [] };
  p.registerMcpServer = (name, config) => { p.servers[name] = config; };
  p.on = (event) => { p.events.push(event); }; return p; };
const a = fake(), b = fake();
first(a); second(b);
console.log(JSON.stringify({ a, b }));
"""
    )
    out = json.loads(subprocess.run(
        [node, str(script)], capture_output=True, text=True, cwd=tmp_path, check=True,
        env={**os.environ, "PI_CODING_AGENT_DIR": str(agent), "PATH": f"{tmp_path}:{os.environ['PATH']}"},
    ).stdout)
    assert out["a"]["servers"] == {
        "ach-memory": {"command": "uvx", "args": ["--from", str(tmp_path / "project"), "python", "-m", "memory.cli", "mcp"]}
    }
    assert out["a"]["events"] == ["before_agent_start"]
    assert out["b"] == {"servers": {}, "events": []}
    assert json.loads((agent / "mcp.json").read_text())["mcpServers"] == {"other": {"url": "https://o"}}


def test_opencode_2_setup_wires_skill_proxy_context_and_nudges(tmp_path):
    """OpenCode 2 loads only a default export with an `id` and a `setup`.

    A module without one is skipped with a warning in the server log and the
    host silently gets no memory. `setup` registers everything through the
    context: the skill and the proxy as transforms, the texts as session hooks.
    """
    out = run_opencode_plugin(
        tmp_path,
        """
const skills = [], servers = {}, hooks = {};
await plugin.setup({
  location: { directory: process.cwd() },
  skill: { transform: async (edit) => edit({ get: (id) => skills.find((s) => s.id === id), add: (s) => skills.push(s) }) },
  mcp: { transform: async (edit) => edit({ set: (name, config) => { servers[name] = config; } }) },
  session: { hook: async (name, callback) => { hooks[name] = callback; } },
});
const prompt = { sessionID: "ses_1", prompt: { text: "hi" } };
await hooks.prompt(prompt);
const request = { sessionID: "ses_1", system: [], messages: [
  { role: "user", content: [{ type: "text", text: "hi" }], metadata: prompt.metadata },
  { role: "user", content: [{ type: "text", text: "again" }] },
] };
await hooks.context(request);
const compaction = { system: [] };
await hooks.compaction(compaction);
console.log(JSON.stringify({ id: plugin.id, skills, servers, request, compaction }));
""",
    )

    assert out["id"] == "ach-memory"
    (skill,) = out["skills"]
    assert skill["id"] == skill["name"] == "ach-memory"
    assert skill["description"].startswith("Read this before the first")
    assert skill["path"] == str(ROOT / "skills" / "ach-memory" / "SKILL.md")
    assert skill["content"].lstrip().startswith("# ach-memory")
    assert f"`{ROOT / 'skills' / 'ach-memory' / 'references' / 'setup.md'}`" in skill["content"]
    proxy = out["servers"]["ach-memory"]
    assert proxy["type"] == "local"
    assert proxy["command"][:7] == ["uvx", "--from", str(ROOT), "python", "-m", "memory.cli", "mcp"]
    assert "environment" not in proxy
    (system,) = out["request"]["system"]
    assert system["type"] == "text"
    assert system["text"].startswith((ROOT / "hooks" / "activation.txt").read_text()[:40])
    first, second = out["request"]["messages"]
    assert first["content"][0]["text"] == "hi"
    assert first["content"][1]["text"].startswith("\n\n<system-reminder>\nBefore starting, run one ach-memory recall")
    assert first["content"][1]["text"].endswith("\n</system-reminder>")
    assert second["content"] == [{"type": "text", "text": "again"}]
    (nudge,) = out["compaction"]["system"]
    assert nudge["text"].startswith("Before context is compacted")


def test_opencode_1_gets_the_v1_plugin_and_no_setup(tmp_path):
    """OpenCode 1.19 calls `server` and also `setup`, with no `mcp` or `session` domain."""
    out = run_opencode_plugin(
        tmp_path,
        """
let touched = false;
await plugin.setup({ skill: { transform: async () => { touched = true; } } });
const v1 = await plugin.server({ directory: process.cwd() });
console.log(JSON.stringify({ touched, hooks: Object.keys(v1).sort() }));
""",
    )

    assert out["touched"] is False
    assert out["hooks"] == [
        "chat.message", "config", "experimental.chat.system.transform", "experimental.session.compacting",
    ]


def test_opencode_runs_the_hooks_in_the_session_folder(tmp_path):
    """One OpenCode server holds sessions of many folders; its own is where it was started."""
    session = tmp_path / "session"
    session.mkdir()
    out = run_opencode_plugin(
        tmp_path,
        """
const directory = `${process.cwd()}/session`, hooks = {}, transform = async () => {};
await plugin.setup({ location: { directory }, skill: { transform }, mcp: { transform },
  session: { hook: async (name, callback) => { hooks[name] = callback; } } });
await hooks.prompt({ sessionID: "ses_2" });
const v2 = { system: [], messages: [] }, v1 = { system: [] };
await hooks.context(v2);
await (await plugin.server({ directory }))["experimental.chat.system.transform"]({}, v1);
console.log(JSON.stringify([v2.system[0].text, v1.system[0]]));
""",
    )
    assert all(text.endswith(f"context of {session}") for text in out)
    assert (tmp_path / "ach-memory" / ("retain-" + str(session).replace("/", "_"))).exists()


def test_subagent_activation_is_the_session_activation():
    """One text, two carriers: the JSON is generated from the txt and must not drift."""
    text = (ROOT / "hooks" / "activation.txt").read_text().rstrip("\n")
    assert load("hooks/activation.subagent.json")["hookSpecificOutput"]["additionalContext"] == text


@pytest.mark.parametrize("script", HOOK_SCRIPTS)
def test_hook_scripts_are_executable(script):
    assert os.access(ROOT / "hooks" / "scripts" / script, os.X_OK)


@pytest.mark.parametrize("relative,variable", (("mcp.json", "CLAUDE_PLUGIN_ROOT"), ("mcp_config.json", "PLUGIN_ROOT")))
def test_mcp_runs_the_proxy_from_the_plugin_root(relative, variable):
    """No version pin: the host config freezes whatever it is given at install time."""
    args = load(relative)["mcpServers"]["ach-memory"]["args"]
    assert args[:2] == ["--from", f"${{{variable}}}"]
    assert not any("@v" in arg for arg in args)


LAUNCHERS = (
    "mcp.json", "mcp_config.json", "codex-mcp.json", "opencode.js",
    ".pi/extensions/ach-memory.js", "hooks/scripts/session-start.sh",
)


@pytest.mark.parametrize("relative", LAUNCHERS)
def test_plugin_runs_the_module_not_the_launcher_script(relative):
    """uv's `ach-memory` launcher is a sh trampoline, and sh resets PWD to its own folder:
    every host starts `python -m memory.cli` the same way."""
    text = (ROOT / relative).read_text()
    assert "memory.cli" in text
    assert not re.search(r'uvx[^\n]*\bach-memory\s+(mcp|context|hook)\b', text)
    assert not re.search(r'"ach-memory",\s*"(mcp|context|hook)"', text)


@pytest.mark.parametrize("relative", LAUNCHERS)
def test_no_launcher_picks_the_endpoint(relative):
    """`memory.mcp.proxy.endpoint` decides where the service is, the same for every host."""
    text = (ROOT / relative).read_text()
    assert "--url" not in text and "localhost" not in text


def test_antigravity_mcp_starts_in_the_session_folder(tmp_path):
    """Antigravity starts the server in the plugin folder, which names no project for a copy
    installed for the user; `--in-pwd` moves it to the session folder Antigravity passes down
    in PWD. uv's `ach-memory` launcher is a sh trampoline, and sh resets PWD to its own folder,
    so the server runs as a module."""
    args = load("mcp_config.json")["mcpServers"]["ach-memory"]["args"]
    assert args == ["--from", "${PLUGIN_ROOT}", "python", "-m", "memory.cli", "mcp", "--in-pwd"]
    session = tmp_path / "session"
    session.mkdir()
    out = subprocess.run(
        [sys.executable, "-c", "import os, runpy, sys; sys.argv = ['x', 'mcp', '--help']; runpy.run_module('memory.cli', run_name='__main__')"],
        cwd=tmp_path, env={**os.environ, "PWD": str(session)}, capture_output=True, text=True, check=False,
    )
    assert "--in-pwd" in out.stdout


def test_codex_mcp_finds_its_plugin_root_itself():
    """Codex expands nothing in a plugin's MCP config and passes only the variables `env_vars`
    names: a `${...}` there reaches the process verbatim. The shell finds the installed copy of
    this release, and the server starts in the session folder, which names the project."""
    server = load("codex-mcp.json")["mcpServers"]["ach-memory"]
    assert server["command"] == "sh" and server["args"][0] == "-c"
    assert f"/plugins/cache/*/ach-memory/{VERSION}" in server["args"][1]
    assert "cwd" not in server and "env" not in server
    # XDG_CONFIG_HOME: where `ach-cli token`, the usual token command, keeps its session.
    assert {"ACH_MEMORY_URL", "ACH_MEMORY_TOKEN_COMMAND", "ACH_MEMORY_API_KEY", "CODEX_HOME", "XDG_CONFIG_HOME"} <= set(
        server["env_vars"]
    )


def test_antigravity_hooks_run_real_scripts_from_the_plugin_folder():
    """Antigravity reads hooks.json at the root, one named hook per entry, run in the plugin folder."""
    for name, events in load("hooks.json").items():
        for event, handlers in events.items():
            assert event in ("SessionStart", "PreInvocation", "PostInvocation", "Stop", "PreToolUse", "PostToolUse")
            for handler in handlers:
                assert handler["command"].startswith("./"), f"{name}/{event}"
                assert os.access(ROOT / handler["command"], os.X_OK)


def test_antigravity_session_start_injects_the_context_from_the_session_folder(tmp_path):
    """Antigravity ignores plain stdout; it takes a protojson SessionStartHookResult. The session
    folder comes only on stdin."""
    session = tmp_path / "session"
    session.mkdir()
    (tmp_path / "uvx").write_text(
        '#!/bin/sh\nprintf \'### Project purpose\\n"quoted"\\tC:\\\\\\033[0min %s\\n\' "$PWD"\n'
    )
    (tmp_path / "uvx").chmod(0o755)
    out = subprocess.run(
        [str(ROOT / "hooks" / "scripts" / "antigravity-session-start.sh")],
        input=json.dumps({"conversationId": "c", "cwd": str(session), "hookEventName": "SessionStart"}),
        capture_output=True, text=True, cwd=tmp_path, check=True,
        env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "ACH_MEMORY_API_KEY": "k"},
    ).stdout
    text = json.loads(out)["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert f'### Project purpose\n"quoted"\tC:\\[0min {session}' in text  # control bytes dropped


def test_package_json_gives_opencode_and_pi_their_entry_points():
    package = load("package.json")
    assert (ROOT / package["main"]).exists()
    # OpenCode 2 resolves a local plugin directory through `exports`, not `main`.
    assert package["exports"]["."] == "./" + package["main"]
    assert (ROOT / package["pi"]["extensions"][0]).exists()
    assert (ROOT / package["pi"]["skills"][0]).is_dir()


def test_every_manifest_carries_the_release_version():
    for relative in (".claude-plugin/plugin.json", ".codex-plugin/plugin.json", ".antigravity-plugin/plugin.json", "package.json"):
        assert load(relative)["version"] == VERSION, relative
    (entry,) = load(".claude-plugin/marketplace.json")["plugins"]
    assert entry["version"] == VERSION


def test_the_skill_has_exactly_one_copy():
    assert [p.relative_to(ROOT) for p in ROOT.glob("**/SKILL.md") if ".venv" not in p.parts] == [
        Path("skills/ach-memory/SKILL.md")
    ]


def test_every_reference_the_skill_names_exists():
    skill = ROOT / "skills" / "ach-memory"
    named = re.findall(r"`(references/[^`]+)`", (skill / "SKILL.md").read_text())
    assert named
    for relative in named:
        assert (skill / relative).is_file(), relative


def test_the_plugin_endpoint_reads_where_the_image_writes():
    """The HTTPS install path is a Dockerfile COPY and a route that agree on one filename.

    Nothing else connects them: move either and the endpoint 404s on a healthy service,
    which reads as "this release has no bundle" rather than as a broken build.
    """
    from memory.mcp.server import PLUGIN_TARBALL

    copied = [
        line.split()[2]
        for line in (ROOT / "Dockerfile").read_text().splitlines()
        if line.startswith("COPY ") and line.rstrip().endswith(".tgz")
    ]
    assert copied == [str(PLUGIN_TARBALL)]


def test_package_json_ships_the_whole_tree():
    """`files` would strip `pyproject.toml` and `src/`, and the proxy is built from this tree.

    opencode and pi install the npm package, then run
    `uvx --from <package dir> ach-memory mcp`. A `files` allowlist that leaves
    the Python project out packs a bundle whose MCP server cannot start at all:
    `MCP error -32000: Connection closed`, with nothing to say why.
    """
    assert "files" not in load("package.json")


def test_session_start_output_stays_under_the_hosts_inline_limit():
    # Claude Code shows SessionStart output inline only under 10,000 characters: the activation
    # text, a newline, the standing context (capped by context_budget_chars) and the no-project
    # notice must fit together.
    from memory.cli import _NO_PROJECT_NOTICE
    from memory.config import Settings

    activation = (ROOT / "hooks" / "activation.txt").read_text()
    budget = Settings.model_fields["context_budget_chars"].default
    assert len(activation) + 1 + budget + 1 + len(_NO_PROJECT_NOTICE) + 1 < 10_000


@pytest.mark.parametrize("script", ("idle-nudge.sh", "pre-compact.sh"))
def test_nudge_hooks_start_no_python(script):
    """uvx plus Python took ~10 s on a loaded machine, the hosts' hook timeout."""
    code = [line for line in (ROOT / "hooks" / "scripts" / script).read_text().splitlines() if not line.startswith("#")]
    assert not any("uvx" in line or "python" in line for line in code)

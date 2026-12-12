# Otto — engine

A small personal agent: one harness, two brains. It lives on your own
machine, works with real files and programs, and asks before anything
irreversible. The core uses Python’s standard library; optional document and browser workflows require the dependencies listed in the root README.

- **Local brain** — the configured Ollama endpoint and optional fallback. It can be on-device, another computer, or a rented host behind a tunnel. Settings reports the configured location and data boundary; loopback alone does not establish offline or private processing.
- **Frontier brain** — a rented model behind an OpenAI-compatible API.
  Sharper, costs money per use. The everyday model (GPT-6.2 Sol) is
  the default for nonprivate Auto tasks; the hard model (Astra) is
  used for hard tasks.

A small router picks the brain per run (`routing.policy` in
`config.json`). The default policy, `sol-default` (also used when
`policy` is absent, so existing profiles upgrade without a config
edit), sends nonprivate Auto work to Sol when the frontier brain is
enabled and degrades to local with a log note when it is not; the
router is on by default, and a deterministic keyword privacy screen
runs before any frontier routing even if the router is off or
classification fails. Private work — `--tag private`, a private
classification, a keyword-screen hit, or the GUI Private toggle — is
pinned to the local brain with a restricted tool set (no image
generation, browser, MCP data tools, message sending, or frontier
RAG sharing) and never escalates to an API on timeout, local error,
or repeated tool failure. `routing.policy: "legacy"` restores the
previous behaviour exactly (`terra_light`/`default` honoured, router
off unless enabled). Two escalation paths remain for nonprivate
runs: if the local brain fails the same step twice, the run climbs to
the frontier brain; and in Auto mode, if the local brain doesn't
answer within `auto_local_timeout_s`, the run climbs on its own.
Explicit brain choices are respected: force Local and it stays local;
a private pin beats even an explicit frontier choice.

## Files

| File | What it is |
|---|---|
| `agent.py` | The loop: task → brain → tool calls → results → repeat (max 25 steps) |
| `brains.py` | The two brain clients (local via Ollama; frontier via the Responses API) |
| `tools.py` | `run_shell`, `read_file`, `write_file`, `list_dir`, plus `delete_file`, `open_app`, `send_message` and the safety denylist |
| `approvals.py` | The approval gate between agent and GUI, with an audit trail |
| `changes.py` | Per-run capture of file-tool changes, powering the review/revert screen |
| `pulse.py` | Pulse: website watchers + a standing-task queue worked in the background |
| `server.py` + `index.html` | The web GUI (Codex-style: sidebar, threads, composer) |
| `ollama_bridge.py` | Optional: exposes one machine's Ollama to your other machines over Tailscale |
| `config.example.json` | Template — copy to `config.json` and make it yours |
| `start_gui.sh` / `stop_gui.sh` | Start/stop the GUI (pid file `gui.pid`) |
| `start_pulse.sh` / `stop_pulse.sh` | Start/stop Pulse |

Runtime state (never committed): `config.json`, `auth.json`, `logs/`,
`approvals/`, `memory/`, `projects.json`, `pulse.json`.

## Setup

```sh
cp config.example.json config.json   # then edit: machine label, models
./start_gui.sh                       # GUI on http://127.0.0.1:8765
```

First open takes you to a one-time setup page to choose the GUI
password. The password is stored only as a salted scrypt hash in
`auth.json` (mode 0600); sessions are random server-side tokens in an
HttpOnly cookie; failed sign-ins are throttled. The setup page is
served only on the private path (localhost / your own tailnet hosts).

To reach the GUI from your other devices, set `PA_HOST` to the
machine's Tailscale IP before starting — and treat that network as
part of the lock: anyone on it still needs the password.

## Running a task

```sh
python3 agent.py "check the GPU and tell me what's running"
python3 agent.py --tag hard "..."        # ask for the frontier brain
python3 agent.py --brain local "..."     # force a brain
python3 agent.py --stdin                 # task on stdin (used by Pulse)
```

Tags: `private` is a local-only pin (never an API). `hard` goes to
the frontier hard model when a key is present, otherwise local with
a note in the log. `routine` follows the routing policy above
(Sol by default).

## The frontier brain

1. Create an API key with a provider, and **set a spending cap** on
   the account before first use.
2. Point `config.json`'s frontier section at it (`base_url`, `model`,
   `model_hard`).
3. Give Otto the key through the environment (`OPENAI_API_KEY`) or a
   local key file named by `api_key_file` (`.openai-key`, mode 600).

**Never write a key into `config.json` or commit one.** With a key
present, the frontier brain enables itself; `--tag hard`, the
failure escalation, and the Auto patience climb start using it.

## Safety rules

A hard denylist in `tools.py` refuses — and logs — the truly
destructive patterns: `rm` aimed at `/` or the home directory itself,
`mkfs`, `dd` onto a device, disk wiping, `shutdown`/`reboot`/`halt`.
The denylist is absolute: the check runs before the approval gate, so
no approval can override it.

On top of that, **approval brakes**: consequential actions —
`send_message` on any channel, `delete_file`, and shell commands that
delete — pause the run. The GUI shows a plain card saying exactly what
will happen, with Approve / Deny; no answer within
`approval_timeout_secs` (default 180) counts as a no. Every request
and its outcome lands in the run log and the approvals audit.

Message channels are honest per platform: on a Mac, Mail and Messages
via AppleScript; on Windows, Outlook via COM when Outlook is installed
(and "not available on this machine" when it isn't).

## Pulse

`pulse.py` is Otto's background life: **watchers** that check websites
on an interval and report changes, and a **standing-task queue** worked
one at a time through the normal agent loop (frontier brain when a key
exists). Background runs can never approve anything: if a Pulse task
reaches for a send or a delete, the gate answers *deny* automatically,
the action is audited as blocked, and the task is flagged
needs-approval for the owner. Quiet hours apply to tasks; watchers
check silently overnight.

## File I/O and tests

Text files use UTF-8 explicitly. `read_file` keeps the supplied line endings
(and retains its replacement-character behavior for invalid UTF-8).
`write_file` encodes before writing, stages the bytes in a unique temporary
file beside the destination, flushes and fsyncs it, closes it, then commits
with `os.replace`. LF, CRLF, CR and mixed endings are written exactly as
supplied, on every platform. The reported byte count is the UTF-8 byte count.

Restoration uses the same helper, so a failed restore preserves the current
file. Snapshots remain strict UTF-8, text-only and capped at 1 MB; their
original line endings survive capture and restore. Transcripts, change and
approval records, authentication, projects, Pulse state and avatars also use
atomic replacement. Append-only logs remain append-only and use UTF-8;
agent subprocess output is explicitly UTF-8.

Existing permission bits are preserved; auth records explicitly retain mode
0600. New files use private temporary-file permissions (0600 on POSIX).
Home-directory confinement, symlink resolution, the denylist and approval
gates still apply. Atomic replacement changes the inode: hard links, file
ownership, ACLs and extended attributes are not guaranteed to carry over.
This is single-file atomicity, not a transaction across files or protection
against concurrent edits. A process kill can leave a temporary file; handled
write/flush/replace failures clean it up. Power-loss durability of the
renamed directory entry depends on the filesystem; the directory is not
fsynced.

Run the complete stdlib regression suite from the repository root:

```sh
python -W error::ResourceWarning -m unittest discover -s tests -v
```

Tests isolate all runtime state in temporary directories, inject write and
replacement failures, and exercise Unicode, exact line endings, restoration,
permissions and security boundaries. CI runs on Windows, macOS and Linux
with Python 3.10 and 3.13 and UTF-8 mode disabled to cover locale defaults.

## December 2026 integration update

The root README supersedes earlier edition, dependency and privacy claims above. Optional document generation uses installed python-docx/python-pptx/ReportLab/pypdf/pdf2image plus LibreOffice and Poppler; it no longer depends on a private Codex runtime. Engine and root file-I/O tests are separate suites. Loopback can be a forwarded rented inference endpoint, so configure an explicit location and data boundary. Voice is opt-in push-to-talk through the server relay; see the root README for limits. Source publication does not deploy this candidate to an existing installation or establish model training results.

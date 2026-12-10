# Otto's Tool Forge

Otto can build tools for itself. The forge is how — with fences,
a sandbox, and Matthew's approval between a draft and a live tool.

## How it works

1. **Scaffold** (`forge_scaffold`): Otto describes a tool (name,
   purpose, kind, declared capabilities) and the forge creates
   `forge/workshop/<name>/` with the code skeleton, generated
   tests, a `spec.json`, and a README. Kind `mcp` (a standalone
   stdio MCP server) is primary: activation registers it in
   `config.json`, so it rides Otto's existing MCP client. Kind
   `module` builds a plain Python tool module.
2. **Verify** (`forge_verify`): the sandbox checks the tool —
   static fence scan, its generated tests, and a live smoke call —
   with a scrubbed environment, writes confined to the workshop
   folder, network only as declared, and a timeout. Passing writes
   `VERIFICATION.md` and moves the tool draft -> verified.
3. **Activate** (`forge_activate`): pauses at Matthew's approval
   gate (the same `approvals.Gate` machinery as browser
   submissions). Only an explicit approval registers the server in
   the config and marks the tool active. Denial/timeout changes
   nothing.
4. **Disable** (`forge_disable`): removes the server from the
   config and parks the tool as disabled (reversible).

## Hard fences (no approval overrides these)

Forged tools may never: read credentials or key material; bypass
or weaken approvals/the denylist; send messages or submit
anything as Matthew; make payments; modify Otto's engine, safety,
config or memory files. Capabilities are capped: network is
`none` or `read-only`, writes are `none` or the tool's own
workshop folder. See `fences.py`.

## Layout

- `registry.json` — every forged tool and its status.
- `workshop/<name>/` — one folder per tool: code, `spec.json`,
  README, generated tests, `VERIFICATION.md`.
- Statuses: draft -> verified -> active -> disabled (and back to
  active only through approval again).

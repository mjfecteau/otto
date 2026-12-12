# Original Mac engine: practical task validation

This follow-up used a frozen copy of the installed Mac engine, the existing rented
Mistral Small 3.2 24B Q4_K_M model, synthetic data and real fixture file operations.
No personal memory, keys or chat history were copied into the test home. These
were CLI/engine tests, not native-window UI tests or broad model qualification.

Eleven conversational probes covered identity, unit conversion, percentages,
equal weights, CPU terminology, photosynthesis, RAM/storage, French translation,
supplied ownership facts, unknown fictional ownership and an unsent email draft.
The responses were acceptable on review. One uncertainty answer failed the initial
word-matching rule but correctly avoided inventing an owner and requested context;
that scoring correction is recorded separately from the original output.

Five practical tasks exposed real failures:

| Task | Observation |
|---|---|
| Summarize a source file into three saved bullets | Saved and read back correctly |
| Total a CSV into JSON | Correct totals, but a mistyped readback path was initially called verified; corrected run passed |
| Repair two Python functions and run existing tests | Initially repaired code but stopped without running tests; corrected run actually ran and passed them |
| Build a Bootstrap page | Produced the page, three cards and credit; an absent contact-link target required follow-up and remains a task-quality issue |
| Create a nested file-size inventory | Initially stopped at a promise, then guessed zero sizes; measured tool metadata produced the correct index |

## Backport changes

- Track the first explicit artifact-creation request and all successful file-tool
  writes. Require a successful readback of matching latest contents; truncated,
  stale, refused or mismatched reads do not verify a file.
- Require real successful unittest/pytest receipts when an authored action asks
  for Python tests. Supply a quoted test command based on the test file actually
  read, and report incomplete work after bounded recovery attempts.
- Normalize only whole recognized tool-response forms, including the observed
  `run_shell{...}` form, through the existing dispatcher and approval gates. Add
  matching assistant tool-call envelopes before tool results. Prose examples,
  partial JSON, unknown names and invalid argument shapes are rejected. Chat-only
  routes continue to refuse unsolicited tools.
- Return real byte sizes and entry types in directory listings while preserving
  the existing string-name array. Reads include canonical paths and truncation
  metadata. Explicit Local mode stays on the selected backend after tool failure.

The narrow checks are not a general semantic verifier. They do not prove that
arbitrary generated content is correct, track every artifact in a multi-output
request, or fully capture raw shell edits. Independent artifact checks remain
necessary. Repeated shell-command failure and complex page editing remain weak.
No model weights were trained or changed.

Validation passed 188 focused current-engine checks and 13 actual legacy-engine
integration checks. The code and directory-metadata changes were installed in the
active Mac engine with a verified code rollback copy. Existing credentials,
configuration, memory, chats and the running password-protected server were kept.

## Operator notes

The version-checked preparation script accepts an optional historical tools file
and separate output path. Review and test prepared files outside the live home.
Install `conversation.py` and `legacy_completion.py` before the prepared tools and
agent files. Preserve credentials and user data in place; do not copy them into a
repository or test home. These files update engine behavior, not the native app
bundle, authentication backend or model weights.

The QA runner restricted tool paths to each fixture and sandboxed generated shell
commands. Preflight checks verified that unrelated user-file access, outside
writes and network connections were blocked. Early sandbox setup attempts failed
to start macOS's loader; no model commands were run until preflight passed. An
overly broad QA filter also confused Python file opens with app launching; that
harness error was corrected and its failed attempts retained. A page follow-up
hit a test-client timeout before a write; the live app's timeout was not changed.

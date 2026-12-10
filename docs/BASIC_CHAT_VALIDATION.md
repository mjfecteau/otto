# Basic chat routing

An older installed Mac engine instructed the model to work through every message
using tools, including ordinary questions. The current engine has a separate chat
path. This change shares a concise, grounded chat prompt, recognizes social
greeting variants, and supplies a version-checked backport for the original Mac
engine. It preserves action routing and private-mode boundaries.

The legacy backport answers whole greetings without model initialization, sends
ordinary factual chat without a tool menu, and blocks both native and JSON action
responses from executing tools on that route. It allows one corrective response
attempt. Ordinary action requests retain the existing execution and approval path.
It does not replace authentication, configuration, memory, history or model weights.

## Observed evaluation

Eight synthetic questions were run through the actual legacy CLI before and after
the change, using the existing Mistral Small 3.2 24B Q4_K_M model on a rented GB10.
No proposed tool was executed. No private memory, API key, chat transcript or
training data was submitted; evaluation homes contained synthetic configuration.

| Check | Baseline | Candidate |
|---|---|---|
| Greeting | pass, 4.977 s | pass, 0.066 s, no model call |
| Greeting with a salutation | pass, 4.118 s | pass, 0.064 s, no model call |
| Addition | pass | pass |
| Capital of France | pass | pass |
| French translation | pass | pass |
| Supplied-text summary | pass | pass |
| Why ice floats | pass | pass |
| Unknown fictional project owner | invented an owner/company | said information was unavailable |

This is a small behavioral comparison, not broad model qualification or training.
The reported greeting failure was not reproduced in the baseline at evaluation
time. The new greeting route removes dependence on a model/backend round trip;
its timing must not be presented as faster GPU generation. Fourteen real model
requests were made across the two eight-case runs; the two candidate greetings
used the local conversational path.

Validation also passed 163 focused current-engine tests (routing, current facts,
memory, startup, quality and recovery) and six actual legacy-engine checks. The
legacy checks verify zero model initialization for greetings, no tool menu for
basic questions, rejection of unsolicited native/JSON tools, and preserved action
and private-mode routes. The installed Mac engine answered the exact greeting in
0.092 seconds with zero model/tool calls. Anonymous app access remained protected.

An initial regression run from a temporary directory failed because filesystem
tests intentionally reject writes outside the user's home, and several modules
require the engine import path. The suite passed from the proper project workspace
with the engine import path set; no filesystem protection was relaxed.

## Original Mac engine backport

`scripts/backport_basic_chat.py` prepares, but does not install, a patched agent
from an exact supported historical SHA-256. It refuses to modify the input file or
an unknown/changed revision. Copy `engine/conversation.py` alongside the prepared
agent in an isolated test home, verify it, and retain a hash-verified code rollback
copy before updating a live installation. The existing GUI launches an agent per
turn, so this code-only update does not require restarting its password-protected
server or invalidating its sessions. Existing credentials and user data must stay
in place; do not copy them into the test home or repository.

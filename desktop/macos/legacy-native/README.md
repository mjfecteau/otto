# Original Mac-engine update 1.0.2 (4)

Developed by [914 Labs](https://914labs.dev/).

This Cocoa/WKWebView build preserves the original installed engine and its bundle identifier. It remains separate from the newer `desktop/macos/native` release pipeline.

Build with `python3 desktop/macos/legacy-native/build.py --output /private/tmp/otto-native-build` from the repository. Use an empty output directory. Xcode Command Line Tools and macOS arm64 are required. The local build is ad-hoc signed and not Developer ID notarized.

The updater preflights eleven code/assets files and preserves unknown source before any write. It keeps code rollback copies under `~/Otto/code-backups`, leaves account/password, API key, settings, memory and prior transcripts in place, and refuses to update while a task is running. Changed server code triggers one local-server restart. Normal sign-in may be needed afterward because sessions are held in memory. No authentication boundary is removed.

The selected chat supplies at most eight recent exchanges and 24,000 characters to a follow-up request. New chat starts without another chat's messages. Old system prompts, tool calls and tool results are excluded; prior tool actions are not replayed. New transcripts use unique run identifiers and owner-only file permissions. Saved chats can be reopened to continue a branch.

Inference requests retry transient connection/service failures at most three times within a two-minute total deadline. Missing-model, authentication and permission errors fail without retries or provider changes. Model errors produce an explicit incomplete answer and failure status. Explicit Local stays on the configured backend; private requests do not use the Auto timeout escalation path.

The app distinguishes the interface/file-tool host from the configured model service. An optional per-brain `location` field supplies operator-verified inference location. Runtime facts exclude credential fields and URL credentials/query strings. They describe configuration, not a fresh hardware inspection.

New installations need Python 3 and a working model endpoint. `scripts/fix_mistral_tool_template.py` creates a corrected Mistral tool-template alias reusing existing weights, with 32K context by default. The original base model is retained. No model weights or private runtime files are bundled. The ordinary model's reasoning and arithmetic remain fallible; this update is not training or a claim of general reliability.

For isolated fresh-install checks, `OTTO_INSTALL_DIR` selects a test destination and `OTTO_SKIP_START=1` skips LaunchAgent registration and startup. Empty task examples are supported. Installer refusals preserve an existing engine and private state.

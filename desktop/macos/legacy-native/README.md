# Native Otto Mac update 1.0.1 (4)

Developed by [914 Labs](https://914labs.dev/).

This Cocoa/WKWebView build uses the same bundle identifier and website data store as the installed Mac app. It updates only six version-checked engine code files; existing account, password, API key, settings, memory and chat files stay in place. Helpers are installed before the agent entry point. Unknown source or active tasks stop the update. A code-only rollback copy stays under `~/Otto/code-backups`. The server is not restarted by a code update.

Build: `python3 desktop/macos/legacy-native/build.py --output /private/tmp/otto-native-build` from this repository. The output directory must not contain an app already. Xcode Command Line Tools and macOS arm64 are required. The resulting app is ad-hoc signed, without Developer ID notarization.

For a new installation, Python 3 and a configured Ollama model endpoint are required. The included installer handles an empty destination only, preserves independent local authentication, and does not provision paid services. The tested Mistral model needs the corrected template from `scripts/fix_mistral_tool_template.py`. Use that script with your existing Ollama address and base model, then select the returned alias in Otto’s local-brain settings. It reuses existing weights; it does not fine-tune them. Existing configured Macs retain their endpoint and selected model.

The runtime directory contains the original flat Mac engine plus the narrow reliability backport. It deliberately does not substitute the separately evolved engine package. Regenerate agent/tools with `scripts/backport_basic_chat.py` when changing that backport; keep the generated runtime files synchronized.

For isolated installation validation, set `OTTO_INSTALL_DIR` to a fresh directory and `OTTO_SKIP_START=1` to skip login registration and service startup.

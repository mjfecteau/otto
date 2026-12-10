# Otto integration validation — December 10, 2026

Developed by [914 Labs](https://914labs.dev/).

This source candidate combines the richer Mac chat/document engine, the Mac interaction corrections, MSI repository/model/MCP capabilities and the issue #1 atomic UTF-8 fix. Original checkouts and production services were preserved. Runtime credentials, private configuration, personal memory, raw chats, model weights and operational briefing scripts are excluded.

## Executed checks

- Root atomic file suite: 33 tests passed on Mac Python 3.13, including encoding/replacement failure injection, exact line endings, restore and permission boundaries.
- Final engine suites on Mac Python 3.13 and MSI Linux aarch64 Python 3.12: **449 run, 447 passed, 2 credential-dependent checks skipped on each host**. Both skips required an actual configured secret and were not treated as passes. The final 33 root file-I/O checks also passed on MSI.
- Actual PPTX, DOCX and PDF generation, independent parse/render, native Word footnotes, source quotes and immutable-download digest checks passed. The first generated slide and Word page were also visually inspected.
- Real Chromium tests cover history, follow-up origin, concurrent uploads, scroll behavior and recoverable errors.
- Voice: synthetic provider round trip; real HTTP auth/same-origin/size limits; redacted failures; single-turn concurrency; real Chromium fake-microphone Record/Finish/Send/Discard. No paid provider request or physical microphone was used. Keys remain server-side. Closing a submitted HTTP request does not guarantee immediate provider cancellation; the server bounds the turn separately.
- A development Mac preview was built, ad-hoc signed and its signature verified. The packaged engine's authenticated UI showed the visible 914 Labs credit and the inference-location/data-boundary disclosure in a disposable profile. This is a Python-dependent browser launcher, not a self-contained notarized native release.
- Source secret-pattern review found only two known synthetic credential-rejection fixtures; neither is a real key. Private runtime paths and operational source were not included.

## Inference location

Read-only inspection established that MSI's loopback Ollama endpoint was forwarded by an existing SSH tunnel to a rented GB10. A loopback URL is not proof of on-device inference. The candidate separates the work host from declared inference location; undeclared inference locations remain explicitly unverified. It does not reconfigure the live tunnel or silently move models.

A three-case synthetic text/tool-planning probe was run only because the requested model was already resident. Model-proposed tools were not executed. This small probe does not establish general task quality, private-data handling by the rented host, gameplay performance, model training or production qualification. Its measured receipt is included separately when retrieved. Ollama residency is not a measured per-request GPU peak and unified memory may differ from dashboard VRAM readings.

## Remaining release limits

No valid Developer ID signing identity was available, so signed/notarized distribution remains blocked on that credential. Existing installed applications were not replaced. Full desktop mouse/keyboard control is not integrated or qualified. The optional training orchestrator requires a separately installed worker, reviewed data and held-out evaluation; no new model training was performed here. Actual OpenAI voice account/model access and physical microphone behavior remain unverified. Existing prototype model names/prices are configurable examples; API inventory and task tests determine actual availability.

The Realtime relay follows the [official Realtime guide](https://developers.openai.com/api/docs/guides/realtime) and [server WebSocket guide](https://developers.openai.com/api/docs/guides/voice-websockets?api=realtime). The browser sends bounded PCM16 audio to Otto, which opens the provider connection after explicit Send. Voice has no file or desktop tools.

## Measured synthetic inference

Model: `mistral-small3.2:24b-instruct-2506-q4_K_M`; declared inference location: rented GB10 via the existing MSI SSH tunnel. **3/3 probes passed** (source grounding, arithmetic, read-file tool planning). Per-request wall times were grounding 20.423 s, arithmetic 17.426 s, read_plan 18.058 s. No proposed tool was executed. Ollama reported 36998437928 bytes of model residency; this is not a measured per-request GPU peak. See [the receipt](receipts/synthetic-inference-20261210.json).

## CI follow-up

GitHub's Windows matrix reproduced a cp1252 decoding failure in a configuration reader after the source integration. Configuration, memory, history and related text I/O now specify UTF-8. A new locale regression exercises that complete read/log/transcript path with cp1252 defaults. The final follow-up passed 33 root checks and 447 engine checks with 2 credential skips on both Mac and MSI.

The synchronized Documents filesystem added `com.apple.FinderInfo` to the earlier loose preview app after its build, invalidating that loose signature. The final stable ZIP was built outside that folder, copied back, extracted into a fresh temporary folder, and its ad-hoc signature and authenticated UI were verified there. Only Finder presentation/resource-fork metadata is cleared in newly generated build output; quarantine and provenance are preserved. The ZIP remains a local Python-dependent development preview, not a notarized distributable.

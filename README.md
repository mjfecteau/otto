# Otto

Otto is a personal agent with a shared Python engine and browser interface. It can work on files, retrieve selected project context, read attachments and produce verified PDF, Word and PowerPoint downloads. Developed by [914 Labs](https://914labs.dev/).

The engine runs on your work machine. Its configured Ollama endpoint can be on-device, another computer or a rented host behind a tunnel. **Local is a routing choice, not proof of on-device or offline processing.** Settings reports the configured inference location and data boundary. Declare both in your private configuration. Frontier is an optional paid API route; explicit Local tasks do not escalate to Frontier.

## Start

Use Python >=3.10. The core engine uses the standard library. Document generation needs the packages in `engine/requirements.txt`, LibreOffice and Poppler. Browser tests/automation additionally need Playwright and its Chromium installation.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r engine/requirements-test.txt
.venv/bin/python -m playwright install chromium
cd engine
cp config.example.json config.json
# Edit model endpoints, location_label and data_boundary. Never add keys here.
../.venv/bin/python server.py
```

Open http://127.0.0.1:8765 and set an independent application password. Use the environment or an ignored key file for optional API credentials. Binding defaults to loopback; configure `PA_HOST` and `PA_PRIVATE_HOSTS` deliberately for a private deployment. Existing private access should remain protected when adding remote access.

## Included capabilities and limits

- Saved chats, queued dependent follow-ups, projects, Trash/restore, cancellation and approval cards.
- Attachments and document source quotes, native Word footnotes and editable PowerPoint drafts. Downloads require authentication and an unchanged verified file digest. Document success requires actual parse/render checks.
- Atomic UTF-8 writes and restoration, exact line endings and preservation of existing content on failed encoding/replacement.
- Optional repository index, RAG, MCP, model inventory and approval-gated fine-tuning orchestration. Installed tools do not establish trained model quality; training needs a separately installed worker, reviewed data and held-out evaluation. No weights or private datasets are published here.
- Opt-in push-to-talk: record up to 15 seconds locally, then Send to OpenAI. Configure `voice.enabled` and a supported `voice.model` in your private config. Keys remain server-side; recordings are not written by the relay. Each turn is independent, has no file/desktop tools, and can incur API charges. Browser fake-microphone and synthetic provider tests are not live-account or physical-microphone verification. Closing the dialog stops local capture/playback; an already submitted provider turn may continue until its server limit.

The safety denylist and approval brakes reduce risk but do not sandbox arbitrary approved shell execution. Preserve backups and inspect consequential actions. See [engine details](engine/README.md) and [validation](docs/RELEASE_VALIDATION.md).

## Tests

```sh
.venv/bin/python -W error::ResourceWarning -m unittest discover -s tests -v
(cd engine && ../.venv/bin/python -m unittest discover -s tests -v)
.venv/bin/python scripts/document_smoke.py build/document-smoke
```

CI checks core file I/O on Windows, macOS and Linux with Python 3.10/3.13. Its Linux engine job installs browser/document dependencies and runs synthetic end-to-end checks.

## Mac preview packaging

`python3 desktop/macos/build_preview.py` creates an ad-hoc signed **development preview**, requiring an installed Python and optional dependencies. It uses a separate `Otto-Preview` data directory and port 18766, preserves private runtime files and refuses to take over an occupied port. Set `OTTO_PREVIEW_PYTHON` at build time for your Python environment. The builder also creates a ZIP. For signature review use an output folder outside synchronized Documents storage, which added signing-incompatible Finder metadata to the local app during this task; keep the verified ZIP as the stable package. It opens the browser interface; it is not a self-contained native release.

No valid Developer ID signing identity was available during this release task. A signed/notarized distributable, installed-app migration, physical-speech provider transcription/playback and broad desktop-control proficiency remain release work. Physical microphone capture and Discard were separately verified in an isolated native QA fixture. The existing production services and installed apps were not replaced by this source publication.

Private configs, credentials, personal memory, raw chats, operational source material, runtime logs and model weights are excluded from this public repository.

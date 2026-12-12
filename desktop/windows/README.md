# Otto Windows candidate

Developed by [914 Labs](https://914labs.dev/).

Extract the entire ZIP, then open `Start-Otto.cmd`. Python is bundled; a configured
model endpoint is still required for model-backed tasks. The engine runs locally
on `127.0.0.1:18767` and opens your browser. Close the minimized engine console to
stop it. The webpage includes the 914 Labs developer credit.

This candidate uses `%LOCALAPPDATA%\914 Labs\Otto-Candidate`. It preserves any
existing account/settings/history there across candidate upgrades and does not
replace an older `Otto` installation, service or native shell. Set an independent
application password on first launch. Do not copy private runtime files into the
extracted program folder. Exit the engine before replacing the extracted program
folder with a newer candidate; your separate profile stays in place.

This build is unsigned and is distributed as a release candidate, not a signed
Windows installer. Do not disable Windows security to run it. LibreOffice,
Poppler and Playwright browser engines remain optional external dependencies.
Frozen Forge code verification needs a standalone Python installation. Voice is
opt-in, requires a configured provider, and sends audio only after Send.

Build on Windows x64 in a private virtual environment with `engine/requirements-test.txt`
and PyInstaller installed:

```powershell
python desktop/windows/build.py --output C:\path\to\fresh-output
```

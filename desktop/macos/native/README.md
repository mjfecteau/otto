# Native Mac candidate

Developed by [914 Labs](https://914labs.dev/).

Build on macOS with Xcode command-line tools, a native Python and a private build environment containing `engine/requirements.txt` and PyInstaller. Do not copy private configuration, memory or keys into the bundle.

```sh
python desktop/macos/native/build.py --output /private/tmp/otto-native-build
```

The builder requires a fresh output directory. It packages immutable assets and Python, compiles the Swift interface, signs, verifies and writes a ZIP plus SHA-256 receipt. The candidate uses `~/Library/Application Support/914 Labs/Otto-Candidate` and loopback port 18767. It does not replace the installed application or reuse its account. Establish the candidate’s own password on first launch, then configure the model/provider you intend to use.

For distribution, use an existing valid **Developer ID Application** identity and an already configured notary keychain profile:

```sh
python desktop/macos/native/build.py --output /private/tmp/otto-native-distribution --identity 'Developer ID Application: YOUR VERIFIED IDENTITY' --notary-profile YOUR_EXISTING_PROFILE
```

Without these options, the result is an ad-hoc development candidate, not a notarized public release. The notarized path is implemented but has not been executed because a valid identity is unavailable. Do not disable Gatekeeper or strip quarantine to make a distribution test pass. Validate the notarized archive on a second Mac before calling it release-qualified.

For an isolated interactive check, launch the candidate executable with `--packaging-qa` and set `OTTO_QA_PROFILE` to a new private directory. That mode uses port 18768 and a nonpersistent WebKit session. Never reuse a production port or copy a real account into the QA profile. Supply an existing provider key through the process environment or private profile, never a build argument or committed file.

Physical voice acceptance needs a person: open Voice, choose Record, approve the microphone prompt, speak a short nonsensitive phrase, finish, then choose Send. Check playback and transcript, then verify Discard sends nothing. Synthetic microphone/provider checks do not substitute for this test. On December 12, physical capture and Discard were verified in the native WKWebView using the packaged capture script and a loopback-only fixture that blocked provider requests. Non-audio metrics showed input samples; no raw audio was saved. That check does not qualify physical-speech provider transcription/playback.

LibreOffice/Poppler and browser engines are optional external dependencies. Frozen Forge code verification needs standalone Python. The bundled engine fails clearly for that unsupported verification mode rather than executing arbitrary generated code through a misleading Python command.

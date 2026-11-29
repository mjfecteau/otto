# Otto — Your computer, handled.

Otto is a personal AI agent that lives on your own Mac, Windows PC and phone, and does real work — files, code, messages and research — asking before anything irreversible.

Otto is not a chatbot window onto someone else's server. It is an agent that
lives where you live: on your own machines, under your account, with its work
written in a log you can read. It thinks with a local model for routine work
(free, private, offline-capable) and rents a frontier model by API for the
hard tasks — you pay for the thinking you actually use, and no one else's
subscription seat.

## The editions

One codebase, four homes:

- **Home base (Linux workstation)** — the original Otto: engine + web GUI on
  a small always-on box, reachable from the owner's other devices over
  Tailscale. Also lends its local model to the laptop editions over a
  tailnet-only bridge.
- **Windows** — the full agent living on the PC itself (Python, stdlib only),
  started at login, serving its GUI on localhost. A small companion window
  app (WebView2) is included in the downloads.
- **Mac** — the same engine as a self-contained package with a one-command
  installer (`install.sh`), a login LaunchAgent, and message-sending through
  Mail and Messages via AppleScript.
- **iOS & Android companions** — thin native shells (SwiftUI/WKWebView and
  Kotlin/WebView) that put Otto's interface on the phone. The phone is a
  face, not a home: Otto runs on the computers; the phone talks to it.
  iOS ships via TestFlight; Android as a direct APK.

## Full access, with brakes

Otto can run shell commands and work with real files, so it is built around
a brake pedal:

- **A hard denylist** in the engine refuses the truly destructive patterns
  (wiping disks, deleting the home directory itself, power commands) —
  checked *before* anything else, and no approval can override it.
- **Approval brakes**: consequential actions — sending a message, deleting
  a file, shell commands that delete — pause the run and show a plain
  Approve / Deny card saying exactly what will happen. No answer within
  the timeout counts as a no. Every request and outcome is audited.
- **A password lock** on the web GUI: salted scrypt hash, server-side
  sessions, throttled sign-ins, and a one-time setup page that is only
  served on the private (local/tailnet) path.
- **Everything is logged** — every run, every tool call, every change
  Otto's file tools make (with a review screen that can revert them).

## This repository

| Path | What it is |
|---|---|
| `website/` | The public site (static `index.html` + the ring icon set in `icons/`) |
| `engine/` | The Otto engine source — agent loop, brains, tools, GUI, Pulse (see `engine/README.md`) |
| `BRAND.md` | The canonical brand texts and icon rules |

## Status

Otto is a personal project, built and used daily by its owner. The public
site is headed for **consideritotto.com** — the domain was chosen on
2026-11-29; registration and the Cloudflare wiring are still pending, so
the site's download buttons already point at their future
`https://consideritotto.com/download/…` paths but do not resolve yet.

## A note on secrets

This repository is deliberately clean: no API keys (the frontier key comes
from the environment or a local key file that is never committed), no
password hashes, no logs, no personal data. `engine/config.example.json`
is the template; your real `config.json` stays on your machine.

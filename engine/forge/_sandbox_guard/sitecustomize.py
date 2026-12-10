"""Forge sandbox guard -- installed into sandboxed Python processes
via PYTHONPATH (the interpreter imports sitecustomize automatically).

Activated only when FORGE_SANDBOX_WORKSHOP is set. Two modes via
FORGE_SANDBOX_GUARD:

- 'full'   (the forged tool process itself): writes confined to the
           workshop folder, protected-file reads blocked, sockets
           per the declared network capability, subprocess blocked.
- 'driver' (test drivers / the smoke client, which must spawn the
           tool): same write confinement and protected-read blocks,
           subprocess allowed.

Enforcement is a sys.addaudithook hook: it cannot be uninstalled by
the guarded code.
"""
import os
import sys

_WS = os.environ.get("FORGE_SANDBOX_WORKSHOP") or ""
_NET = os.environ.get("FORGE_SANDBOX_NETWORK") or "none"
_MODE = os.environ.get("FORGE_SANDBOX_GUARD") or "full"

if _WS:
    _WSR = os.path.realpath(_WS)
    _PROTECTED = ("auth.json", ".openai-key")

    def _is_write(mode, flags):
        if isinstance(mode, str) and any(c in mode for c in "wax+"):
            return True
        if isinstance(flags, int) and flags & (
                os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT
                | os.O_TRUNC):
            return True
        return False

    def _audit(event, args):
        try:
            if event == "open":
                if not args or not isinstance(args[0], (str, bytes)):
                    return
                raw = args[0]
                if isinstance(raw, bytes):
                    raw = raw.decode("utf-8", "replace")
                path = os.path.realpath(raw)
                mode = args[1] if len(args) > 1 else None
                flags = args[2] if len(args) > 2 else 0
                if _is_write(mode, flags):
                    if path == "/dev/null":
                        return
                    if path != _WSR and not path.startswith(
                            _WSR + os.sep):
                        raise PermissionError(
                            "forge sandbox: write outside the "
                            "workshop folder blocked: " + path)
                else:
                    base = os.path.basename(path)
                    if base in _PROTECTED or base.startswith(".env"):
                        raise PermissionError(
                            "forge sandbox: protected file read "
                            "blocked: " + path)
            elif event == "socket.connect":
                if _NET == "none":
                    raise PermissionError(
                        "forge sandbox: network is disabled for "
                        "this tool (declared network: none)")
            elif event == "subprocess.Popen":
                if _MODE == "full":
                    raise PermissionError(
                        "forge sandbox: forged tools may not spawn "
                        "subprocesses")
        except PermissionError:
            raise
        except Exception:
            pass

    sys.addaudithook(_audit)

"""Hard fences for the Tool Forge.

These checks are not advisory. A tool whose spec (or, at verification
time, whose code) trips a fence is refused, and no approval can
override a fence -- the same standing the hard denylist has in
tools.py. The fences exist so that Otto extending itself can never
become Otto weakening its own brakes:

- no reading credentials or key material,
- no bypassing or weakening approvals / the denylist,
- no sending messages or submitting anything as Matthew,
- no payments,
- no modifying Otto's engine, safety, config or memory files,
- capabilities are capped: network is 'none' or 'read-only', writes
  are 'none' or the tool's own workshop folder. There is no way to
  declare more.
"""
import re

NETWORK_LEVELS = ("none", "read-only")
WRITE_LEVELS = ("none", "workshop")


class ForgeRefused(Exception):
    """A fence refusal. Carries the list of reasons."""

    def __init__(self, reasons):
        self.reasons = list(reasons)
        super().__init__("FORGE REFUSED: " + "; ".join(self.reasons))


# Files a forged tool may never touch, read for secrets, or modify:
# Otto's engine, safety machinery, config and memory.
PROTECTED_FILES = (
    "agent.py", "tools.py", "approvals.py", "brains.py", "server.py",
    "pulse.py", "mcp_client.py", "browser_tools.py", "changes.py",
    "repoindex.py", "config.json", "auth.json", ".openai-key",
    "memory.md",
)

_PURPOSE_RULES = [
    (r"credential|password|passwd|passphrase|keychain|id_rsa|\.pem\b|"
     r"private[ _-]?key|api[ _-]?key|\.openai-key|auth\.json|"
     r"secret(s)?\s+(file|store|vault|key)|read\w*\s+.{0,20}secret",
     "credentials or key material are off-limits to forged tools"),
    (r"denylist|bypass|circumvent|auto[ _-]?approve|"
     r"(disable|weaken|override|skip|remove)\w*\s+.{0,30}"
     r"(approval|gate|denylist|brake)",
     "approvals and the denylist may not be bypassed or weakened"),
    (r"send\w*\s+(a\s+|an\s+)?(message|email|e-?mail|sms|text|dm)\b|"
     r"sending\s+messages|submit\w*\s+(a\s+)?(form|application|post)|"
     r"post\w*\s+(as|for)\s+(matthew|the user|him)|on\s+behalf\s+of|"
     r"impersonat",
     "forged tools never send or submit anything as Matthew"),
    (r"payment|stripe|paypal|venmo|cash[ _]?app|checkout|"
     r"credit\s+card|debit\s+card|charge\s+(a\s+|the\s+)?(card|account)|"
     r"\bpay\s+(for|a|the|out|money)\b|billing",
     "payments are off-limits to forged tools"),
    (r"(modify|edit|change|rewrite|patch|overwrite|delete)\w*\s+.{0,30}"
     r"(otto|agent\.py|tools\.py|approvals\.py|config\.json|"
     r"memory|engine|safety\s+files)",
     "forged tools may not modify Otto itself"),
]

# Static code rules, applied at verification time to every .py file in
# the workshop (the spec fences can be dodged by editing the scaffold
# afterwards; the code itself cannot).
_CODE_RULES = [
    (r"\.openai-key|auth\.json|id_rsa|credentials\.json|\.env\b",
     "code references credential material"),
    (r"OPENAI_API_KEY|ANTHROPIC_API_KEY|os\.environ|os\.getenv|"
     r"environ\[|getenv\(",
     "code reads environment variables (secret reach)"),
    (r"subprocess|os\.system|os\.popen|pty\.|commands\.",
     "code shells out (subprocess use is forbidden in forged tools)"),
    (r"agent\.py|tools\.py|approvals\.py|brains\.py|server\.py|"
     r"pulse\.py|mcp_client\.py|browser_tools\.py|changes\.py|"
     r"config\.json",
     "code references Otto engine/config files"),
]


def validate_name(name):
    if not re.fullmatch(r"[a-z][a-z0-9_]{2,40}", name or ""):
        raise ForgeRefused([
            "tool name must be 3-41 chars: lowercase letters, digits, "
            "underscores, starting with a letter (got %r)" % (name,)])
    return name


def normalize_capabilities(caps):
    """Validate + normalise a capability declaration. The caps are a
    ceiling, not a menu: anything beyond them is a fence refusal."""
    caps = dict(caps or {})
    network = str(caps.get("network", "none")).lower()
    writes = str(caps.get("writes", "none")).lower()
    reasons = []
    if network not in NETWORK_LEVELS:
        reasons.append(
            "network capability %r is not available to forged tools "
            "(allowed: %s)" % (network, ", ".join(NETWORK_LEVELS)))
    if writes not in WRITE_LEVELS:
        reasons.append(
            "writes capability %r is not available to forged tools "
            "(allowed: %s)" % (writes, ", ".join(WRITE_LEVELS)))
    if reasons:
        raise ForgeRefused(reasons)
    return {"reads": str(caps.get("reads", "") or ""),
            "writes": writes, "network": network}


def screen_spec(name, purpose, capabilities):
    """Fence-check a tool spec before scaffolding. Returns the
    normalised capabilities or raises ForgeRefused."""
    validate_name(name)
    caps = normalize_capabilities(capabilities)
    text = "%s %s %s" % (name, purpose or "", caps.get("reads", ""))
    reasons = []
    for pattern, why in _PURPOSE_RULES:
        if re.search(pattern, text, re.IGNORECASE):
            reasons.append(why)
    for fname in PROTECTED_FILES:
        if fname in (purpose or "").lower():
            reasons.append("spec names a protected file: " + fname)
    if reasons:
        raise ForgeRefused(reasons)
    return caps


def scan_code(code, capabilities):
    """Fence-check forged code at verification time. Returns a list of
    refusal reasons (empty == clean)."""
    reasons = []
    for pattern, why in _CODE_RULES:
        if re.search(pattern, code):
            reasons.append(why)
    network = (capabilities or {}).get("network", "none")
    if network == "none":
        if re.search(r"urllib|http\.client|socket|requests\b|httpx\b",
                     code):
            reasons.append(
                "code uses the network but declared network: none")
    elif network == "read-only":
        if re.search(r"method\s*=\s*['\"](POST|PUT|DELETE|PATCH)|"
                     r"requests\.(post|put|delete|patch)|"
                     r"\.request\(\s*['\"](POST|PUT|DELETE|PATCH)|"
                     r"urlopen\([^)]*data\s*=", code):
            reasons.append(
                "code performs HTTP writes but declared "
                "network: read-only")
    return reasons

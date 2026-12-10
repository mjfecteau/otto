#!/usr/bin/env python3
"""Apply the Tool Forge registration hook to agent.py.

The hook is a small, clearly-delimited block in main(), immediately
after the init_capabilities call: it registers the forge tools as
dynamic tools, and any failure leaves Otto running without them.

Usage: python3 -m forge.apply_hook [path-to-agent.py]

Idempotent: a second run reports 'already applied' and changes
nothing. The anchor line must appear exactly once; otherwise the
script refuses and changes nothing.
"""
import os
import sys

ANCHOR = '    toolmod.init_capabilities(cfg, log=log.log)'
MARKER = '# --- Tool Forge (forge/): tools Otto built for itself ---'
BLOCK = [
    '    ' + MARKER,
    '    try:',
    '        import forge as _forge_pkg',
    '        _forge_pkg.register_tools(toolmod, cfg, log=log.log)',
    '    except Exception as e:',
    "        log.log('Tool Forge unavailable: %s' % e)",
]


def apply(path):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    if MARKER in text:
        return 'already applied'
    lines = text.split('\n')
    hits = [i for i, line in enumerate(lines) if line.startswith(ANCHOR)]
    if len(hits) != 1:
        raise SystemExit('anchor found %d times in %s; refusing'
                         % (len(hits), path))
    at = hits[0]
    lines[at + 1:at + 1] = BLOCK
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding="utf-8") as f:
        f.write('\n'.join(lines))
    os.replace(tmp, path)
    return 'applied at line %d' % (at + 2)


if __name__ == '__main__':
    target = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        'agent.py')
    print(apply(target))

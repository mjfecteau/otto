#!/usr/bin/env python3
"""Tiny TCP bridge: exposes the MSI's Ollama to the tailnet.

Ollama on this box listens only on 127.0.0.1:11434. Otto's laptop
editions (Mac/Windows) think with this Ollama as their local brain,
so this bridge listens on the tailnet address and forwards, byte for
byte, to the local Ollama. It binds ONLY the tailnet IP -- nothing is
exposed to the LAN or the internet. Ollama itself has no auth: any
device on Matthew's own tailnet could use it. That is the trade he
chose for a shared local brain; the bridge is run by the
otto-ollama-bridge systemd user service.
"""
import asyncio

LISTEN_HOST = os.environ.get("OTTO_BRIDGE_HOST", "127.0.0.1")   # this box's tailnet address
LISTEN_PORT = 11434
TARGET_HOST = "127.0.0.1"
TARGET_PORT = 11434


async def pipe(reader, writer):
    try:
        while True:
            data = await reader.read(65536)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except (ConnectionError, asyncio.CancelledError):
        pass
    finally:
        try:
            writer.close()
        except Exception:
            pass


async def handle(client_r, client_w):
    try:
        target_r, target_w = await asyncio.open_connection(
            TARGET_HOST, TARGET_PORT)
    except OSError:
        client_w.close()
        return
    await asyncio.gather(pipe(client_r, target_w),
                         pipe(target_r, client_w))


async def main():
    server = await asyncio.start_server(handle, LISTEN_HOST, LISTEN_PORT)
    print("ollama bridge: %s:%d -> %s:%d"
          % (LISTEN_HOST, LISTEN_PORT, TARGET_HOST, TARGET_PORT),
          flush=True)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())

"""Fake SMTP server for the human-input flows: catches the mail the backend sends (form deliveries,
delivery tests), so no flow reaches a real mail server. Harness code, not Dify's.

SMTP on --port (default 8025): accepts every sender and recipient, no TLS, no authentication (AUTH
is accepted with any credentials, in case the backend logs in). Each message is parsed and kept in
memory until reset. An HTTP side on --http-port (default 8095) shows what arrived:

  GET  /messages      200 [{from, to: [...], subject, text, html}] in arrival order
  POST /reset         drops every kept message

The state snapshot (`paritylib/state.py`, scope `mail`) reads /messages, so a flow compares the mail
two backends sent like it compares their database rows.

Run:   uv run python fake-smtp/server.py      (or `bin/parity up fake-smtp`)
"""

import argparse
import asyncio
import email
import email.policy
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MESSAGES: list[dict] = []
LOCK = threading.Lock()


def _parse(raw: bytes, sender: str, recipients: list[str]) -> dict:
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    text = html = ""
    for part in msg.walk() if msg.is_multipart() else [msg]:
        kind = part.get_content_type()
        if kind == "text/plain" and not text:
            text = part.get_content()
        elif kind == "text/html" and not html:
            html = part.get_content()
    return {"from": sender, "to": sorted(recipients), "header_from": str(msg.get("From") or ""), "header_to": str(msg.get("To") or ""),
            "subject": str(msg.get("Subject") or ""), "text": text, "html": html}


class Session:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.reader, self.writer = reader, writer
        self.sender, self.recipients = "", []

    async def reply(self, line: str):
        self.writer.write((line + "\r\n").encode())
        await self.writer.drain()

    async def run(self):
        await self.reply("220 parity-fake-smtp ready")
        while line := await self.reader.readline():
            command = line.decode("utf-8", "replace").rstrip("\r\n")
            verb = command.split(" ", 1)[0].upper()
            if verb in ("EHLO", "HELO"):
                await self.reply("250-parity-fake-smtp" if verb == "EHLO" else "250 parity-fake-smtp")
                if verb == "EHLO":
                    await self.reply("250-AUTH PLAIN LOGIN")
                    await self.reply("250 8BITMIME")
            elif verb == "AUTH":
                parts = command.split()
                if len(parts) == 2 and parts[1].upper() == "LOGIN":
                    await self.reply("334 VXNlcm5hbWU6")
                    await self.reader.readline()
                    await self.reply("334 UGFzc3dvcmQ6")
                    await self.reader.readline()
                await self.reply("235 authenticated")
            elif verb == "MAIL":
                self.sender, self.recipients = command.split(":", 1)[1].strip().split(" ")[0].strip("<>"), []
                await self.reply("250 ok")
            elif verb == "RCPT":
                self.recipients.append(command.split(":", 1)[1].strip().split(" ")[0].strip("<>"))
                await self.reply("250 ok")
            elif verb == "DATA":
                await self.reply("354 end with <CRLF>.<CRLF>")
                lines = []
                while (data := await self.reader.readline()) not in (b".\r\n", b".\n", b""):
                    lines.append(data[1:] if data.startswith(b"..") else data)
                with LOCK:
                    MESSAGES.append(_parse(b"".join(lines), self.sender, self.recipients))
                await self.reply("250 queued")
            elif verb == "RSET":
                self.sender, self.recipients = "", []
                await self.reply("250 ok")
            elif verb == "NOOP":
                await self.reply("250 ok")
            elif verb == "QUIT":
                await self.reply("221 bye")
                break
            else:
                await self.reply("502 not implemented")
        self.writer.close()


class Api(BaseHTTPRequestHandler):
    def _send(self, code: int, body):
        data = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):  # noqa: N802 - http.server API
        if self.path.split("?")[0] == "/messages":
            with LOCK:
                return self._send(200, list(MESSAGES))
        self._send(404, {"error": "not found"})

    def do_POST(self):  # noqa: N802
        if self.path == "/reset":
            with LOCK:
                MESSAGES.clear()
            return self._send(200, {"result": "success"})
        self._send(404, {"error": "not found"})

    def log_message(self, *args):
        pass


async def main(port: int, http_port: int):
    api = ThreadingHTTPServer(("127.0.0.1", http_port), Api)
    threading.Thread(target=api.serve_forever, daemon=True).start()
    server = await asyncio.start_server(lambda r, w: Session(r, w).run(), "0.0.0.0", port)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8025)
    parser.add_argument("--http-port", type=int, default=8095)
    args = parser.parse_args()
    asyncio.run(main(args.port, args.http_port))

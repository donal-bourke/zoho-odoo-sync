"""HTTP receiver for Zoho workflow webhooks.

    POST /zoho/webhook/<entity>      entity: contacts | items | stock
    X-Webhook-Token: <WEBHOOK_TOKEN>  (or ?token=... if the header can't be set)

``stock`` is for Zoho transactions that change stock (inventory adjustments,
shipments, purchase receives, ...). They don't count as an item edit, so the
item webhook never fires for them. Every item_id in the payload (its line items)
is queued as an ``items`` job: the item is re-read and its stock set in Odoo.

Listens on localhost only; nginx terminates HTTPS on the router-forwarded port
and proxies just this path. Zoho does not sign webhooks, so a long random token
authenticates the caller. The body is used only to find the record's Zoho ID:
the worker re-reads the record from the Zoho API, so a forged or stale payload
can at most trigger a harmless re-sync of a real record.

Responses: 202 queued, 400 no usable ID, 401 bad token, 404 unknown path,
413 body too large. GET /healthz answers 200 (not proxied by nginx).
"""

from __future__ import annotations

import hmac
import json
import logging
import re
from collections.abc import Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

from zoho_odoo_sync.webhook.queue import JobQueue

log = logging.getLogger(__name__)

PATH_PREFIX = "/zoho/webhook/"
MAX_BODY = 1_000_000
ZOHO_ID = re.compile(r"^\d{1,30}$")

# webhook entity -> the Zoho ID field in its payload
ID_FIELDS = {"contacts": "contact_id", "items": "item_id"}
# Stock transactions: queued as item jobs, one per distinct item in the payload.
STOCK = "stock"
STOCK_ID_FIELD = "item_id"
MAX_STOCK_ITEMS = 500  # a transaction with more lines than this is refused (400): use `sync items`


def find_id(payload: Any, field: str, depth: int = 3) -> str | None:
    """Find ``field`` at the top level or nested (Zoho wraps records, e.g. {"item": {...}})."""
    if depth < 0:
        return None
    if isinstance(payload, Mapping):
        value = payload.get(field)
        if value is not None and ZOHO_ID.match(str(value).strip()):
            return str(value).strip()
        for v in payload.values():
            if isinstance(v, (Mapping, list)):
                found = find_id(v, field, depth - 1)
                if found:
                    return found
    elif isinstance(payload, list) and len(payload) == 1:
        return find_id(payload[0], field, depth - 1)
    return None


def find_all_ids(payload: Any, field: str, depth: int = 6) -> list[str]:
    """Every distinct valid ``field`` value anywhere in the payload, in order (line items are lists)."""
    found: list[str] = []

    def walk(node: Any, depth: int) -> None:
        if depth < 0:
            return
        if isinstance(node, Mapping):
            value = node.get(field)
            if value is not None and ZOHO_ID.match(str(value).strip()) and str(value).strip() not in found:
                found.append(str(value).strip())
            for v in node.values():
                if isinstance(v, (Mapping, list)):
                    walk(v, depth - 1)
        elif isinstance(node, list):
            for v in node:
                walk(v, depth - 1)

    walk(payload, depth)
    return found


def extract_stock_item_ids(body: bytes, content_type: str, query: Mapping[str, list[str]]) -> list[str]:
    found = find_all_ids(parse_body(body, content_type), STOCK_ID_FIELD)
    return found or find_all_ids({k: v[0] for k, v in query.items()}, STOCK_ID_FIELD)


def payload_shape(body: bytes, content_type: str) -> str:
    """Top-level keys only (never values), to see what Zoho sent when no ID was found."""
    payload = parse_body(body, content_type)
    if isinstance(payload, Mapping):
        return "keys " + ", ".join(sorted(map(str, payload))[:20]) if payload else "empty"
    return type(payload).__name__


def parse_body(body: bytes, content_type: str) -> Any:
    """JSON, or a form whose fields may hold JSON (Zoho's JSONString style)."""
    text = body.decode("utf-8", errors="replace").strip()
    if not text:
        return {}
    if "json" in content_type or text[:1] in "{[":
        try:
            return json.loads(text)
        except ValueError:
            return {}
    form: dict[str, Any] = {}
    for k, values in parse_qs(text, keep_blank_values=True).items():
        v = values[0]
        try:
            form[k] = json.loads(v) if v.strip()[:1] in "{[" else v
        except ValueError:
            form[k] = v
    return form


def extract_zoho_id(entity: str, body: bytes, content_type: str, query: Mapping[str, list[str]]) -> str | None:
    field = ID_FIELDS[entity]
    for source in (parse_body(body, content_type), {k: v[0] for k, v in query.items()}):
        found = find_id(source, field)
        if found:
            return found
    return None


def make_handler(queue: JobQueue, token: str) -> type[BaseHTTPRequestHandler]:
    expected = token.encode()

    class Handler(BaseHTTPRequestHandler):
        server_version = "zoho-odoo-sync"
        sys_version = ""

        def log_message(self, fmt: str, *args: Any) -> None:  # route to logging, never print the query (token)
            log.debug("%s %s", self.address_string(), fmt % args)

        def _reply(self, status: int, message: str) -> None:
            body = json.dumps({"status": status, "message": message}).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if urlsplit(self.path).path == "/healthz":
                self._reply(200, "ok")
            else:
                self._reply(404, "not found")

        def do_POST(self) -> None:
            url = urlsplit(self.path)
            query = parse_qs(url.query)
            entity = url.path[len(PATH_PREFIX):].strip("/") if url.path.startswith(PATH_PREFIX) else ""
            if entity not in ID_FIELDS and entity != STOCK:
                self._reply(404, "not found")
                return

            given = (self.headers.get("X-Webhook-Token") or (query.pop("token", [""])[0])).encode()
            if not hmac.compare_digest(given, expected):
                log.warning("webhook %s rejected: bad or missing token (from %s)", entity, self._client())
                self._reply(401, "unauthorized")
                return

            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                self._reply(413, "payload too large")
                return
            body = self.rfile.read(length) if length > 0 else b""
            content_type = self.headers.get("Content-Type", "")

            if entity == STOCK:
                self._stock(body, content_type, query)
                return

            zoho_id = extract_zoho_id(entity, body, content_type, query)
            if not zoho_id:
                log.warning("webhook %s: no %s in payload (%d bytes, %s)",
                            entity, ID_FIELDS[entity], len(body), payload_shape(body, content_type))
                self._reply(400, f"no {ID_FIELDS[entity]} in payload")
                return
            queue.enqueue(entity, zoho_id)
            log.info("webhook %s %s queued", entity, zoho_id)
            self._reply(202, "queued")

        def _stock(self, body: bytes, content_type: str, query: Mapping[str, list[str]]) -> None:
            item_ids = extract_stock_item_ids(body, content_type, query)
            if not item_ids:
                log.warning("webhook stock: no %s in payload (%d bytes, %s)",
                            STOCK_ID_FIELD, len(body), payload_shape(body, content_type))
                self._reply(400, f"no {STOCK_ID_FIELD} in payload")
                return
            if len(item_ids) > MAX_STOCK_ITEMS:
                log.warning("webhook stock: %d items is over the limit of %d; run `sync items`",
                            len(item_ids), MAX_STOCK_ITEMS)
                self._reply(400, f"more than {MAX_STOCK_ITEMS} items")
                return
            for item_id in item_ids:
                queue.enqueue("items", item_id)
            log.info("webhook stock: %d item(s) queued: %s", len(item_ids), ", ".join(item_ids))
            self._reply(202, f"queued {len(item_ids)} item(s)")

        def _client(self) -> str:
            return self.headers.get("X-Real-IP") or self.client_address[0]

    return Handler


def make_server(queue: JobQueue, token: str, host: str, port: int) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), make_handler(queue, token))
    server.daemon_threads = True
    return server

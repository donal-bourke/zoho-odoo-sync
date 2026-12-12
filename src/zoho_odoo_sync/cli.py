"""Command line: pull from Zoho Inventory and upsert into Odoo.

    python -m zoho_odoo_sync sync contacts --db intelligenz_dev
    python -m zoho_odoo_sync sync items --db intelligenz_dev --dry-run
    python -m zoho_odoo_sync sync all --db intelligenz_dev
    python -m zoho_odoo_sync serve --db intelligenz_dev    # webhook receiver + worker
    python -m zoho_odoo_sync queue [--retry-dead]          # queue state, dead letters

``--db`` must name the database in ODOO_DB: a guard against syncing into the
wrong Odoo by accident. ``--dry-run`` reads Zoho and maps every record
(lookups included) but writes nothing to Odoo.
"""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from zoho_odoo_sync.mapping import Mapping, MappingError, load_mapping
from zoho_odoo_sync.odoo.client import OdooClient
from zoho_odoo_sync.odoo.errors import ConfigError
from zoho_odoo_sync.odoo.lookup import OdooLookupResolver
from zoho_odoo_sync.settings import WebhookSettings, load_settings, load_webhook_settings, load_zoho_settings
from zoho_odoo_sync.sync.partners import sync_contacts
from zoho_odoo_sync.sync.products import sync_items
from zoho_odoo_sync.webhook.queue import JobQueue
from zoho_odoo_sync.webhook.server import PATH_PREFIX, make_server
from zoho_odoo_sync.webhook.worker import Handler, Worker
from zoho_odoo_sync.zoho.client import ZohoInventoryClient

ROOT = Path(__file__).resolve().parents[2]
MAPPINGS = ROOT / "config" / "mappings"

# entity -> (mapping file, Zoho fetcher, sync function)
ENTITIES: dict[str, tuple[str, Callable[[ZohoInventoryClient], Iterable[dict[str, Any]]], Callable[..., Any]]] = {
    "contacts": ("res_partner.yaml", ZohoInventoryClient.iter_contacts, sync_contacts),
    "items": ("product_template.yaml", ZohoInventoryClient.iter_items, sync_items),
}


def dry_run(records: Iterable[dict[str, Any]], mapping: Mapping, resolver: Any, out=sys.stdout) -> int:
    """Map every record and print the Odoo values; return the number that failed to map."""
    failed = total = 0
    for record in records:
        total += 1
        try:
            mapped = mapping.apply(record, resolver)
        except MappingError as exc:
            failed += 1
            print(f"  FAIL {exc}", file=out)
            continue
        vals = {k: v for k, v in mapped.vals.items() if v is not False}
        print(f"  {mapping.source} {mapped.zoho_id} -> {mapping.model}: {vals}", file=out)
        for w in mapped.warnings:
            print(f"    warning: {w}", file=out)
    print(f"{mapping.model}: {total} read, {total - failed} mapped, {failed} failed (dry run, nothing written)", file=out)
    return failed


# entity -> (Zoho detail resource, key in the detail response) for webhook jobs
WEBHOOK_RESOURCES = {"contacts": ("contacts", "contact"), "items": ("items", "item")}


def webhook_handlers() -> dict[str, Handler]:
    return {
        name: Handler(resource, key, load_mapping(MAPPINGS / ENTITIES[name][0]), ENTITIES[name][2])
        for name, (resource, key) in WEBHOOK_RESOURCES.items()
    }


def run_server(odoo_settings: Any, zoho_settings: Any, webhook: WebhookSettings) -> int:
    """Webhook receiver (main thread) + one worker thread sharing the durable queue."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per Zoho/Odoo request is noise
    log = logging.getLogger("zoho_odoo_sync.serve")
    handlers = webhook_handlers()  # load mappings before accepting traffic: bad YAML fails fast
    queue = JobQueue(webhook.queue_path)
    if stuck := queue.recover():
        log.warning("re-queued %d job(s) left running by the previous process", stuck)
    stop = threading.Event()
    with OdooClient(odoo_settings) as odoo, ZohoInventoryClient(zoho_settings) as zoho:
        worker = Worker(queue, zoho=zoho, odoo=odoo, resolver=OdooLookupResolver(odoo), handlers=handlers)
        thread = threading.Thread(target=worker.run_forever, args=(stop,), name="sync-worker", daemon=True)
        thread.start()
        server = make_server(queue, webhook.token, webhook.host, webhook.port)
        signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown).start())
        log.info("listening on http://%s:%d%s<entity> (entities: %s); queue %s",
                 webhook.host, webhook.port, PATH_PREFIX, ", ".join(handlers), webhook.queue_path)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
            stop.set()
            thread.join(timeout=60)  # let a running job finish; an interrupted one is re-queued at start-up
            queue.close()
    log.info("stopped")
    return 0


def show_queue(env_file: str | Path, *, retry_dead: bool = False, out=sys.stdout) -> int:
    path = load_webhook_settings(env_file, root=ROOT, require_token=False).queue_path
    if not Path(path).exists():
        print(f"No webhook queue yet at {path} (the serve command creates it).", file=out)
        return 0
    queue = JobQueue(path)
    try:
        if retry_dead:
            print(f"Re-queued {queue.retry_dead()} dead-letter job(s).", file=out)
        counts = queue.counts()
        print("Webhook queue: " + ", ".join(f"{n} {s}" for s, n in counts.items()), file=out)
        dead = queue.dead()
        if dead:
            print("\nDead-letter jobs (fix in Zoho, then: queue --retry-dead):", file=out)
            for jid, entity, zoho_id, attempts, error in dead:
                print(f"  #{jid} {entity} {zoho_id} after {attempts} attempt(s): {error}", file=out)
        return 1 if dead else 0
    finally:
        queue.close()


def main(argv: list[str] | None = None, *, env_file: str | Path = ROOT / ".env") -> int:
    parser = argparse.ArgumentParser(prog="zoho_odoo_sync", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sync = sub.add_parser("sync", help="sync Zoho Inventory records into Odoo")
    sync.add_argument("entity", choices=[*ENTITIES, "all"])
    sync.add_argument("--db", required=True, help="Odoo database to write to; must equal ODOO_DB")
    sync.add_argument("--dry-run", action="store_true", help="map only; write nothing to Odoo")
    serve = sub.add_parser("serve", help="receive Zoho webhooks and sync each changed record")
    serve.add_argument("--db", required=True, help="Odoo database to write to; must equal ODOO_DB")
    queue = sub.add_parser("queue", help="show the webhook queue and dead-letter jobs")
    queue.add_argument("--retry-dead", action="store_true", help="re-queue every dead-letter job")
    args = parser.parse_args(argv)

    if args.command == "queue":
        return show_queue(env_file, retry_dead=args.retry_dead)

    try:
        odoo_settings = load_settings(env_file)
        zoho_settings = load_zoho_settings(env_file)
        webhook_settings = load_webhook_settings(env_file, root=ROOT) if args.command == "serve" else None
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return 2
    if args.db != odoo_settings.odoo_db:
        print(f"Refusing: --db {args.db!r} does not match ODOO_DB {odoo_settings.odoo_db!r}.", file=sys.stderr)
        return 2

    if webhook_settings is not None:
        return run_server(odoo_settings, zoho_settings, webhook_settings)

    entities = list(ENTITIES) if args.entity == "all" else [args.entity]
    problems = 0
    with OdooClient(odoo_settings) as odoo, ZohoInventoryClient(zoho_settings) as zoho:
        resolver = OdooLookupResolver(odoo)
        for name in entities:
            mapping_file, fetch, run = ENTITIES[name]
            mapping = load_mapping(MAPPINGS / mapping_file)
            records = list(fetch(zoho))  # fetch fully first: a Zoho error aborts before any write
            if args.dry_run:
                problems += dry_run(records, mapping, resolver)
            else:
                report = run(records, client=odoo, mapping=mapping, resolver=resolver)
                print(report.summary(), end="\n\n")
                problems += len(report.failed)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())

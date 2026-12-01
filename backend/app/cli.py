"""Operator commands. There is no customer-facing endpoint for these.

    python -m app.cli domains list [--status STATUS]
    python -m app.cli domains suspend <domain> --reason "complaint rate 0.6%"
    python -m app.cli domains unsuspend <domain> --reason "reviewed, cleared"
    python -m app.cli domains refresh <domain>

Every change is written to the tenant's audit log (actor: none, i.e. the platform).
"""

import argparse
import sys

from sqlalchemy import select

from app.core.db import SessionLocal
from app.models import SendingDomain
from app.services import sending_identity as svc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="group", required=True)
    domains = sub.add_parser("domains").add_subparsers(dest="cmd", required=True)
    ls = domains.add_parser("list")
    ls.add_argument("--status")
    for name in ("suspend", "unsuspend"):
        p = domains.add_parser(name)
        p.add_argument("domain")
        p.add_argument("--reason", required=True)
    domains.add_parser("refresh").add_argument("domain")
    args = parser.parse_args(argv)

    with SessionLocal() as db:
        if args.cmd == "list":
            q = select(SendingDomain).order_by(SendingDomain.domain)
            if args.status:
                q = q.where(SendingDomain.status == args.status)
            for d in db.scalars(q):
                print(f"{d.domain}\t{d.status}\t{d.provider}\tworkspace={d.workspace_id}\tverified_at={d.verified_at}")
            return 0
        d = db.scalar(select(SendingDomain).where(SendingDomain.domain == svc.normalize_domain(args.domain)))
        if not d:
            print(f"No sending domain {args.domain}", file=sys.stderr)
            return 1
        if args.cmd == "refresh":
            svc.refresh_domain(db, d, trigger=True)
        else:
            svc.set_suspended(db, d, args.cmd == "suspend", args.reason)
        db.commit()
        print(f"{d.domain}: {d.status}" + (f" ({d.last_error})" if d.last_error else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

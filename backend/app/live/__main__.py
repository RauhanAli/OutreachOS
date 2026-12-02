import argparse
import sys

from app.live import REGISTRY, write
from app.live import run as run_checks


def _print(results) -> None:
    icons = {"passed": "PASS", "failed": "FAIL", "not_run": "----", "manual": "MANUAL"}
    for r in results:
        print(f"{icons.get(r.status, r.status):<6} {r.provider:<10} {r.check:<34} {r.detail}")


def main(argv=None) -> int:
    import app.live.checks  # noqa: F401 - registers checks

    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "domain":
        p = argparse.ArgumentParser(prog="python -m app.live domain")
        p.add_argument("action", choices=["register", "status", "send", "events", "cross-tenant", "suspend",
                                          "subdomain", "duplicate", "remove"])
        p.add_argument("--provider", required=True, choices=["resend", "ses"])
        p.add_argument("--domain")
        p.add_argument("--to")
        a = p.parse_args(argv[1:])
        from app.live import domains

        if a.action == "events":
            results = domains.events(a.provider)
        else:
            if not a.domain:
                p.error("--domain is required")
            results = domains.cmd(a.action, a.provider, a.domain, a.to)
        _print(results)
        print(f"\nevidence: {write(results, f'domain-{a.provider}-{a.action}')}")
        return 1 if any(r.status == "failed" for r in results) else 0

    p = argparse.ArgumentParser(prog="python -m app.live", description=__import__("app.live").live.__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("providers", nargs="*", help="anthropic apollo resend ses stripe search (default: all)")
    p.add_argument("--spend", action="store_true", help="also run checks that cost money or credits")
    p.add_argument("--list", action="store_true")
    p.add_argument("--no-write", action="store_true")
    a = p.parse_args(argv)
    if a.list:
        for c in REGISTRY:
            print(f"{c.provider:<10} {c.name:<34} {'(spends)' if c.spends else ''}")
        return 0
    results = run_checks(a.providers or None, a.spend)
    _print(results)
    if not a.no_write:
        print(f"\nevidence: {write(results)}")
    return 1 if any(r.status == "failed" for r in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())

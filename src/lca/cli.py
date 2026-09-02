"""Command-line interface.

Exit codes are part of the contract, so this can gate a transaction pipeline:

* ``0`` - PASS, every applicable requirement satisfied
* ``1`` - REVIEW, something needs a human
* ``2`` - BLOCK, a critical requirement failed
* ``3`` - the audit could not be performed (unreadable file, invalid rule pack)

Note that ``2`` is reachable with no API key at all. That is the point.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from lca import __version__
from lca.config import CFG, REPORT_DIR, SAMPLE_DIR, ensure_dirs
from lca.rules.schema import Severity, Verdict

EXIT_PASS, EXIT_REVIEW, EXIT_BLOCK, EXIT_ERROR = 0, 1, 2, 3

_VERDICT_STYLE = {
    "PASS": "bold green",
    "REVIEW": "bold yellow",
    "BLOCK": "bold red",
}
_ROW_STYLE = {
    Verdict.FAIL: "red",
    Verdict.REVIEW: "yellow",
    Verdict.UNKNOWN: "magenta",
    Verdict.PASS: "green",
    Verdict.NOT_APPLICABLE: "dim",
}


def _console() -> Console:
    return Console(highlight=False, soft_wrap=False)


# ------------------------------------------------------------------- audit


def _cmd_audit(args: argparse.Namespace) -> int:
    from lca.audit.runner import audit, estimate_cost

    console = _console()
    ensure_dirs()

    # Carriage-return progress only makes sense on a terminal; piped or
    # redirected it just concatenates every line into one long mess.
    progress = None
    if not args.quiet and console.is_terminal:

        def progress(i: int, total: int, req_id: str) -> None:
            console.print(f"  [dim]reviewing {i}/{total}  {req_id}[/dim]", end="\r")

    report = audit(
        args.contract,
        pack_ids=args.packs,
        offline=args.offline,
        use_cache=not args.no_cache,
        use_ai=not args.no_ai,
        progress=progress,
    )
    if not args.quiet and console.is_terminal:
        console.print(" " * 72, end="\r")

    if args.json_only:
        print(json.dumps(report.to_dict(), indent=2, default=str))
    else:
        _render(console, report, args)

    stem = Path(args.contract).stem
    out_dir = Path(args.out or REPORT_DIR)
    json_path = report.save_json(out_dir / f"{stem}_audit.json")
    md_path = report.save_markdown(out_dir / f"{stem}_audit.md")
    if not args.json_only:
        console.print(f"\nReport written to [cyan]{md_path}[/cyan] and [cyan]{json_path}[/cyan]")
        cost = estimate_cost(report)
        if cost.get("estimated_usd"):
            console.print(
                f"Semantic review used {cost.get('input_tokens', 0):,} input + "
                f"{cost.get('cache_read_input_tokens', 0):,} cached + "
                f"{cost.get('output_tokens', 0):,} output tokens "
                f"(~${cost['estimated_usd']:.4f} at list price)"
            )

    return {"PASS": EXIT_PASS, "REVIEW": EXIT_REVIEW, "BLOCK": EXIT_BLOCK}[report.verdict]


def _render(console: Console, report, args: argparse.Namespace) -> None:
    style = _VERDICT_STYLE[report.verdict]
    d = report.document
    console.print()
    console.print(
        Panel(
            f"[{style}]{report.verdict}[/{style}]  {report.verdict_reason}",
            title=f"{d['name']} - {d['pages']} page(s), {d['characters']:,} chars",
            border_style=style.split()[-1],
        )
    )

    for notice in report.degraded:
        console.print(f"[yellow]![/yellow] {notice}")
    if report.degraded:
        console.print()

    if report.deterministic_only_critical:
        ids = ", ".join(f.requirement.id for f in report.deterministic_only_critical)
        console.print(
            f"[yellow]![/yellow] {len(report.deterministic_only_critical)} critical "
            f"requirement(s) passed on deterministic evidence alone: {ids}\n"
        )

    table = Table(show_header=True, header_style="bold", box=None, pad_edge=False)
    table.add_column("", width=8)
    table.add_column("Requirement", width=22)
    table.add_column("Sev", width=9)
    table.add_column("Finding", overflow="fold")

    shown = 0
    for f in report.sorted_findings():
        if not args.all and f.verdict in (Verdict.PASS, Verdict.NOT_APPLICABLE):
            continue
        marker = "ESCALATED" if f.escalated_by_ai else f.verdict.value.upper()
        detail = f.rationale if args.verbose else _short(f)
        table.add_row(
            f"[{_ROW_STYLE[f.verdict]}]{f.verdict.value.upper()}[/]",
            f.requirement.id,
            f.severity.value,
            detail,
            style=None if f.verdict is not Verdict.PASS else "dim",
        )
        shown += 1
        if marker == "ESCALATED":
            table.add_row("", "", "", "[yellow]^ escalated by the model[/yellow]")

    if shown:
        console.print(table)
    else:
        console.print("[green]Every applicable requirement passed.[/green]")

    counts = report.counts()
    summary = Table(show_header=True, header_style="bold", box=None, pad_edge=False)
    summary.add_column("Severity")
    for col in ("Fail", "Review", "Unknown", "Pass", "N/A", "Total"):
        summary.add_column(col, justify="right")
    for severity in Severity:
        c = counts[severity.value]
        summary.add_row(
            severity.value.title(),
            str(c["fail"]),
            str(c["review"]),
            str(c["unknown"]),
            str(c["pass"]),
            str(c["not_applicable"]),
            str(c["total"]),
        )
    console.print()
    console.print(summary)


def _short(f) -> str:
    if f.missing_elements:
        return f.missing_elements[0][:150]
    if f.concerns:
        return f"concern: {f.concerns[0][:140]}"
    return f.rationale[:150]


# ------------------------------------------------------------------- packs


def _cmd_packs(args: argparse.Namespace) -> int:
    from lca.rules.loader import available_packs, load_pack

    console = _console()
    table = Table(show_header=True, header_style="bold", box=None)
    for col, justify in (
        ("Pack", "left"),
        ("Version", "left"),
        ("Jurisdiction", "left"),
        ("Reqs", "right"),
        ("Critical", "right"),
        ("SHA-256", "left"),
    ):
        table.add_column(col, justify=justify)
    for path in available_packs():
        loaded = load_pack(path)
        p = loaded.provenance()
        table.add_row(
            f"{p['id']}",
            str(p["version"]),
            str(p["jurisdiction"]),
            str(p["requirements"]),
            str(p["critical_requirements"]),
            str(p["checksum_sha256"])[:16] + "...",
        )
    console.print(table)
    console.print(
        "\n[dim]Rule packs are illustrative and must be reviewed by counsel for the "
        "relevant jurisdiction before production use.[/dim]"
    )
    return EXIT_PASS


def _cmd_explain(args: argparse.Namespace) -> int:
    from lca.rules.loader import load_packs, merge_packs

    console = _console()
    requirements, _ = merge_packs(load_packs(args.packs))
    matches = [r for r in requirements if r.id.upper() == args.requirement_id.upper()]
    if not matches:
        console.print(f"[red]No requirement with id {args.requirement_id!r}.[/red]")
        console.print("Known ids: " + ", ".join(r.id for r in requirements))
        return EXIT_ERROR

    r = matches[0]
    console.print(Panel(f"[bold]{r.id}[/bold]  {r.title}", border_style="cyan"))
    console.print(f"severity   : {r.severity.value}")
    console.print(f"citation   : {r.citation or '-'}")
    if r.rationale:
        console.print(f"rationale  : {r.rationale.strip()}")
    if r.remediation:
        console.print(f"remediation: {r.remediation.strip()}")
    console.print(f"combine    : {r.combine} of {len(r.required_checks)} required check(s)")
    if r.applies_when:
        console.print("\napplicability gates (fail-open on unreadable facts):")
        for g in r.applies_when:
            console.print(f"  - {g.field} {g.op} {g.value!r}")
    console.print("\ndeterministic checks:")
    for c in r.checks:
        flag = "" if c.required else "  [dim](corroborating only)[/dim]"
        console.print(f"  [bold]{c.id}[/bold] ({c.type}){flag}")
        if c.description:
            console.print(f"      {c.description.strip()}")
    console.print(f"\nsemantic review: {'enabled' if r.ai_review.enabled else 'disabled'}")
    if r.ai_review.question:
        console.print(f"  question: {' '.join(r.ai_review.question.split())}")
    return EXIT_PASS


def _cmd_policy(args: argparse.Namespace) -> int:
    """Print the merge policy. The safety argument, made legible."""
    console = _console()
    console.print(
        Panel("Merge policy: what the model is and is not allowed to do", border_style="cyan")
    )
    table = Table(show_header=True, header_style="bold", box=None)
    table.add_column("Deterministic")
    table.add_column("Model")
    table.add_column("Critical")
    table.add_column("Major")
    table.add_column("Advisory")
    rows = [
        ("PASS", "satisfied", "PASS", "PASS", "PASS"),
        ("PASS", "not satisfied", "REVIEW", "REVIEW", "REVIEW"),
        ("PASS", "concerns only", "REVIEW", "PASS", "PASS"),
        ("PASS", "unavailable", "PASS*", "PASS*", "PASS*"),
        ("FAIL", "satisfied", "[bold red]FAIL[/bold red]", "REVIEW", "PASS"),
        ("FAIL", "not satisfied", "FAIL", "FAIL", "FAIL"),
        ("FAIL", "unavailable", "FAIL", "FAIL", "FAIL"),
    ]
    for row in rows:
        table.add_row(*row)
    console.print(table)
    console.print(
        "\n[bold]The model may escalate a concern. It may never clear a deterministic\n"
        "failure on a critical requirement.[/bold]\n"
    )
    console.print("* the run is marked degraded at the report level.\n")
    console.print("current settings:")
    console.print(
        f"  deterministic authoritative for : {', '.join(CFG.policy.deterministic_authoritative)}"
    )
    console.print(f"  model may clear                 : {', '.join(CFG.policy.ai_may_clear)}")
    console.print(f"  verify model evidence verbatim  : {CFG.policy.verify_ai_evidence}")
    console.print(f"  min confidence to clear         : {CFG.policy.min_ai_confidence_to_clear}")
    console.print(
        f"  require AI confirm for critical : {CFG.policy.require_ai_confirmation_for_critical}"
    )
    return EXIT_PASS


def _cmd_samples(args: argparse.Namespace) -> int:
    from lca.sampledata import SEEDED_DEFECTS, write_samples

    console = _console()
    written = write_samples(args.out or SAMPLE_DIR)
    for path in written.values():
        console.print(f"wrote [cyan]{path}[/cyan]")
    console.print(f"\n{len(SEEDED_DEFECTS)} defects are seeded in the defective sample:")
    for d in SEEDED_DEFECTS:
        console.print(f"  [bold]{d.requirement_id:22s}[/bold] {d.description}")
    return EXIT_PASS


def _cmd_doctor(args: argparse.Namespace) -> int:
    """Report what is and is not available, before anyone runs a real audit."""
    from lca.ai.client import probe_credentials
    from lca.rules.loader import available_packs

    console = _console()
    creds = probe_credentials()
    console.print(Panel("Environment check", border_style="cyan"))
    console.print(f"lca version        : {__version__}")
    console.print(f"model              : {CFG.model.model} (effort {CFG.model.effort})")
    console.print(f"rule packs found   : {len(available_packs())}")
    if creds.available:
        console.print(f"[green]credentials      : available via {creds.source}[/green]")
        console.print("semantic review    : [green]will run[/green]")
    else:
        console.print(f"[yellow]credentials      : none ({creds.source})[/yellow]")
        console.print("semantic review    : [yellow]will be skipped[/yellow]")
        console.print(f"\n{creds.detail}")
        console.print(
            "\n[bold]The deterministic layer still runs, and can still return BLOCK.[/bold]"
        )
    return EXIT_PASS


# ------------------------------------------------------------------ parser


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lca",
        description="Audit real-estate sales agreements for missing legally required "
        "clauses, signatures and tax disclosures.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "exit codes: 0 pass, 1 needs review, 2 critical failure, 3 could not audit\n\n"
            "first run:\n"
            "  lca samples          # write two sample agreements\n"
            "  lca doctor           # what will and will not run here\n"
            "  lca audit samples/defective_agreement.txt\n"
        ),
    )
    parser.add_argument("--version", action="version", version=f"lca {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("audit", help="audit a contract")
    p.add_argument("contract", help="path to a .pdf, .docx or .txt agreement")
    p.add_argument("--packs", nargs="*", default=None, help="rule packs to apply (default: all)")
    p.add_argument(
        "--offline", action="store_true", help="skip semantic review even if credentials exist"
    )
    p.add_argument("--no-ai", action="store_true", help="alias for --offline")
    p.add_argument("--no-cache", action="store_true", help="ignore the review cache")
    p.add_argument("-a", "--all", action="store_true", help="show passing requirements too")
    p.add_argument("-v", "--verbose", action="store_true", help="show full rationales")
    p.add_argument("-q", "--quiet", action="store_true", help="suppress progress output")
    p.add_argument("--json-only", action="store_true", help="print JSON to stdout only")
    p.add_argument("--out", default=None, help="directory for the written reports")
    p.set_defaults(func=_cmd_audit)

    p = sub.add_parser("packs", help="list rule packs")
    p.set_defaults(func=_cmd_packs)

    p = sub.add_parser("explain", help="show how one requirement is checked")
    p.add_argument("requirement_id")
    p.add_argument("--packs", nargs="*", default=None)
    p.set_defaults(func=_cmd_explain)

    p = sub.add_parser("policy", help="print the deterministic/AI merge policy")
    p.set_defaults(func=_cmd_policy)

    p = sub.add_parser("samples", help="write the sample agreements")
    p.add_argument("--out", default=None)
    p.set_defaults(func=_cmd_samples)

    p = sub.add_parser("doctor", help="check the environment")
    p.set_defaults(func=_cmd_doctor)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return EXIT_ERROR
    except Exception as exc:  # noqa: BLE001 - the CLI reports, it does not traceback
        from lca.ingest.loaders import EmptyDocument, UnsupportedDocument
        from lca.rules.loader import RulePackError

        expected = (
            FileNotFoundError,
            UnsupportedDocument,
            EmptyDocument,
            RulePackError,
            ValueError,
        )
        if isinstance(exc, expected):
            print(f"error: {exc}", file=sys.stderr)
            return EXIT_ERROR
        raise


if __name__ == "__main__":
    raise SystemExit(main())

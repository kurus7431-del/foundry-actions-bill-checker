#!/usr/bin/env python3
"""Reconcile GitHub Actions usage from a local Detailed Usage CSV."""

import argparse
import csv
import json
import os
import re
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from pathlib import Path


SCOPE = "github-actions-usage"
DETAILED_FIELDS = {
    "date", "product", "sku", "net_amount", "username", "organization",
    "repository", "workflow_path", "cost_center_name",
}
STATEMENT_FIELDS = {"start", "end", "currency", "scope", "net_amount"}
ACTION_PRODUCTS = {"actions", "github actions"}
USAGE_GROUP_FIELDS = ("organization", "repository", "workflow_path", "cost_center_name", "username", "user_id")


class InputError(ValueError):
    """An input problem that can be described without exposing billing data."""


@dataclass(frozen=True)
class UsageRow:
    line: int
    day: date
    organization: str
    repository: str
    workflow_path: str
    cost_center_name: str
    sku: str
    net_amount: Decimal


def parse_date(value, label):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise InputError(f"{label} must be a valid date in YYYY-MM-DD format.")


def parse_currency(value, label):
    if isinstance(value, str) and re.fullmatch(r"[A-Z]{3}", value):
        return value
    raise InputError(f"{label} must be a three-letter uppercase currency code.")


def parse_amount(value, label):
    pattern = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,4})?"
    if isinstance(value, str) and len(value) <= 1024 and re.fullmatch(pattern, value):
        amount = Decimal(value)
        # Bound formatting and addition even if an untrusted CSV uses exponential notation.
        if abs(amount.as_tuple().exponent) <= 1000 and abs(amount.adjusted()) <= 1000:
            return amount
    raise InputError(f"{label} must be a finite decimal within the supported range, without a currency symbol or separators.")


def amount_text(amount):
    if not amount:
        return "0"
    fixed = format(amount, "f")
    return fixed.rstrip("0").rstrip(".") if "." in fixed else fixed


def read_usage(path, start, end, currency):
    rows = []
    seen_groups = set()
    counts = {"selected": 0, "other_product": 0, "outside_period": 0}
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, strict=True)
        header = [name.strip() for name in next(reader, [])]
        if any(not name for name in header) or len(set(header)) != len(header):
            raise InputError("CSV headers must be nonempty and unique.")
        missing = DETAILED_FIELDS.difference(header)
        if missing:
            raise InputError("Detailed Usage CSV is missing required columns: " + ", ".join(sorted(missing)) + ".")

        while True:
            line = reader.line_num + 1
            fields = next(reader, None)
            if fields is None:
                break
            if not fields:
                continue
            if len(fields) != len(header):
                raise InputError(f"CSV line {line} has a different number of fields than the header.")
            values = dict(zip(header, fields))
            day = parse_date(values["date"].strip(), f"CSV line {line} date")
            product = values["product"].strip().casefold()
            if not product:
                raise InputError(f"CSV line {line} is missing product.")
            amount = parse_amount(values["net_amount"].strip(), f"CSV line {line} net_amount")
            if product not in ACTION_PRODUCTS:
                counts["other_product"] += 1
                continue
            if not start <= day <= end:
                counts["outside_period"] += 1
                continue
            if "currency" in values and parse_currency(values["currency"].strip(), f"CSV line {line} currency") != currency:
                raise InputError(f"CSV line {line} currency does not match the requested currency.")
            sku = values["sku"].strip()
            if not sku:
                raise InputError(f"CSV line {line} is missing sku.")
            group = (day, sku, *(values.get(name, "").strip() for name in USAGE_GROUP_FIELDS))
            if group in seen_groups:
                raise InputError(f"CSV line {line} repeats a billing group. Use one original Detailed Usage export.")
            seen_groups.add(group)
            rows.append(UsageRow(
                line, day, values["organization"], values["repository"], values["workflow_path"],
                values["cost_center_name"], sku, amount,
            ))
    counts["selected"] = len(rows)
    return rows, counts


def unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise InputError("Statement JSON keys must be unique.")
    return result


def read_statement(path, start, end, currency):
    with path.open(encoding="utf-8-sig") as handle:
        statement = json.load(handle, object_pairs_hook=unique_keys)
    if not isinstance(statement, dict) or statement.keys() != STATEMENT_FIELDS:
        raise InputError("Statement JSON must contain start, end, currency, scope, and net_amount.")
    statement_start = parse_date(statement["start"], "Statement start")
    statement_end = parse_date(statement["end"], "Statement end")
    if (statement_start, statement_end) != (start, end):
        raise InputError("The statement dates must exactly match the requested period.")
    if parse_currency(statement["currency"], "Statement currency") != currency:
        raise InputError("The statement currency must match the requested currency.")
    if statement["scope"] != SCOPE:
        raise InputError(f"Statement scope must be {SCOPE}.")
    return parse_amount(statement["net_amount"], "Statement net_amount")


def build_report(rows, counts, start, end, currency, statement_amount, include_details):
    amounts = [row.net_amount for row in rows]
    if statement_amount is not None:
        amounts.append(statement_amount)
    largest_place = max((amount.adjusted() for amount in amounts), default=0)
    smallest_place = min((amount.as_tuple().exponent for amount in amounts), default=0)
    # Include the entire aligned decimal range and room for a carry per added value.
    with localcontext() as context:
        context.prec = largest_place - smallest_place + len(str(len(amounts))) + 2
        usage_amount = sum((row.net_amount for row in rows), Decimal(0))
        difference = None
        if statement_amount is None:
            comparison = "not_compared"
        elif not rows:
            comparison = "insufficient_data"
        else:
            difference = statement_amount - usage_amount
            comparison = "unmatched" if difference else "matched"
        report = {
            "start": start.isoformat(), "end": end.isoformat(), "currency": currency,
            "scope": SCOPE, "rows": counts, "usage_net_amount": amount_text(usage_amount),
            "statement_net_amount": None if statement_amount is None else amount_text(statement_amount),
            "unmatched_delta": None if difference is None else amount_text(difference),
            "comparison": comparison,
        }
        if include_details:
            totals = defaultdict(Decimal)
            report["source_rows"] = []
            for row in rows:
                key = (row.organization, row.repository, row.workflow_path, row.cost_center_name, row.sku)
                totals[key] += row.net_amount
                report["source_rows"].append({
                    "line": row.line, "date": row.day.isoformat(), "organization": row.organization,
                    "repository": row.repository, "workflow_path": row.workflow_path,
                    "cost_center_name": row.cost_center_name, "sku": row.sku,
                    "net_amount": amount_text(row.net_amount),
                })
            report["grouped_totals"] = [
                {
                    "organization": organization, "repository": repository, "workflow_path": workflow,
                    "cost_center_name": cost_center, "sku": sku, "net_amount": amount_text(amount),
                }
                for (organization, repository, workflow, cost_center, sku), amount in sorted(totals.items())
            ]
    return report


def print_report(report, quiet):
    comparison = report["comparison"].replace("_", " ")
    if quiet:
        print(f"Foundry billing check completed. Statement comparison: {comparison}.")
        return
    counts = report["rows"]
    print(f"UTC usage period: {report['start']} through {report['end']}")
    print(f"GitHub Actions rows included: {counts['selected']}")
    print(f"Rows skipped: {counts['other_product']} other products, {counts['outside_period']} Actions outside the period")
    print(f"GitHub Actions usage: {report['usage_net_amount']} {report['currency']}")
    if report["statement_net_amount"] is not None:
        print(f"Supplied statement total: {report['statement_net_amount']} {report['currency']}")
    print(f"Statement comparison: {comparison}")
    if report["unmatched_delta"] is not None:
        print(f"Statement less selected usage: {report['unmatched_delta']} {report['currency']}")


def open_private(path, flags):
    return os.open(path, flags, 0o600)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv_path", type=Path, help="GitHub Detailed Usage CSV")
    parser.add_argument("--start", required=True, help="First included UTC date (YYYY-MM-DD)")
    parser.add_argument("--end", required=True, help="Last included UTC date (YYYY-MM-DD)")
    parser.add_argument("--currency", required=True, help="Currency of the input report (e.g. USD)")
    parser.add_argument("--statement-json", type=Path, help="Optional same-scope statement metadata and total")
    parser.add_argument("--details-json", type=Path, help="Create a new private report with input row references")
    parser.add_argument("--quiet", action="store_true", help="Print comparison status only")
    args = parser.parse_args(argv)
    try:
        start = parse_date(args.start, "Start")
        end = parse_date(args.end, "End")
        if start > end:
            raise InputError("Start must be on or before end.")
        if (end - start).days >= 31:
            raise InputError("One Detailed Usage CSV supports at most 31 included dates.")
        currency = parse_currency(args.currency, "Currency")
        statement = read_statement(args.statement_json, start, end, currency) if args.statement_json else None
        rows, counts = read_usage(args.csv_path, start, end, currency)
        report = build_report(rows, counts, start, end, currency, statement, bool(args.details_json))
        if args.details_json:
            with open(args.details_json, "x", encoding="utf-8", newline="\n", opener=open_private) as handle:
                json.dump(report, handle, indent=2)
                handle.write("\n")
    except InputError as error:
        print(f"Foundry billing check failed. {error}", file=sys.stderr)
        return 2
    except (csv.Error, UnicodeError):
        print("Foundry billing check failed. Use a well-formed UTF-8 CSV and UTF-8 statement JSON.", file=sys.stderr)
        return 2
    except json.JSONDecodeError:
        print("Foundry billing check failed. Statement is not valid JSON.", file=sys.stderr)
        return 2
    except OSError:
        print("Foundry billing check failed. Check input access and choose a new details file if requested.", file=sys.stderr)
        return 2
    print_report(report, args.quiet)
    return 0


if __name__ == "__main__":
    sys.exit(main())

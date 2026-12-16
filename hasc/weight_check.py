"""Weight check of one roll row (decision 013 part 2, spec r5 slice 1): a pure computation, no database.

A roll whose net weight (`Sau trừ bì`) is far from its target is over the limit. The target is the matching KHSX plan
lines' kg per metre (KL/cuộn / metres per roll) x the roll's own Dài (v2.1.4, W1). A deterministic shadow target (the
same rate, else a formula row) is computed beside it and read by nothing yet (W1s, K7). Everything a decision reads sits
in one input record (K13); `compute` reads only that record and `fingerprint` hashes it, so the same record always
gives the same result and a recheck with an unchanged fingerprint writes nothing. `hasc.weight_runner` gathers the record and stores the result.

Statuses: `ok`, `over_limit` (slice 1 has no second read, so never `ng`), `no_rule` (reason `plan_conflict`, `no_plan`,
`plan_no_metres` or `machine_not_checked`) and `incomplete` (reason: the field, `length_ditto` or `no_photo_time`).
"""
import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from fractions import Fraction
from statistics import median

CHECK_VERSION = 2  # v2.1.4: the target is kg per metre x Dài; a version 1 fingerprint never matches a new check
AGREE = Decimal("1.01")  # kg-per-metre candidates agree when max / min <= 1.01 (W1)
DEFAULT_TOLERANCE = {"pct": "5", "floor_kg": "1", "source": "default"}  # Q4; overrides are slice 3 or later
BLOCKING_FLAGS = ("unreadable", "doubt", "disputed")
INPUT_FIELDS = ("customer", "thickness_mic", "width_mm", "length_mm", "net_kg")  # the order problems are named in
NUMBER = re.compile(r"\s*([0-9]+(?:[.,][0-9]+)?)\s*")
DITTO = Decimal(11)  # a ditto mark the reader took for a number (C2)
NO_PHOTO_TIME = "no_photo_time"
MACHINE_NOT_CHECKED = "machine_not_checked"
UNCHECKED_MACHINE = "maychia"  # Máy Chia receives and stores rolls; its rolls are never weighed against a plan


def parse_positive(text):
    """One positive number written with a comma or a dot, or None."""
    found = NUMBER.fullmatch(text) if isinstance(text, str) else None
    value = Decimal(found[1].replace(",", ".")) if found else None
    return value if value is not None and value > 0 else None


def fold(text):
    """Case and accent folded, for matching a product word or a customer."""
    text = unicodedata.normalize("NFD", (text or "").replace("đ", "d").replace("Đ", "D"))
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).casefold().split())


def plan_key(cells):
    """(customer, thickness, width) as the plan lookup takes them, or None when any is not usable. `cells` maps
    a field to {"value", "flag"} as Hồ sơ shows it."""
    customer = (cells["customer"].get("value") or "").strip()
    thickness, width = (parse_positive(cells[f].get("value")) for f in ("thickness_mic", "width_mm"))
    if not customer or thickness is None or width is None:
        return None
    return customer, float(thickness), float(width)


def is_unchecked_machine(machine):
    return fold(machine).replace(" ", "") == UNCHECKED_MACHINE


def build_record(*, cells, film_type, machine, prev_length, photo, customer_canon, plan, formula,
                 tolerance=DEFAULT_TOLERANCE):
    """K13: every input of the decision in one JSON-able record. `cells` are the five input fields as displayed
    (carry-down included); `prev_length` the row above's Dài text, kept only when this row's Dài is the ditto
    artefact 11; `photo` is {"id", "time" (ISO UTC), "problem"}; `plan` is {"file_id", "lines": [{id, version, sheet,
    row, kl, metres, code}]} or None; `formula` the chosen row's numbers or None. `kg_per_m` is the plan rate the
    live target uses (a string), kept in the record so a change of it is a new fingerprint; None when no rate is
    usable."""
    length = (cells["length_mm"].get("value") or "").strip()
    return {
        "v": CHECK_VERSION,
        "cells": {f: [(cells[f].get("value") or "").strip() or None, cells[f].get("flag") or "none"]
                  for f in INPUT_FIELDS},
        "prev_length": prev_length if parse_positive(length) == DITTO else None,
        "film_type": (film_type or "").strip(), "machine": (machine or "").strip(),
        "customer_canon": customer_canon,
        "photo": photo, "plan": plan, "kg_per_m": _rate_text(plan), "formula": formula, "tolerance": tolerance,
    }


def fingerprint(record):
    return hashlib.sha256(json.dumps(record, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def pick_formula(formulas, film_type, customer_canon, machine, at):
    """W2: the most specific active row whose match fits the roll (more match fields, then lower priority, then
    lower id). A row is an object with the weight_formulas columns. None when no row fits."""
    word, customer, code = fold(film_type), fold(customer_canon), fold(machine)

    def fits(row):
        if not row["active"] or (row["effective_from"] and _utc(row["effective_from"]) > at):
            return False
        return ((not row["match_product"] or fold(row["match_product"]) in word)
                and (not row["match_customer"] or fold(row["match_customer"]) == customer)
                and (not row["match_machine"] or code in {fold(m) for m in row["match_machine"].split(",")}))

    def specificity(row):
        return sum(bool(row[f]) for f in ("match_product", "match_customer", "match_machine"))

    fitting = [row for row in formulas if fits(row)]
    if not fitting:
        return None
    row = min(fitting, key=lambda r: (-specificity(r), r["priority"], r["id"]))
    return {"id": row["id"], "version": row["version"], "shape": row["shape"], "density": repr(row["density"]),
            "minus_one": int(row["minus_one"]), "multiplier": repr(row["multiplier"]),
            "tolerance_pct": None if row["tolerance_pct"] is None else repr(row["tolerance_pct"])}


def _utc(text):
    when = datetime.fromisoformat(text)
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


@dataclass(frozen=True)
class Result:
    status: str
    reason: str | None = None
    target: Decimal | None = None
    source: str | None = None
    diff_kg: Decimal | None = None
    diff_pct: Decimal | None = None
    plan_file_id: int | None = None
    line_ids: tuple = ()
    codes: tuple = ()
    shadow_status: str = "no_rule"
    shadow_reason: str | None = None
    shadow_target: Decimal | None = None
    shadow_source: str | None = None


def judge(net, target, pct, floor):
    """W5: over the limit when |net - target| > max(floor, pct % x target), unrounded, the limit itself is ok."""
    diff = net - target
    over = abs(diff) > max(floor, pct / 100 * target)
    return ("over_limit" if over else "ok"), diff, diff / target * 100


def input_problem(record):
    """C2, K15: the first input that stops a check, as an `incomplete` reason, or None."""
    for field in INPUT_FIELDS:
        value, flag = record["cells"][field]
        if flag in BLOCKING_FLAGS or not value or (field != "customer" and parse_positive(value) is None):
            return field
    if parse_positive(record["cells"]["length_mm"][0]) == DITTO and record["prev_length"] is not None:
        above = parse_positive(record["prev_length"])
        if above is not None and above != DITTO:
            return "length_ditto"
    return record["photo"]["problem"] or (NO_PHOTO_TIME if record["photo"]["time"] is None else None)


def compute(record):
    if is_unchecked_machine(record["machine"]):
        return Result("no_rule", MACHINE_NOT_CHECKED, shadow_reason=MACHINE_NOT_CHECKED)
    problem = input_problem(record)
    if problem:
        return Result("incomplete", problem, shadow_status="incomplete")
    net, length = (parse_positive(record["cells"][f][0]) for f in ("net_kg", "length_mm"))
    tolerance = record["tolerance"]
    pct, floor = Decimal(tolerance["pct"]), Decimal(tolerance["floor_kg"])
    live = _live(record["plan"], net, length, pct, floor)
    try:
        shadow = _shadow(record, net, length, pct, floor)
    except Exception as error:  # K7: the live result is still written
        shadow = {"shadow_status": "error", "shadow_reason": type(error).__name__}
    return Result(**live, **shadow)


def _plan_rates(plan):
    """W1: (the plan lines with a KL/cuộn, [(kg per metre, line)] of those that also have metres per roll)."""
    usable = [line for line in (plan or {}).get("lines") or [] if line["kl"] and line["kl"] > 0]
    rates = [(Fraction(Decimal(repr(line["kl"]))) / Fraction(Decimal(repr(line["metres"]))), line)
             for line in usable if line["metres"] and line["metres"] > 0]
    return usable, rates


def _agreed_rate(rates):
    """The median kg per metre (an exact Fraction) when every rate is within 1% of the others, else None. Exact, so a
    ratio of exactly 1.01 agrees however many digits the rates have (v2.1.4 F02)."""
    values = [rate for rate, _ in rates]
    return median(values) if values and max(values) <= min(values) * Fraction(AGREE) else None


def _decimal(value):
    """An exact Fraction as a Decimal (28 digits, for display and storage); anything else as it is."""
    return Decimal(value.numerator) / Decimal(value.denominator) if isinstance(value, Fraction) else value


def _rate_text(plan):
    rate = _agreed_rate(_plan_rates(plan)[1])
    return None if rate is None else str(_decimal(rate))


def _live(plan, net, length, pct, floor):
    """W1, K5 (v2.1.4): the median kg per metre of the plan lines of the chosen file that agree within 1%, times the
    roll's own Dài. A line without metres gives no rate and is left out; none with metres is `plan_no_metres`."""
    file_id = (plan or {}).get("file_id")
    usable, rates = _plan_rates(plan)
    if not usable:
        return {"status": "no_rule", "reason": "no_plan", "plan_file_id": file_id}
    used = [line for _, line in rates] or usable
    ids = tuple(line["id"] for line in used)
    codes = tuple(dict.fromkeys(line["code"] for line in used if line.get("code")))
    common = {"plan_file_id": file_id, "line_ids": ids, "codes": codes}
    if not rates:
        return {"status": "no_rule", "reason": "plan_no_metres", **common}
    kg_per_m = _agreed_rate(rates)
    if kg_per_m is None:
        return {"status": "no_rule", "reason": "plan_conflict", **common}
    target = kg_per_m * Fraction(length)  # exact: 30 kg / 1066 m x 1066 m is 30, not 30.00000000000000000000000001
    status, diff, diff_pct = judge(Fraction(net), target, Fraction(pct), Fraction(floor))
    return {"status": status, "target": _decimal(target), "source": "plan:" + ",".join(map(str, ids)),
            "diff_kg": _decimal(diff), "diff_pct": _decimal(diff_pct), **common}


def _shadow(record, net, length, pct, floor):
    """W1s: (1) plan kg per metre x the roll's Dài, (2) else the formula row, (3) else none."""
    rates = [(Decimal(repr(line["kl"])) / Decimal(repr(line["metres"])), line["id"])
             for line in ((record["plan"] or {}).get("lines") or [])
             if line["kl"] and line["kl"] > 0 and line["metres"] and line["metres"] > 0]
    if rates and max(r for r, _ in rates) / min(r for r, _ in rates) <= AGREE:
        target = median(r for r, _ in rates) * length
        source = "plan_rate:" + ",".join(str(i) for _, i in rates)
    elif (row := record["formula"]) is not None:
        if row["shape"] == "bag":  # needs Hông, which form A does not carry
            return {"shadow_status": "no_rule", "shadow_reason": "bag_needs_hong"}
        flat = ((parse_positive(record["cells"]["thickness_mic"][0]) - row["minus_one"])
                * parse_positive(record["cells"]["width_mm"][0]) * Decimal(row["density"]) * length
                * Decimal("1e-6") * Decimal(row["multiplier"]))
        target = flat * 2 if row["shape"] == "tube" else flat
        source = f"formula:{row['id']}"
        pct = Decimal(row["tolerance_pct"]) if row["tolerance_pct"] is not None else pct
    else:
        return {"shadow_status": "no_rule", "shadow_reason": "no_target"}
    if target <= 0:
        return {"shadow_status": "no_rule", "shadow_reason": "no_target"}
    status = judge(net, target, pct, floor)[0]
    return {"shadow_status": status, "shadow_target": target, "shadow_source": source}

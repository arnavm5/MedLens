from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from services.analysis import metric_readings
from services.clinical_rules import ClinicalRules
from services.FHIR_client import PatientRecord

MAX_TRACKED_MEDICATIONS = 5

DUE_SOON_DAYS = 30
BASELINE_LOOKBACK_DAYS = 365

MONITORING_COLUMNS = [
    "medication",
    "ingredient",
    "drug_class",
    "metric",
    "status",
    "start",
    "last_check",
    "last_value",
    "last_status",
    "next_due",
    "checks_since_start",
    "unit",
    "note",
    "source",
]
INTERACTION_COLUMNS = [
    "medication_a",
    "medication_b",
    "drug_a",
    "drug_b",
    "severity",
    "effect",
    "recommendation",
    "source",
]
CONCURRENT_COLUMNS = [
    "kind",
    "medications",
    "ingredients",
    "drug_class",
    "metric",
    "direction",
]
LAB_WARNING_COLUMNS = [
    "metric",
    "value",
    "unit",
    "date",
    "status",
    "role",
    "medications",
    "source",
]

MONITORING_ORDER = {"overdue": 0, "never_checked": 1, "due_soon": 2, "up_to_date": 3}
SEVERITY_ORDER = {"major": 0, "moderate": 1, "minor": 2}


@dataclass
class SafetyReport:
    tracked: pd.DataFrame
    untracked: list[str]
    monitoring: pd.DataFrame
    interactions: pd.DataFrame
    concurrent: pd.DataFrame
    lab_warnings: pd.DataFrame
    as_of: pd.Timestamp


def tracked_medications(
    record: PatientRecord, rules: ClinicalRules
) -> tuple[pd.DataFrame, list[str]]:
    active = record.medication_periods[record.medication_periods["active"]]

    rows = []
    for _, period in active.iterrows():
        for _, match in rules.match_medication(period["name"]).iterrows():
            rows.append(
                {
                    **period,
                    "ingredient": match["ingredient"],
                    "drug_class": match["drug_class"],
                    "condition": match["condition"],
                }
            )

    columns = [*active.columns, "ingredient", "drug_class", "condition"]
    matched = pd.DataFrame(rows, columns=columns)
    if matched.empty:
        return matched, []

    names = matched.sort_values("start", ascending=False)["name"].unique()
    kept = set(names[:MAX_TRACKED_MEDICATIONS])
    return matched[matched["name"].isin(kept)].reset_index(drop=True), list(
        names[MAX_TRACKED_MEDICATIONS:]
    )


def monitoring_status(
    next_due: pd.Timestamp, has_check: bool, as_of: pd.Timestamp
) -> str:
    if next_due < as_of:
        return "overdue" if has_check else "never_checked"
    if next_due <= as_of + pd.Timedelta(days=DUE_SOON_DAYS):
        return "due_soon"
    return "up_to_date"


def monitoring_checks(
    record: PatientRecord,
    rules: ClinicalRules,
    tracked: pd.DataFrame,
    as_of: pd.Timestamp,
    metrics: list[str] | None = None,
) -> pd.DataFrame:
    sex = record.patient.get("gender")

    rows = []
    for _, med in tracked.iterrows():
        checks = rules.monitoring[rules.monitoring["drug_class"] == med["drug_class"]]
        if metrics is not None:
            checks = checks[checks["metric"].isin(metrics)]

        for _, check in checks.iterrows():
            goal = rules.goal_range(check["metric"], sex)
            readings = metric_readings(record.observations, check["metric"], goal)

            lookback = BASELINE_LOOKBACK_DAYS if check["first_check_days"] == 0 else 0
            window_start = med["start"] - pd.Timedelta(days=lookback)
            since_start = readings[readings["effective"] >= window_start]
            last = since_start.iloc[-1] if not since_start.empty else None

            next_due = (
                last["effective"] + pd.Timedelta(days=int(check["repeat_days"]))
                if last is not None
                else med["start"] + pd.Timedelta(days=int(check["first_check_days"]))
            )
            rows.append(
                {
                    "medication": med["name"],
                    "ingredient": med["ingredient"],
                    "drug_class": med["drug_class"],
                    "metric": check["metric"],
                    "status": monitoring_status(next_due, last is not None, as_of),
                    "start": med["start"],
                    "last_check": None if last is None else last["effective"],
                    "last_value": None if last is None else last["value"],
                    "last_status": (
                        goal.status(last["value"])
                        if last is not None and goal is not None and goal.has_range
                        else None
                    ),
                    "next_due": next_due,
                    "checks_since_start": len(since_start),
                    "unit": goal.unit if goal is not None else None,
                    "note": check["note"],
                    "source": check["source"],
                }
            )

    df = pd.DataFrame(rows, columns=MONITORING_COLUMNS)
    df["last_value"] = pd.to_numeric(df["last_value"])
    return (
        df.assign(rank=df["status"].map(MONITORING_ORDER))
        .sort_values(["rank", "next_due"], ignore_index=True)
        .drop(columns="rank")
    )


def interaction_flags(rules: ClinicalRules, tracked: pd.DataFrame) -> pd.DataFrame:
    drugs_by_med = {
        name: set(rows["ingredient"]) | set(rows["drug_class"])
        for name, rows in tracked.groupby("name")
    }

    rows = []
    for _, rule in rules.interactions.iterrows():
        for med_a, drugs_a in drugs_by_med.items():
            for med_b, drugs_b in drugs_by_med.items():
                if med_a == med_b:
                    continue
                if rule["drug_a"] in drugs_a and rule["drug_b"] in drugs_b:
                    rows.append(
                        {
                            "medication_a": med_a,
                            "medication_b": med_b,
                            **rule[INTERACTION_COLUMNS[2:]],
                        }
                    )

    df = pd.DataFrame(rows, columns=INTERACTION_COLUMNS).drop_duplicates(
        ["medication_a", "medication_b", "drug_a", "drug_b"]
    )
    return df.sort_values(
        "severity", key=lambda s: s.map(SEVERITY_ORDER), ignore_index=True
    )


def concurrent_flags(
    rules: ClinicalRules, tracked: pd.DataFrame, metrics: list[str] | None = None
) -> pd.DataFrame:
    rows = []
    for drug_class, meds in tracked.groupby("drug_class"):
        names = sorted(meds["name"].unique())
        if len(names) > 1:
            rows.append(
                {
                    "kind": "duplicate_class",
                    "medications": names,
                    "ingredients": sorted(meds["ingredient"].unique()),
                    "drug_class": drug_class,
                    "metric": None,
                    "direction": None,
                }
            )

    effects = tracked[["name", "ingredient", "drug_class"]].merge(
        rules.medication_effects, on="drug_class"
    )
    side_effects = effects[effects["role"] == "side_effect"]
    if metrics is not None:
        side_effects = side_effects[side_effects["metric"].isin(metrics)]

    for (metric, direction), meds in side_effects.groupby(["metric", "direction"]):
        names = sorted(meds["name"].unique())
        if meds["ingredient"].nunique() > 1:
            rows.append(
                {
                    "kind": "additive_side_effect",
                    "medications": names,
                    "ingredients": sorted(meds["ingredient"].unique()),
                    "drug_class": None,
                    "metric": metric,
                    "direction": direction,
                }
            )

    return pd.DataFrame(rows, columns=CONCURRENT_COLUMNS)


def lab_warnings(
    record: PatientRecord,
    rules: ClinicalRules,
    tracked: pd.DataFrame,
    metrics: list[str] | None = None,
) -> pd.DataFrame:
    sex = record.patient.get("gender")
    effects = tracked[["name", "drug_class"]].merge(
        rules.medication_effects, on="drug_class"
    )
    if metrics is not None:
        effects = effects[effects["metric"].isin(metrics)]

    rows = []
    for metric, metric_effects in effects.groupby("metric", sort=False):
        goal = rules.goal_range(metric, sex)
        if goal is None or not goal.has_range:
            continue

        readings = metric_readings(record.observations, metric, goal)
        if readings.empty:
            continue

        latest = readings.iloc[-1]
        status = goal.status(latest["value"])
        if status == "in_range":
            continue

        # A side effect pushing the lab further out of range is the more urgent finding.
        moved = "up" if status == "above" else "down"
        side_effects = metric_effects[
            (metric_effects["role"] == "side_effect")
            & (metric_effects["direction"] == moved)
        ]
        related = side_effects if not side_effects.empty else metric_effects
        rows.append(
            {
                "metric": metric,
                "value": latest["value"],
                "unit": goal.unit,
                "date": latest["effective"],
                "status": status,
                "role": "side_effect" if not side_effects.empty else "target",
                "medications": sorted(related["name"].unique()),
                "source": goal.source,
            }
        )

    df = pd.DataFrame(rows, columns=LAB_WARNING_COLUMNS)
    df["value"] = pd.to_numeric(df["value"])
    return df.sort_values("role", key=lambda s: s != "side_effect", ignore_index=True)


def build_safety_report(
    record: PatientRecord,
    rules: ClinicalRules,
    metrics: list[str] | None = None,
    as_of: pd.Timestamp | None = None,
) -> SafetyReport:
    as_of = as_of if as_of is not None else pd.Timestamp.now(tz="UTC")
    tracked, untracked = tracked_medications(record, rules)
    return SafetyReport(
        tracked=tracked,
        untracked=untracked,
        monitoring=monitoring_checks(record, rules, tracked, as_of, metrics),
        interactions=interaction_flags(rules, tracked),
        concurrent=concurrent_flags(rules, tracked, metrics),
        lab_warnings=lab_warnings(record, rules, tracked, metrics),
        as_of=as_of,
    )

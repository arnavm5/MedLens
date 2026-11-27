from __future__ import annotations

from dataclasses import dataclass

import pandas as pd
from scipy import stats

from services.analysis import before_after, metric_readings
from services.clinical_rules import ClinicalRules
from services.FHIR_client import FHIRClient, parse_patient, patient_age

MIN_COHORT_SIZE = 3

COHORT_COLUMNS = [
    "patient_id",
    "sex",
    "age",
    "metric",
    "role",
    "direction",
    "verdict",
    "before_mean",
    "after_mean",
    "change",
    "latest_value",
    "latest_status",
    "unit",
]
SUMMARY_COLUMNS = [
    "metric",
    "role",
    "n",
    "median",
    "q1",
    "q3",
    "pct_in_range",
    "n_with_change",
    "median_change",
    "pct_expected",
]
NUMERIC_COLUMNS = ["before_mean", "after_mean", "change", "latest_value"]

# The share of patients whose result moved the way the rules expect: improved for targets,
# moved toward the side effect for side effects.
EXPECTED_VERDICT = {"target": "improved", "side_effect": "watch"}


@dataclass
class Cohort:
    periods: pd.DataFrame
    patients: pd.DataFrame
    observations: pd.DataFrame


def load_cohort(
    client: FHIRClient,
    rxnorm: str,
    max_patients: int = 25,
    exclude: str | None = None,
) -> Cohort:
    periods = client.find_medication_periods(rxnorm, max_patients + 1)
    periods = periods[periods["patient_id"] != exclude].head(max_patients)
    ids = periods["patient_id"].unique().tolist()
    if not ids:
        return Cohort(
            periods, pd.DataFrame(columns=["id", "sex", "age"]), pd.DataFrame()
        )

    patients = pd.DataFrame(
        [parse_patient(p) for p in client.search("Patient", {"_id": ",".join(ids)})]
    )
    patients = patients.assign(
        sex=patients["gender"], age=patients["birth_date"].map(patient_age)
    )[["id", "sex", "age"]]
    return Cohort(periods, patients, client.get_cohort_observations(ids))


def cohort_results(
    cohort: Cohort,
    rules: ClinicalRules,
    medication: str,
    metrics: list[str] | None = None,
) -> pd.DataFrame:
    effects = rules.effects_for(medication)
    if metrics is not None:
        effects = effects[effects["metric"].isin(metrics)]
    patients = cohort.patients.set_index("id")

    rows = []
    for _, period in cohort.periods.iterrows():
        patient_id = period["patient_id"]
        if patient_id not in patients.index:
            continue

        sex, age = patients.at[patient_id, "sex"], patients.at[patient_id, "age"]
        observations = cohort.observations[
            cohort.observations["patient_id"] == patient_id
        ]
        for _, effect in effects.iterrows():
            goal = rules.goal_range(effect["metric"], sex)
            if goal is None:
                continue

            readings = metric_readings(observations, effect["metric"], goal)
            result = before_after(readings, period, effect, goal)
            rows.append(
                {
                    "patient_id": patient_id,
                    "sex": sex,
                    "age": age,
                    "metric": effect["metric"],
                    "role": effect["role"],
                    "direction": effect["direction"],
                    **{key: result[key] for key in COHORT_COLUMNS[6:]},
                }
            )

    df = pd.DataFrame(rows, columns=COHORT_COLUMNS)
    df[NUMERIC_COLUMNS] = df[NUMERIC_COLUMNS].apply(pd.to_numeric)
    return df


def filter_results(
    results: pd.DataFrame,
    sex: str | None = None,
    age_range: tuple[int, int] | None = None,
) -> pd.DataFrame:
    if sex is not None:
        results = results[results["sex"] == sex]
    if age_range is not None:
        results = results[results["age"].between(*age_range)]
    return results


def summarize(results: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for (metric, role), group in results.groupby(["metric", "role"], sort=False):
        latest = group["latest_value"].dropna()
        if latest.size < MIN_COHORT_SIZE:
            continue

        statuses = group["latest_status"].dropna()
        changed = group[group["change"].notna()]
        rows.append(
            {
                "metric": metric,
                "role": role,
                "n": latest.size,
                "median": latest.median(),
                "q1": latest.quantile(0.25),
                "q3": latest.quantile(0.75),
                "pct_in_range": (
                    (statuses == "in_range").mean() * 100
                    if not statuses.empty
                    else None
                ),
                "n_with_change": len(changed),
                "median_change": (
                    changed["change"].median() if not changed.empty else None
                ),
                "pct_expected": (
                    (changed["verdict"] == EXPECTED_VERDICT[role]).mean() * 100
                    if len(changed) >= MIN_COHORT_SIZE
                    else None
                ),
            }
        )

    return pd.DataFrame(rows, columns=SUMMARY_COLUMNS)


def percentile(values: pd.Series, value: float | None) -> float | None:
    values = values.dropna()
    if value is None or pd.isna(value) or values.size < MIN_COHORT_SIZE:
        return None
    return float(stats.percentileofscore(values, value, kind="mean"))

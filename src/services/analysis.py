from __future__ import annotations

import warnings
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
import statsmodels.api as sm
from scipy import stats

from services.clinical_rules import ClinicalRules, GoalRange
from services.FHIR_client import PatientRecord

BEFORE_WINDOW_DAYS = 730
STOPPED_AFTER_WINDOW_DAYS = 365
BASELINE_GRACE_DAYS = 1
DAYS_PER_YEAR = 365.25

MIN_SEGMENTED_READINGS = 5
MIN_TREND_READINGS = 3

UNIT_ALIASES = {"mmhg": "mm[hg]"}

SCORECARD_COLUMNS = [
    "medication",
    "rxnorm",
    "ingredient",
    "drug_class",
    "condition",
    "metric",
    "direction",
    "role",
    "verdict",
    "before_mean",
    "after_mean",
    "change",
    "pct_change",
    "n_before",
    "n_after",
    "before_status",
    "after_status",
    "latest_value",
    "latest_date",
    "latest_status",
    "unit",
    "p_value",
    "start",
    "before_start",
    "after_start",
    "after_end",
    "overlapping",
    "source",
]
NUMERIC_COLUMNS = [
    "before_mean",
    "after_mean",
    "change",
    "pct_change",
    "latest_value",
    "p_value",
]


@dataclass
class ResponseFit:
    model: str
    slope_before: float | None = None
    slope_after: float | None = None
    level_change: float | None = None
    p_slope: float | None = None
    p_level: float | None = None
    r_squared: float | None = None
    n: int = 0
    lines: pd.DataFrame = field(
        default_factory=lambda: pd.DataFrame(columns=["effective", "fitted", "segment"])
    )


def _normalize_unit(unit: str | None) -> str:
    unit = unit.strip().lower() if isinstance(unit, str) else ""
    return UNIT_ALIASES.get(unit, unit)


def metric_readings(
    observations: pd.DataFrame, metric: str, goal: GoalRange | None = None
) -> pd.DataFrame:
    readings = observations[
        (observations["metric"] == metric) & observations["value"].notna()
    ]
    if goal is not None and not readings.empty:
        readings = readings[
            readings["unit"].map(_normalize_unit) == _normalize_unit(goal.unit)
        ]
    return readings.sort_values("effective", ignore_index=True)


def analysis_windows(
    period: pd.Series, response_days: int
) -> dict[str, pd.Timestamp | None]:
    start = period["start"]
    after_start = start + pd.Timedelta(days=response_days)
    end = period["end"]

    if period["active"] or pd.isna(end):
        after_end = None
    elif end > after_start:
        after_end = end
    else:
        after_end = after_start + pd.Timedelta(days=STOPPED_AFTER_WINDOW_DAYS)

    return {
        "before_start": start - pd.Timedelta(days=BEFORE_WINDOW_DAYS),
        "start": start,
        "after_start": after_start,
        "after_end": after_end,
    }


def split_readings(
    readings: pd.DataFrame, windows: dict[str, pd.Timestamp | None]
) -> tuple[pd.DataFrame, pd.DataFrame]:
    dates = readings["effective"]
    baseline_end = windows["start"] + pd.Timedelta(days=BASELINE_GRACE_DAYS)
    before = readings[(dates >= windows["before_start"]) & (dates < baseline_end)]
    after = readings[dates >= windows["after_start"]]
    if windows["after_end"] is not None:
        after = after[after["effective"] <= windows["after_end"]]
    return before, after


def verdict(change: float | None, direction: str, role: str, min_change: float) -> str:
    if change is None or pd.isna(change):
        return "not_enough_data"

    toward_expected = change if direction == "up" else -change
    if role == "side_effect":
        return "watch" if toward_expected >= min_change else "stable"

    if toward_expected >= min_change:
        return "improved"
    if toward_expected <= -min_change:
        return "worsened"
    return "no_change"


def _years_since(dates: pd.Series, origin: pd.Timestamp) -> np.ndarray:
    return ((dates - origin).dt.total_seconds() / (DAYS_PER_YEAR * 86400)).to_numpy()


def _line(
    dates: pd.Series, origin: pd.Timestamp, intercept: float, slope: float, segment: str
) -> pd.DataFrame:
    ends = pd.Series([dates.min(), dates.max()])
    return pd.DataFrame(
        {
            "effective": ends,
            "fitted": intercept + slope * _years_since(ends, origin),
            "segment": segment,
        }
    )


def fit_response(
    before: pd.DataFrame, after: pd.DataFrame, after_start: pd.Timestamp
) -> ResponseFit | None:
    readings = pd.concat([before, after], ignore_index=True)
    t = _years_since(readings["effective"], after_start)
    y = readings["value"].to_numpy(dtype=float)

    before_dates, after_dates = (
        before["effective"].nunique(),
        after["effective"].nunique(),
    )
    if (
        before_dates >= 2
        and after_dates >= 2
        and len(readings) >= MIN_SEGMENTED_READINGS
    ):
        on_med = (readings["effective"] >= after_start).to_numpy(dtype=float)
        X = np.column_stack([np.ones_like(t), t, on_med, t * on_med])
        result = sm.OLS(y, X).fit()
        b0, b1, b2, b3 = result.params
        lines = pd.concat(
            [
                _line(before["effective"], after_start, b0, b1, "Before"),
                _line(
                    after["effective"], after_start, b0 + b2, b1 + b3, "On medication"
                ),
            ],
            ignore_index=True,
        )
        return ResponseFit(
            model="segmented",
            slope_before=b1,
            slope_after=b1 + b3,
            level_change=b2,
            p_slope=result.pvalues[3],
            p_level=result.pvalues[2],
            r_squared=result.rsquared,
            n=len(readings),
            lines=lines,
        )

    if after_dates >= 2 and len(after) >= MIN_TREND_READINGS:
        t_after = _years_since(after["effective"], after_start)
        result = sm.OLS(
            after["value"].to_numpy(dtype=float), sm.add_constant(t_after)
        ).fit()
        intercept, slope = result.params
        return ResponseFit(
            model="trend",
            slope_after=slope,
            p_slope=result.pvalues[1],
            r_squared=result.rsquared,
            n=len(after),
            lines=_line(
                after["effective"], after_start, intercept, slope, "On medication"
            ),
        )

    return None


def _welch_p_value(before: pd.DataFrame, after: pd.DataFrame) -> float | None:
    if (
        len(before) < 2
        or len(after) < 2
        or (before["value"].nunique() < 2 and after["value"].nunique() < 2)
    ):
        return None

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        p_value = stats.ttest_ind(
            after["value"], before["value"], equal_var=False
        ).pvalue
    return None if np.isnan(p_value) else float(p_value)


def _overlapping(
    periods: pd.DataFrame,
    current: pd.Series,
    windows: dict[str, Any],
    rules: ClinicalRules,
) -> str:
    window_end = windows["after_start"] + pd.Timedelta(days=STOPPED_AFTER_WINDOW_DAYS)
    others = periods[
        (periods["name"] != current["name"])
        & (periods["start"] >= windows["before_start"])
        & (periods["start"] <= window_end)
    ]
    names = [name for name in others["name"] if not rules.match_medication(name).empty]
    return ", ".join(names)


def before_after(
    readings: pd.DataFrame,
    period: pd.Series,
    effect: pd.Series,
    goal: GoalRange,
) -> dict[str, Any]:
    windows = analysis_windows(period, goal.response_days)
    before, after = split_readings(readings, windows)

    before_mean = before["value"].mean() if not before.empty else None
    after_mean = after["value"].mean() if not after.empty else None
    change = (
        after_mean - before_mean
        if before_mean is not None and after_mean is not None
        else None
    )
    latest = after.iloc[-1] if not after.empty else None

    return {
        **windows,
        "verdict": verdict(
            change, effect["direction"], effect["role"], goal.min_change
        ),
        "before_mean": before_mean,
        "after_mean": after_mean,
        "change": change,
        "pct_change": (
            change / before_mean * 100 if change is not None and before_mean else None
        ),
        "n_before": len(before),
        "n_after": len(after),
        "before_status": (
            goal.status(before_mean)
            if before_mean is not None and goal.has_range
            else None
        ),
        "after_status": (
            goal.status(after_mean)
            if after_mean is not None and goal.has_range
            else None
        ),
        "latest_value": None if latest is None else latest["value"],
        "latest_date": None if latest is None else latest["effective"],
        "latest_status": (
            goal.status(latest["value"])
            if latest is not None and goal.has_range
            else None
        ),
        "unit": goal.unit,
        "p_value": _welch_p_value(before, after),
    }


def build_scorecard(
    record: PatientRecord,
    rules: ClinicalRules,
    metrics: list[str] | None = None,
) -> pd.DataFrame:
    sex = record.patient.get("gender")
    periods = record.medication_periods

    rows = []
    for _, period in periods.iterrows():
        effects = rules.effects_for(period["name"])
        if metrics is not None:
            effects = effects[effects["metric"].isin(metrics)]

        for _, effect in effects.iterrows():
            goal = rules.goal_range(effect["metric"], sex)
            if goal is None:
                continue

            readings = metric_readings(record.observations, effect["metric"], goal)
            result = before_after(readings, period, effect, goal)
            rows.append(
                {
                    "medication": period["name"],
                    "rxnorm": period["rxnorm"],
                    "ingredient": effect["ingredient"],
                    "drug_class": effect["drug_class"],
                    "condition": effect["condition"],
                    "metric": effect["metric"],
                    "direction": effect["direction"],
                    "role": effect["role"],
                    "overlapping": _overlapping(periods, period, result, rules),
                    "source": effect["source"],
                    **result,
                }
            )

    df = pd.DataFrame(rows, columns=SCORECARD_COLUMNS)
    df[NUMERIC_COLUMNS] = df[NUMERIC_COLUMNS].apply(pd.to_numeric)
    return df


def response_for(
    record: PatientRecord, rules: ClinicalRules, row: pd.Series
) -> tuple[pd.DataFrame, ResponseFit | None]:
    goal = rules.goal_range(row["metric"], record.patient.get("gender"))
    readings = metric_readings(record.observations, row["metric"], goal)
    windows = {
        key: row[key] for key in ("before_start", "start", "after_start", "after_end")
    }
    windows["after_end"] = (
        None if pd.isna(windows["after_end"]) else windows["after_end"]
    )
    before, after = split_readings(readings, windows)
    return readings, fit_response(before, after, windows["after_start"])

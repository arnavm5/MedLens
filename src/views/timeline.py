from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from services.analysis import metric_readings
from services.clinical_rules import ClinicalRules, GoalRange
from services.FHIR_client import LAB_METRICS, PatientRecord
from views.common import (
    MEDICATION_COLORS,
    add_goal_band,
    base_layout,
    display_unit,
    format_date,
    format_value,
    goal_text,
    metric_label,
    status_text,
)

DATE_RANGES = {"All": None, "Last 10 years": 10, "Last 5 years": 5, "Last 2 years": 2}

CHART_COLUMNS = 2


def _period_bounds(periods: pd.DataFrame, last_reading: pd.Timestamp) -> pd.DataFrame:
    end = periods["end"].fillna(last_reading)
    return periods.assign(end=end.where(end >= periods["start"], periods["start"]))


def _tracked_medications(
    record: PatientRecord, rules: ClinicalRules, focus_metrics: list[str]
) -> list[str]:
    tracked = []
    for name in record.medication_periods["name"]:
        effects = rules.effects_for(name)
        if not effects.empty and effects["metric"].isin(focus_metrics).any():
            tracked.append(name)
    return tracked


def medication_chart(periods: pd.DataFrame, is_clinician: bool) -> go.Figure:
    fig = go.Figure()
    for i, period in enumerate(periods.itertuples()):
        status = "ongoing" if period.active else f"stopped {format_date(period.end)}"
        hover = f"{period.name}<br>Started {format_date(period.start)} · {status}"
        if is_clinician and period.rxnorm:
            hover += (
                f"<br>RxNorm {period.rxnorm} · {period.request_count} prescriptions"
            )

        fig.add_trace(
            go.Scatter(
                x=[period.start, period.end],
                y=[period.name, period.name],
                mode="lines",
                line={
                    "width": 14,
                    "color": MEDICATION_COLORS[i % len(MEDICATION_COLORS)],
                },
                hovertext=hover,
                hoverinfo="text",
                showlegend=False,
            )
        )

    fig.update_layout(
        height=60 + 40 * len(periods), margin={"l": 10, "r": 10, "t": 10, "b": 10}
    )
    fig.update_yaxes(autorange="reversed")
    return fig


def metric_chart(
    readings: pd.DataFrame,
    metric: str,
    goal: GoalRange | None,
    periods: pd.DataFrame,
    is_clinician: bool,
) -> go.Figure:
    unit = display_unit(readings["unit"].iloc[0])
    fig = go.Figure()
    add_goal_band(fig, goal, readings["value"])

    for i, period in enumerate(periods.itertuples()):
        color = MEDICATION_COLORS[i % len(MEDICATION_COLORS)]
        fig.add_vrect(
            x0=period.start,
            x1=period.end,
            fillcolor=color,
            opacity=0.06,
            line_width=0,
            layer="below",
        )
        fig.add_vline(x=period.start, line={"color": color, "dash": "dot", "width": 1})

    fig.add_trace(
        go.Scatter(
            x=readings["effective"],
            y=readings["value"],
            mode="lines+markers",
            name=metric_label(metric, is_clinician),
            line={"color": "#333"},
            hovertemplate=f"%{{y:.1f}} {unit}<extra></extra>",
        )
    )
    return base_layout(fig, metric_label(metric, is_clinician), unit)


def _latest_caption(
    readings: pd.DataFrame, metric: str, goal: GoalRange | None, is_clinician: bool
) -> str:
    latest = readings.iloc[-1]
    parts = [
        f"Latest: **{format_value(latest['value'], latest['unit'])}** on {format_date(latest['effective'])}"
    ]

    status = (
        status_text(goal.status(latest["value"]), is_clinician)
        if goal and goal.has_range
        else None
    )
    if status:
        parts.append(f":{status[1]}[{status[0]}]")

    goal_range = goal_text(goal)
    if goal_range:
        parts.append(
            f"Goal {goal_range}" if is_clinician else f"Your goal: {goal_range}"
        )

    if is_clinician:
        parts.append(
            f"n={len(readings)} · LOINC {', '.join(LAB_METRICS[metric]['loinc'])}"
        )

    return " · ".join(parts)


def render_timeline(
    record: PatientRecord,
    rules: ClinicalRules,
    focus_metrics: list[str],
    is_clinician: bool,
) -> None:
    if not focus_metrics:
        st.info("Choose at least one condition in the sidebar to see the timeline.")
        return

    sex = record.patient.get("gender")
    readings_by_metric = {}
    for metric in focus_metrics:
        goal = rules.goal_range(metric, sex)
        readings = metric_readings(record.observations, metric, goal)
        if not readings.empty:
            readings_by_metric[metric] = (readings, goal)

    if not readings_by_metric:
        st.info("No lab results on file for the selected conditions.")
        return

    first_reading = min(r["effective"].min() for r, _ in readings_by_metric.values())
    last_reading = max(r["effective"].max() for r, _ in readings_by_metric.values())
    today = pd.Timestamp.now(tz="UTC")
    periods = _period_bounds(record.medication_periods, last_reading)

    controls = st.columns([2, 3])
    date_range = controls[0].segmented_control(
        "Date range", list(DATE_RANGES), default="All", key="timeline_range"
    )
    years = DATE_RANGES.get(date_range or "All")
    start = last_reading - pd.DateOffset(years=years) if years else None
    x_range = [
        (start or first_reading) - pd.DateOffset(months=3),
        last_reading + pd.DateOffset(months=3),
    ]

    medication_names = periods["name"].tolist()
    default = _tracked_medications(record, rules, focus_metrics)
    shown = controls[1].multiselect(
        "Show medications" if is_clinician else "Show my medicines",
        medication_names,
        default=default,
        key=f"timeline_meds_{record.patient['id']}",
    )
    shown_periods = periods[periods["name"].isin(shown)].reset_index(drop=True)

    if not is_clinician:
        st.caption(
            "Each chart shows your results over time. The green band is your goal range, and the shaded "
            "areas show when you were taking each medicine."
        )

    if not shown_periods.empty:
        fig = medication_chart(shown_periods, is_clinician).update_xaxes(range=x_range)
        st.plotly_chart(fig, key="timeline_medications")

    if last_reading < today - pd.DateOffset(years=2):
        st.caption(
            f"The most recent lab result on file is from {format_date(last_reading)}."
        )

    columns = st.columns(CHART_COLUMNS)
    for i, (metric, (readings, goal)) in enumerate(readings_by_metric.items()):
        visible = (
            readings if start is None else readings[readings["effective"] >= start]
        )
        with columns[i % CHART_COLUMNS]:
            if visible.empty:
                st.caption(
                    f"**{metric_label(metric, is_clinician)}**: no results in this date range."
                )
                continue

            fig = metric_chart(
                visible, metric, goal, shown_periods, is_clinician
            ).update_xaxes(range=x_range)
            st.plotly_chart(fig, key=f"timeline_{metric}")
            st.caption(_latest_caption(visible, metric, goal, is_clinician))

    missing = [
        metric_label(m, is_clinician)
        for m in focus_metrics
        if m not in readings_by_metric
    ]
    if missing:
        st.caption("No results on file for: " + ", ".join(missing) + ".")

    if is_clinician:
        with st.expander("Observation data"):
            observations = record.observations[
                record.observations["metric"].isin(focus_metrics)
            ]
            st.dataframe(
                observations[
                    ["effective", "label", "value", "unit", "loinc", "status"]
                ],
                hide_index=True,
            )

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from services.analysis import ResponseFit, build_scorecard, response_for
from services.clinical_rules import ClinicalRules, GoalRange
from services.FHIR_client import PatientRecord
from views.common import (
    BEFORE_COLOR,
    ON_MED_COLOR,
    add_goal_band,
    base_layout,
    display_unit,
    format_date,
    format_value,
    metric_label,
    status_text,
)

VERDICT_BADGES = {
    "improved": ("Improved", "Getting better", "green", ":material/trending_up:"),
    "worsened": ("Worsened", "Getting worse", "red", ":material/trending_down:"),
    "no_change": (
        "No clear change",
        "No clear change",
        "gray",
        ":material/trending_flat:",
    ),
    "watch": ("Watch", "Keep an eye on this", "orange", ":material/warning:"),
    "stable": ("Stable", "Steady", "blue", ":material/check:"),
    "not_enough_data": (
        "Not enough data",
        "Not enough results yet",
        "gray",
        ":material/help:",
    ),
}

SUMMARY_VERDICTS = ["improved", "worsened", "watch", "not_enough_data"]

SIGNIFICANCE = 0.05


def _verdict_badge(verdict: str, is_clinician: bool) -> None:
    clinician_text, patient_text, color, icon = VERDICT_BADGES[verdict]
    st.badge(clinician_text if is_clinician else patient_text, color=color, icon=icon)


def _status_badge(status: str | None, is_clinician: bool) -> None:
    text = status_text(status, is_clinician)
    if text:
        st.badge(text[0], color=text[1])


def _p_text(p_value: float | None) -> str | None:
    if p_value is None or pd.isna(p_value):
        return None
    return "p<0.001" if p_value < 0.001 else f"p={p_value:.3f}"


def _change_text(row: pd.Series, is_clinician: bool) -> str:
    unit = row["unit"]
    if row["verdict"] == "not_enough_data":
        if row["n_before"] == 0 and row["n_after"] == 0:
            reason = (
                "No results around when this started."
                if not is_clinician
                else "No readings in either window."
            )
        elif row["n_before"] == 0:
            reason = (
                "No results from before you started this medicine."
                if not is_clinician
                else f"No baseline readings ({format_date(row['before_start'])} to start)."
            )
        else:
            reason = (
                "No results since this medicine had time to work."
                if not is_clinician
                else "No on-medication readings."
            )

        if pd.notna(row["latest_value"]):
            reason += f" Latest: {format_value(row['latest_value'], unit)} ({format_date(row['latest_date'])})."
        return reason

    before, after = format_value(row["before_mean"], unit), format_value(
        row["after_mean"], unit
    )
    if not is_clinician:
        return (
            f"Went from about **{before}** before starting to about **{after}** since. "
            f"Latest: {format_value(row['latest_value'], unit)}."
        )

    details = [
        f"{before} → **{after}**",
        (
            f"Δ {row['change']:+.1f} ({row['pct_change']:+.1f}%)"
            if pd.notna(row["pct_change"])
            else None
        ),
        f"n={row['n_before']}/{row['n_after']}",
        _p_text(row["p_value"]),
        f"latest {format_value(row['latest_value'], unit)}",
    ]
    return " · ".join(d for d in details if d)


def _render_effect_row(row: pd.Series, is_clinician: bool) -> None:
    cols = st.columns([3, 2, 5, 2], vertical_alignment="center")
    cols[0].markdown(f"**{metric_label(row['metric'], is_clinician)}**")
    with cols[1]:
        _verdict_badge(row["verdict"], is_clinician)
    cols[2].markdown(_change_text(row, is_clinician))
    with cols[3]:
        _status_badge(row["latest_status"], is_clinician)


def _render_medication_card(
    medication: str, rows: pd.DataFrame, is_clinician: bool
) -> None:
    first = rows.iloc[0]
    with st.container(border=True):
        st.markdown(f"#### {medication}")
        started = f"Started {format_date(first['start'])}"
        if is_clinician:
            classes = ", ".join(rows["drug_class"].str.replace("_", " ").unique())
            rxnorm = f" · RxNorm {first['rxnorm']}" if pd.notna(first["rxnorm"]) else ""
            st.caption(f"{started} · {classes} · {first['condition']}{rxnorm}")
        else:
            st.caption(f"{started} · for {first['condition'].lower()}")

        targets = rows[rows["role"] == "target"]
        side_effects = rows[rows["role"] == "side_effect"]

        if not targets.empty:
            st.markdown(
                "**What it should help**" if not is_clinician else "**Target metrics**"
            )
            for _, row in targets.iterrows():
                _render_effect_row(row, is_clinician)

        if not side_effects.empty:
            st.markdown(
                "**Things to watch**" if not is_clinician else "**Known side effects**"
            )
            for _, row in side_effects.iterrows():
                _render_effect_row(row, is_clinician)

        if first["overlapping"]:
            st.caption(
                f":material/info: Other tracked medications started around the same time ({first['overlapping']}), "
                "so changes may not be from this medication alone."
            )


def response_chart(
    readings: pd.DataFrame,
    row: pd.Series,
    fit: ResponseFit | None,
    goal: GoalRange | None,
    is_clinician: bool,
) -> go.Figure:
    after_end = (
        row["after_end"] if pd.notna(row["after_end"]) else readings["effective"].max()
    )
    fig = go.Figure()
    add_goal_band(fig, goal, readings["value"])
    fig.add_vrect(
        x0=row["before_start"],
        x1=row["start"],
        fillcolor=BEFORE_COLOR,
        line_width=0,
        layer="below",
    )
    if pd.notna(after_end) and after_end > row["after_start"]:
        fig.add_vrect(
            x0=row["after_start"],
            x1=after_end,
            fillcolor=ON_MED_COLOR,
            line_width=0,
            layer="below",
        )
    fig.add_vline(x=row["start"], line={"color": "#1f77b4", "dash": "dot", "width": 1})

    fig.add_trace(
        go.Scatter(
            x=readings["effective"],
            y=readings["value"],
            mode="markers",
            name="Results" if not is_clinician else "Readings",
            marker={"color": "#333", "size": 8},
            hovertemplate=f"%{{y:.1f}} {display_unit(row['unit'])}<extra></extra>",
        )
    )

    for label, mean, x0, x1 in (
        ("Average before", row["before_mean"], row["before_start"], row["start"]),
        ("Average since", row["after_mean"], row["after_start"], after_end),
    ):
        if pd.notna(mean):
            fig.add_trace(
                go.Scatter(
                    x=[x0, x1],
                    y=[mean, mean],
                    mode="lines",
                    name=label,
                    line={"dash": "dash", "color": "#888"},
                    hoverinfo="skip",
                )
            )

    if fit is not None:
        for segment, line in fit.lines.groupby("segment", sort=False):
            fig.add_trace(
                go.Scatter(
                    x=line["effective"],
                    y=line["fitted"],
                    mode="lines",
                    name=f"Trend ({segment.lower()})",
                    line={
                        "color": "#d62728" if segment == "Before" else "#1f77b4",
                        "width": 2,
                    },
                    hoverinfo="skip",
                )
            )

    x0 = (
        min(row["before_start"], readings["effective"].min())
        if not readings.empty
        else row["before_start"]
    )
    fig.update_xaxes(
        range=[x0 - pd.DateOffset(months=3), after_end + pd.DateOffset(months=3)]
    )
    title = f"{metric_label(row['metric'], is_clinician)} and {row['medication']}"
    return base_layout(fig, title, display_unit(row["unit"]), 380)


def _direction_word(slope: float) -> str:
    return "rising" if slope > 0 else "falling"


def _fit_text(fit: ResponseFit | None, row: pd.Series, is_clinician: bool) -> str:
    unit = display_unit(row["unit"])
    if fit is None:
        return (
            "Not enough readings to fit a trend line."
            if is_clinician
            else "There aren't enough results yet to show a trend."
        )

    if is_clinician:
        if fit.model == "segmented":
            return (
                f"Segmented regression (n={fit.n}): level change {fit.level_change:+.2f} {unit} "
                f"({_p_text(fit.p_level)}); slope {fit.slope_before:+.2f} → {fit.slope_after:+.2f} {unit}/yr "
                f"(slope change {_p_text(fit.p_slope)}); R²={fit.r_squared:.2f}."
            )
        return (
            f"Linear trend while on medication (n={fit.n}): {fit.slope_after:+.2f} {unit}/yr "
            f"({_p_text(fit.p_slope)}); R²={fit.r_squared:.2f}. No baseline readings for a before/after model."
        )

    text = (
        f"Since starting, this has been {_direction_word(fit.slope_after)} by about "
        f"{format_value(abs(fit.slope_after), unit)} per year."
    )
    if fit.model == "segmented":
        text = (
            f"Before starting, this was {_direction_word(fit.slope_before)} by about "
            f"{format_value(abs(fit.slope_before), unit)} per year. {text}"
        )
    if fit.p_slope is None or pd.isna(fit.p_slope) or fit.p_slope >= SIGNIFICANCE:
        text += " With only a few results, this trend could be due to chance."
    return text


def _render_response(
    record: PatientRecord,
    rules: ClinicalRules,
    scorecard: pd.DataFrame,
    is_clinician: bool,
) -> None:
    st.subheader("Response charts" if is_clinician else "See the details")
    options = list(scorecard.index)
    choice = st.selectbox(
        "Medication and result",
        options,
        format_func=lambda i: f"{scorecard.at[i, 'medication']} → {metric_label(scorecard.at[i, 'metric'], is_clinician)}",
        key=f"scorecard_response_{record.patient['id']}",
    )
    row = scorecard.loc[choice]
    readings, fit = response_for(record, rules, row)
    if readings.empty:
        st.info("No results on file for this lab.")
        return

    goal = rules.goal_range(row["metric"], record.patient.get("gender"))
    st.plotly_chart(
        response_chart(readings, row, fit, goal, is_clinician),
        key="scorecard_response_chart",
    )
    st.caption(
        "Grey shading is the period before starting; blue shading is the period after the medication "
        "had time to take effect. Dashed lines are averages, solid lines are trend lines."
    )
    st.markdown(_fit_text(fit, row, is_clinician))
    if is_clinician:
        st.caption(
            f"Expected effect: {row['direction']} ({row['role'].replace('_', ' ')}). Source: {row['source']}."
        )


def render_scorecard(
    record: PatientRecord,
    rules: ClinicalRules,
    focus_metrics: list[str],
    is_clinician: bool,
) -> None:
    if not focus_metrics:
        st.info("Choose at least one condition in the sidebar to see the scorecard.")
        return

    scorecard = build_scorecard(record, rules, focus_metrics)
    if scorecard.empty:
        supported = ", ".join(rules.medications["ingredient"].str.capitalize())
        st.info(
            "None of this patient's medications for the selected conditions are covered yet. "
            f"MedLens currently covers: {supported}."
        )
        return

    if not is_clinician:
        st.caption(
            "For each medicine, we compare your results from before you started it with your results since. "
            "This shows how your numbers changed, not proof that the medicine caused the change."
        )

    counts = scorecard["verdict"].value_counts()
    for col, verdict in zip(st.columns(len(SUMMARY_VERDICTS)), SUMMARY_VERDICTS):
        clinician_text, patient_text, _, _ = VERDICT_BADGES[verdict]
        col.metric(
            clinician_text if is_clinician else patient_text,
            int(counts.get(verdict, 0)),
        )

    for medication, rows in scorecard.groupby("medication", sort=False):
        _render_medication_card(medication, rows, is_clinician)

    _render_response(record, rules, scorecard, is_clinician)

    if is_clinician:
        with st.expander("Scorecard data"):
            st.dataframe(
                scorecard.drop(columns=["before_start", "after_start", "after_end"]),
                hide_index=True,
            )

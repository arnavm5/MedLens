from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from services.analysis import build_scorecard
from services.clinical_rules import ClinicalRules, GoalRange
from services.comparison import (
    MIN_COHORT_SIZE,
    Cohort,
    cohort_results,
    filter_results,
    load_cohort,
    percentile,
    summarize,
)
from services.FHIR_client import FHIRClient, FHIRClientError, PatientRecord, patient_age
from views.common import (
    add_goal_band,
    base_layout,
    display_unit,
    format_value,
    goal_text,
    metric_label,
)
from views.scorecard import VERDICT_BADGES

COHORT_SIZES = [10, 25, 50]
DEFAULT_COHORT_SIZE = 25

CHART_COLUMNS = 2

VERDICT_ORDER = [
    "improved",
    "stable",
    "no_change",
    "watch",
    "worsened",
    "not_enough_data",
]
VERDICT_COLORS = {
    "improved": "#2ea043",
    "stable": "#1f77b4",
    "no_change": "#9e9e9e",
    "watch": "#ff7f0e",
    "worsened": "#d62728",
    "not_enough_data": "#d9d9d9",
}
PATIENT_COLOR = "#d62728"
COHORT_COLOR = "#1f77b4"


@st.cache_data(ttl=3600, show_spinner="Loading patients on this medication...")
def cached_cohort(
    base_url: str, rxnorm: str, max_patients: int, exclude: str
) -> Cohort:
    return load_cohort(FHIRClient(base_url=base_url), rxnorm, max_patients, exclude)


def _medication_options(
    record: PatientRecord, rules: ClinicalRules, focus_metrics: list[str]
) -> pd.DataFrame:
    periods = record.medication_periods[record.medication_periods["rxnorm"].notna()]
    covered = periods["name"].map(
        lambda name: rules.effects_for(name)["metric"].isin(focus_metrics).any()
    )
    return (
        periods[covered]
        .sort_values(["active", "start"], ascending=False)
        .reset_index(drop=True)
    )


def _verdict_text(verdict: str, is_clinician: bool) -> str:
    clinician_text, patient_text, _, _ = VERDICT_BADGES[verdict]
    return clinician_text if is_clinician else patient_text


def verdict_chart(
    results: pd.DataFrame, own: pd.DataFrame, is_clinician: bool
) -> go.Figure:
    metrics = list(dict.fromkeys(results["metric"]))
    labels = [metric_label(m, is_clinician) for m in metrics]
    shares = (
        pd.crosstab(results["metric"], results["verdict"], normalize="index")
        .reindex(index=metrics, columns=VERDICT_ORDER, fill_value=0)
        .mul(100)
    )
    counts = pd.crosstab(results["metric"], results["verdict"]).reindex(
        index=metrics, columns=VERDICT_ORDER, fill_value=0
    )

    fig = go.Figure()
    for verdict in VERDICT_ORDER:
        if not counts[verdict].any():
            continue
        fig.add_trace(
            go.Bar(
                y=labels,
                x=shares[verdict],
                orientation="h",
                name=_verdict_text(verdict, is_clinician),
                marker={"color": VERDICT_COLORS[verdict]},
                customdata=counts[verdict],
                hovertemplate="%{x:.0f}% (%{customdata} patients)<extra></extra>",
            )
        )

    own_verdicts = own.set_index("metric")["verdict"]
    for label, metric in zip(labels, metrics):
        if metric in own_verdicts:
            fig.add_annotation(
                x=100,
                y=label,
                xanchor="left",
                text=f"  {'This patient' if is_clinician else 'You'}: "
                + _verdict_text(own_verdicts[metric], is_clinician),
                showarrow=False,
                font={"color": PATIENT_COLOR, "size": 12},
            )

    title = (
        "Response across patients on this medication"
        if is_clinician
        else "How others' results changed on this medicine"
    )
    fig = base_layout(fig, title, None, 120 + 45 * len(metrics))
    fig.update_layout(
        barmode="stack",
        hovermode="closest",
        margin={"l": 10, "r": 160, "t": 40, "b": 10},
    )
    fig.update_xaxes(range=[0, 100], ticksuffix="%")
    fig.update_yaxes(autorange="reversed")
    return fig


def distribution_chart(
    values: pd.Series,
    metric: str,
    unit: str,
    own_value: float | None,
    goal: GoalRange | None,
    is_clinician: bool,
) -> go.Figure:
    fig = go.Figure()
    add_goal_band(fig, goal, pd.concat([values, pd.Series([own_value], dtype=float)]))
    fig.add_trace(
        go.Box(
            y=values,
            name="Others" if not is_clinician else "Cohort",
            boxpoints="all",
            jitter=0.4,
            pointpos=0,
            marker={"color": COHORT_COLOR, "opacity": 0.6, "size": 7},
            line={"color": COHORT_COLOR},
            fillcolor="rgba(31, 119, 180, 0.08)",
            hovertemplate=f"%{{y:.1f}} {display_unit(unit)}<extra></extra>",
        )
    )
    if own_value is not None and pd.notna(own_value):
        fig.add_trace(
            go.Scatter(
                x=["Others" if not is_clinician else "Cohort"],
                y=[own_value],
                mode="markers",
                name="You" if not is_clinician else "This patient",
                marker={
                    "color": PATIENT_COLOR,
                    "size": 16,
                    "symbol": "diamond",
                    "line": {"color": "white", "width": 1},
                },
                hovertemplate=f"%{{y:.1f}} {display_unit(unit)}<extra></extra>",
            )
        )

    fig = base_layout(fig, metric_label(metric, is_clinician), display_unit(unit))
    fig.update_layout(hovermode="closest")
    return fig


def _distribution_caption(
    summary: pd.Series,
    values: pd.Series,
    own: pd.Series | None,
    goal: GoalRange | None,
    is_clinician: bool,
) -> str:
    unit = own["unit"] if own is not None else None
    own_value = own["latest_value"] if own is not None else None
    rank = percentile(values, own_value)
    goal_range = goal_text(goal)

    if is_clinician:
        parts = [
            f"n={summary['n']}",
            f"median {format_value(summary['median'], unit)} "
            f"(IQR {format_value(summary['q1'])}–{format_value(summary['q3'])})",
        ]
        if pd.notna(summary["pct_in_range"]):
            parts.append(f"{summary['pct_in_range']:.0f}% at goal")
        if rank is not None:
            parts.append(
                f"this patient {format_value(own_value, unit)}, {rank:.0f}th percentile"
            )
        if goal_range:
            parts.append(f"goal {goal_range}")
        return " · ".join(parts)

    parts = []
    if pd.notna(summary["pct_in_range"]):
        parts.append(
            f"{summary['pct_in_range']:.0f}% of others on this medicine are in the goal range"
            + (f" ({goal_range})." if goal_range else ".")
        )
    if rank is not None:
        parts.append(
            f"Your latest result ({format_value(own_value, unit)}) is higher than about "
            f"{rank:.0f}% of theirs."
        )
    elif own is not None:
        parts.append("You don't have a result since starting this medicine yet.")
    return " ".join(parts)


def _render_filters(
    record: PatientRecord, is_clinician: bool
) -> tuple[int, str | None, tuple[int, int] | None]:
    if not is_clinician:
        return DEFAULT_COHORT_SIZE, None, None

    cols = st.columns([2, 2, 3])
    size = cols[0].segmented_control(
        "Patients to compare",
        COHORT_SIZES,
        default=DEFAULT_COHORT_SIZE,
        key="comparison_size",
    )
    sex = record.patient.get("gender")
    same_sex = cols[1].toggle(
        f"Same sex only ({sex})" if sex else "Same sex only",
        disabled=not sex,
        key="comparison_same_sex",
    )
    age_range = cols[2].slider(
        "Age range", 0, 110, (0, 110), key="comparison_age_range"
    )
    return (
        size or DEFAULT_COHORT_SIZE,
        sex if same_sex else None,
        None if age_range == (0, 110) else age_range,
    )


def render_comparison(
    record: PatientRecord,
    rules: ClinicalRules,
    base_url: str,
    focus_metrics: list[str],
    is_clinician: bool,
) -> None:
    if not focus_metrics:
        st.info("Choose at least one condition in the sidebar to see the comparison.")
        return

    options = _medication_options(record, rules, focus_metrics)
    if options.empty:
        supported = ", ".join(rules.medications["ingredient"].str.capitalize())
        st.info(
            "None of this patient's medications for the selected conditions are covered yet. "
            f"MedLens currently covers: {supported}."
        )
        return

    if not is_clinician:
        st.caption(
            "See how people on the same medicine have done. Other patients are never named; "
            "we only show groups of at least "
            f"{MIN_COHORT_SIZE} people, and everyone responds differently."
        )

    choice = st.selectbox(
        "Medication" if is_clinician else "Medicine",
        options.index,
        format_func=lambda i: options.at[i, "name"],
        key=f"comparison_medication_{record.patient['id']}",
    )
    medication = options.loc[choice]
    size, sex, age_range = _render_filters(record, is_clinician)

    try:
        cohort = cached_cohort(
            base_url, medication["rxnorm"], size, record.patient["id"]
        )
    except FHIRClientError as exc:
        st.error(f"Could not load patients on this medication: {exc}")
        return

    results = filter_results(
        cohort_results(cohort, rules, medication["name"], focus_metrics),
        sex,
        age_range,
    )
    summary = summarize(results)
    patient_count = results["patient_id"].nunique()
    if summary.empty:
        st.info(
            f"Not enough other patients on {medication['name']} with results to compare "
            f"(found {patient_count}; need at least {MIN_COHORT_SIZE} per lab)."
        )
        return

    own = build_scorecard(record, rules, focus_metrics)
    own = own[own["medication"] == medication["name"]]

    age = patient_age(record.patient.get("birth_date"))
    people = results.drop_duplicates("patient_id")
    cols = st.columns(3)
    cols[0].metric(
        "Patients in cohort" if is_clinician else "Others on this medicine",
        patient_count,
    )
    if is_clinician:
        cols[1].metric("Median age", format_value(people["age"].median()))
        cols[2].metric(
            "Female / male",
            " / ".join(str((people["sex"] == s).sum()) for s in ("female", "male")),
        )
        st.caption(
            f"RxNorm {medication['rxnorm']} · this patient is {age if age is not None else '?'} years old. "
            "Each patient's response uses the same before/after windows as the Scorecard."
        )

    comparable = results[results["metric"].isin(summary["metric"])]
    st.plotly_chart(
        verdict_chart(comparable, own, is_clinician), key="comparison_verdicts"
    )
    if not is_clinician:
        st.caption(
            '"Not enough results yet" means that person didn\'t have results from both before and '
            "after starting, so we can't tell how they changed."
        )

    st.subheader(
        "Latest results on this medication" if is_clinician else "Where you stand"
    )
    if not is_clinician:
        st.caption(
            "Each blue dot is another person's latest result since starting this medicine. The red "
            "diamond is yours, and the green band is the goal range."
        )

    columns = st.columns(CHART_COLUMNS)
    for i, (_, row) in enumerate(summary.iterrows()):
        metric_results = comparable[comparable["metric"] == row["metric"]]
        own_row = own[own["metric"] == row["metric"]]
        own_row = own_row.iloc[0] if not own_row.empty else None
        goal = rules.goal_range(row["metric"], record.patient.get("gender"))
        values = metric_results["latest_value"].dropna()
        unit = metric_results["unit"].iloc[0]

        with columns[i % CHART_COLUMNS]:
            fig = distribution_chart(
                values,
                row["metric"],
                unit,
                own_row["latest_value"] if own_row is not None else None,
                goal,
                is_clinician,
            )
            st.plotly_chart(fig, key=f"comparison_{row['metric']}")
            st.caption(_distribution_caption(row, values, own_row, goal, is_clinician))

    if is_clinician:
        with st.expander("Cohort summary"):
            st.dataframe(
                summary.assign(
                    metric=summary["metric"].map(lambda m: metric_label(m, True)),
                    role=summary["role"].str.replace("_", " "),
                ).rename(
                    columns={
                        "pct_in_range": "% at goal",
                        "pct_expected": "% expected response",
                        "n_with_change": "n with before/after",
                    }
                ),
                hide_index=True,
            )
            st.caption(
                "% expected response is the share of patients with before/after readings who improved "
                "(targets) or moved toward the side effect (side effects). Patient identifiers are hidden."
            )

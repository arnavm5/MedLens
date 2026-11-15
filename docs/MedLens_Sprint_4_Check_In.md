# MedLens: Sprint 4 Check-In

Arnav Mittal & Allen Siu

## Accomplishments

Week 2 (Nov 2 – Nov 8) and Week 3 (Nov 9 – Nov 15) of the implementation plan are complete,
apart from the demo video. The clinical rules for the Week 4 Safety Panel (monitoring schedules
and drug interactions) were also written early.

**Arnav Mittal** (estimated hours: TBD)

- Built the clinical rules CSVs (`src/data/clinical_rules/`) from public guidelines, with a source
  on every row:
  - Goal ranges for all eight tracked metrics (2017 ACC/AHA blood pressure guideline, ADA Standards
    of Care 2025, NHLBI ATP III, MedlinePlus), with separate creatinine and HDL ranges by sex.
  - 20 medications across cholesterol, high blood pressure, and diabetes, grouped into 15 drug
    classes, with the expected effect of each class on each metric (target or side effect).
  - Monitoring schedules and drug interactions, ready for the Safety Panel in Week 4.
- Built the rules loader (`src/services/clinical_rules.py`), which checks the CSVs for unknown
  metrics, drug classes, and values when the app starts. Medications are matched by name variations
  so that brand names and the sandbox's misspellings (such as "Simvistatin") are found.
- Built the before/after analysis (`src/services/analysis.py`):
  - Compares readings in the 2 years before a medication started with readings after it had time to
    work (for example, 90 days for A1c and 28 days for blood pressure).
  - Gives each medication and lab pair a verdict: Improved, Worsened, No clear change, Watch,
    Stable, or Not enough data, based on the expected direction and a minimum meaningful change.
  - Adds a Welch t-test p-value when there are enough readings.
  - Fits a segmented regression (statsmodels) to measure the change in level and trend after
    starting, or a simple trend line when there are no readings from before.
- Tested the analysis on all 23 demo patients in the SMART sandbox.

**Allen Siu** (estimated hours: TBD)

- Built the Timeline view (`src/views/timeline.py`): one chart per tracked lab with the goal range
  shaded in green, medication periods shaded behind the readings, a medication bar chart lined up
  with the lab charts, and date range and medication filters. Patients see plain-language labels
  (such as "Average blood sugar (A1c)") and their goal; clinicians also see LOINC codes, reading
  counts, and the raw observation table.
- Built the Scorecard view (`src/views/scorecard.py`): a card for each medication with verdict
  badges and goal-range badges, split into "what it should help" and "things to watch", plus a note
  when other tracked medications started around the same time.
- Built the response charts: readings with the before and after periods shaded, before/after
  averages, and regression trend lines, with a plain-language summary for patients and regression
  statistics for clinicians.
- Tested both views in the patient and clinician modes with demo patients.

## Challenges

- **Most medications started before the first lab on file.** In the sandbox, many patients have
  been on simvastatin or hydrochlorothiazide since the 1970s–1990s, but their labs only start in
  the 2010s. Across the 23 demo patients, only 35 of 149 medication and lab pairs had readings both
  before and after starting. The other 114 show "Not enough data", with the latest reading and a
  trend line from the readings while on the medication. This is the risk noted in our plan, and
  generating Synthea test data with more labs around medication starts is now a priority.
- **Labs are recorded on the day of the prescription.** Synthea records the lab that led to a
  prescription on the same day the drug is prescribed. At first we left that reading out of the
  "before" period, which removed the baseline for most patients. We now count readings on the start
  date as "before".
- **Few readings per patient.** Most labs are yearly or every other year, so before/after periods
  often have only 1–2 readings and the p-values are rarely significant. The app shows these values
  alongside the readings and tells patients when a trend could be due to chance.
- **No goal range for weight.** There is no single goal weight, so weight only shows a trend and
  no goal band. A BMI-based range would need height data, which we have not added.
- **Minimum meaningful change values.** The guidelines give goal ranges but not a "meaningful
  change" for each lab, so we chose these values ourselves (for example, 10 mg/dL for LDL and
  0.3% for A1c). We want our mentor to review them.

No delays to the implementation plan, except for the demo video below.

## Sprint Plans

Scheduled tasks for the next two weeks, from our implementation plan:

**Week 4 (Nov 16 – Nov 22)**

- Record the demo video and review it with our mentor (carried over from Week 3).
- Build the Safety Panel from the monitoring and interaction rules that are already written: due
  and overdue lab checks after starting a drug, and flags for known drug pairings.
- Monitor concurrent medication use (up to 5 ongoing medications).
- Generate Synthea test patients with labs around medication starts so more of the Scorecard can
  be tested.

**Week 5 (Nov 23 – Nov 29)**

- Sprint 4 check-in.
- Build the patient group comparison charts on top of the existing patient-by-medication search,
  and add markers based on the goal ranges.
- The clinician/patient toggle was finished in Week 1. This week we will check that the new views
  use the right wording in each mode.

We plan to ask our mentor to review the minimum change values and the before/after periods before
we build the Safety Panel and Comparison views on top of them.

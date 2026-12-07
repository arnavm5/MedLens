# MedLens

MedLens is a Streamlit web app that loads one patient's record from a FHIR R4 server and shows
how their medications line up with changes in their lab results. It covers three conditions:
high cholesterol, high blood pressure, and diabetes.

It tracks eight lab measures: blood pressure (systolic and diastolic), A1c, glucose, potassium,
creatinine, LDL, HDL, and weight.

## Views

- **Timeline**: one chart per lab, with the goal range shaded and medication periods drawn behind
  the readings. You can limit the date range and choose which medications to show.
- **Scorecard**: a card for each medication. MedLens compares readings from the two years before
  a drug started with readings taken after it had time to work, and gives each medication and lab
  pair a verdict: Improved, Worsened, No clear change, Watch, Stable, or Not enough data.
  Clinicians also see a t-test p-value and a segmented regression of the change in level and
  trend.
- **Safety Panel**: follow-up lab checks for each current medication (Overdue, Not checked since
  starting, Due soon, or Up to date), known drug interactions by severity, two drugs in the same
  class, two drugs that push the same lab the same way, and out-of-range results for labs that a
  current medication affects. It checks up to 5 ongoing medications.
- **Comparison**: this patient's results next to other patients on the same medication, matched
  by RxNorm code. Other patients are never named, and labs with fewer than 3 comparable patients
  are hidden. Clinicians can choose 10, 25, or 50 patients and filter by sex and age.

The sidebar has a Patient/Clinician toggle. Patient mode uses plain language. Clinician mode adds
LOINC and RxNorm codes, statistics, rule sources, and the raw data behind each chart.

## Tech stack

| Area           | Choice                                                                   |
| -------------- | ------------------------------------------------------------------------ |
| Language       | Python 3.11+                                                             |
| UI             | Streamlit                                                                |
| FHIR access    | `requests` against the FHIR R4 REST API                                  |
| Data handling  | pandas, NumPy                                                            |
| Charts         | Plotly                                                                   |
| Statistics     | statsmodels, SciPy                                                       |
| Clinical rules | CSV files (medications, effects, goal ranges, monitoring, interactions)  |
| Hosting        | Streamlit Community Cloud                                                |

There is no database or backend service. All patient data is read directly from FHIR.

## Getting started

```bash
python -m venv .venv
source .venv/bin/activate        # Windows (PowerShell): .venv\Scripts\Activate.ps1
pip install -r requirements.txt
streamlit run src/streamlit_app.py
```

The app opens at http://localhost:8501. Pick a patient from **Demo patients** in the sidebar. The
list holds sandbox patients who were prescribed simvastatin, hydrochlorothiazide, or metformin,
since they have the most relevant history.

## Data source

The app reads from the SMART R4 sandbox (https://r4.smarthealthit.org), a public FHIR server with
synthetic Synthea patients and no authentication. The sidebar shows whether the server can be
reached.

The sandbox data has some limits. Medication requests have no end dates, so MedLens treats each
drug as running from its first prescription to its last. Most lab results end around 2020 and
2021, so most follow-up checks in the Safety Panel show as overdue.

## Project structure

```
src/
  streamlit_app.py           Sidebar, header, and tabs
  services/
    FHIR_client.py           Read-only FHIR client
    clinical_rules.py        Loads and validates the rules CSVs
    analysis.py              Before/after verdicts and regression
    safety.py                Monitoring, interaction, and concurrent medication checks
    comparison.py            Loads other patients on a medication and compares results
  views/                     One module per tab, plus shared labels and chart helpers in common.py
  data/clinical_rules/       Rules CSVs, with a source on every row
```

`FHIR_client.py` reads `Patient`, `MedicationRequest`, `Observation`, and `Condition` resources
and turns them into pandas DataFrames. It only sends `GET` requests. It follows paginated
results, retries when the server is busy, maps the tracked labs to LOINC codes, and combines
repeated prescriptions into one medication period.

The rules in `src/data/clinical_rules/` cover 20 medications in 15 drug classes. They come from
the 2017 ACC/AHA blood pressure guideline, the 2018 AHA/ACC cholesterol guideline, the ADA
Standards of Care in Diabetes 2025, NCEP ATP III, MedlinePlus, and FDA safety communications and
labels. The app checks the CSVs for unknown metrics, drug classes, and values when it starts.

## Team

Arnav Mittal & Allen Siu

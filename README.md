# MediTrack — AI-Assisted Medicine Adherence & Health Monitoring System

> **Diploma in Information Technology — Final-Year Capstone Project**  
> *"MediTrack doesn't just remind patients to take their medicines. It helps caregivers identify when a patient may need attention."*

---

## 1. Project Introduction & Objectives

MediTrack is an AI-assisted web application designed to support medicine adherence for patients, provide transparent health monitoring for caregivers, and proactively anticipate potential reminder non-response events using an explainable Machine Learning pipeline.

### Core Objectives
1. **Dose Management & Scheduling:** Enable caregivers to schedule daily or selected-weekday medication regimens with custom dosages and patient instructions.
2. **Senior-Friendly Interaction:** Provide patients with a high-contrast, accessible interface featuring large buttons for **TAKEN**, **SKIP**, and **SNOOZE** (+10 minutes, max 2 snoozes).
3. **Escalation & Missed Dose Detection:** Automatically escalate reminders at 10, 20, and 30 minutes past the scheduled time. Doses unanswered after 30 minutes are systematically marked as **MISSED**.
4. **Intelligent Predictive Alerts (Scikit-Learn Logistic Regression):**
   - **Proactive Risk Alert:** Triggered prior to reminder windows when the ML model predicts a **high probability (>70%)** of non-response based on 7-day adherence trends, response delays, and regimen load.
   - **Confirmed Missed-Dose Alert:** Triggered immediately when the 30-minute escalation window lapses with no response.
5. **Audited Adherence Analytics:** Adherence percentage is calculated strictly as:
   $$\text{Adherence \%} = \left(\frac{\text{TAKEN Eligible Doses}}{\text{Total Eligible Doses (TAKEN + SKIPPED + MISSED)}}\right) \times 100$$
   *Note: Future and pending doses are excluded from the denominator. Skipped doses are distinguished from missed doses.*

> **Important Clinical Scope:** MediTrack is an adherence behavioral monitoring tool, not a medical diagnostic device or treatment prescription engine. It does not claim physical verification of pill ingestion.

---

## 2. Features by User Role

### A. Patient
- **Registration & Authentication:** Secure sign-up generating a unique Patient Code (e.g., `PT-1001`) to share with caregivers.
- **Daily Dashboard:** Displays today's scheduled medicines, next reminder countdown, 7-day adherence gauge, and lifetime dose breakdown.
- **Accessible Reminder Interface:** Clear medicine names, caregiver instructions, and large interactive buttons:
  - **TAKEN:** Records confirmation, exact timestamp, and response latency.
  - **SKIP:** Allows intentional skips with optional rationale (e.g., nausea, fasting), preserving adherence distinction.
  - **SNOOZE:** Postpones reminder by 10 minutes (limited to maximum 2 snoozes per dose).
- **Dose History:** Audited log with customizable timeframe filters (7, 14, 30, 90 days) and outcome filtering.

### B. Caregiver
- **Dashboard Overview:** Real-time monitoring cards for all linked patients showing current adherence rates, pending doses, and AI risk tiers.
- **Patient Linking:** Connect to patients via unique code with relationship tags (e.g., Nurse, Son/Daughter, Guardian).
- **Prescription & Schedule Management:** Add, edit, and deactivate medicines. Deactivating preserves historical logs while stopping future reminders. Set daily or selected weekday schedules.
- **Two-Tier Alert Center:**
  - Filter by **Proactive Risk** vs. **Confirmed Missed Dose**.
  - Filter by Read / Unread status and acknowledge alerts individually or in bulk.
- **Deep-Dive Patient Details:** On-demand risk recalculation, 7-day vs. lifetime adherence, and recent dose audit trail.

### C. Administrator
- **Operational Metrics:** Registered user counts (patients, caregivers, admins), total medicines, schedules, and dose events.
- **High-Risk Patient Surveillance:** Immediate visibility into patients currently classified in the High Risk tier (>70% miss probability).
- **ML Governance & Performance Center:** Visual Confusion Matrix, Precision, Recall, F1-Score, ROC-AUC, and feature coefficient interpretability ranking.
- **Pipeline Retraining:** One-click model retraining with real-time accuracy and metric updates.
- **Audit Data Export:** Download CSV reports for Users, Dose Reminders, ML Predictions, and Caregiver Alerts.

---

## 3. Technology Stack

- **Backend Framework:** Python 3.11+ / Flask 3.1
- **Database:** SQLite with Flask-SQLAlchemy ORM
- **Authentication:** Flask-Login with Werkzeug PBKDF2 password hashing
- **Machine Learning:** Scikit-learn (L2 Regularized Logistic Regression, ColumnTransformer, StandardScaler, OneHotEncoder)
- **Data Processing:** Pandas, NumPy
- **Model Storage:** Joblib
- **Background Task Scheduling:** APScheduler (BackgroundScheduler)
- **Frontend / UI:** HTML5, CSS3, Bootstrap 5.3, Bootstrap Icons
- **Visual Analytics:** Chart.js
- **Testing:** Pytest / Python unittest

---

## 4. Machine Learning Pipeline & Explainability

### Objective
Estimate the probability $P(\text{Missed}=1)$ that a patient will fail to respond to an upcoming medicine reminder within the 30-minute window.

### Features Utilized
1. `adherence_7d`: Percentage of taken doses over eligible scheduled doses in previous 7 days (float, 0–100).
2. `missed_7d`: Number of unanswered reminders in previous 7 days (integer).
3. `avg_delay_min`: Average response latency in minutes across responded doses (float).
4. `meds_per_day`: Number of active medicines in the patient's daily regimen (integer).
5. `age`: Patient age (integer, imputed with mean if unprovided).
6. `time_of_day`: Slot category (`morning`, `afternoon`, `evening`).
7. `day_of_week`: Day index (0=Monday through 6=Sunday).

### Risk Classification
- **LOW:** Probability $< 0.40$
- **MEDIUM:** $0.40 \le \text{Probability} \le 0.70$
- **HIGH:** $\text{Probability} > 0.70$ *(Automatically triggers a Proactive Caregiver Alert)*

### Graceful Fallback
If a patient has fewer than 3 completed dose records, the system displays:  
`"Insufficient data for prediction (at least 3 completed dose records required)"` instead of generating an unfounded estimate.

---

## 5. Database Schema & Architecture

```
+--------------------+        +-------------------------+        +--------------------+
|       users        | 1    * |    caregiver_patient    | *    1 |       users        |
| (Caregiver/Patient)|<-------| (caregiver_id, pt_id)   |------->| (Patient/Caregiver)|
+--------------------+        +-------------------------+        +--------------------+
          | 1                                                              | 1
          |                                                                |
          | *                                                              | *
+--------------------+        +-------------------------+        +--------------------+
|     medicines      | 1    * |        schedules        | 1    * |  reminder_events   |
| (name, dosage,     |<-------| (time, frequency, days, |<-------| (dose snapshots,   |
|  purpose, active)  |        |  patient_id)            |        |  status, snoozes)  |
+--------------------+        +-------------------------+        +--------------------+
                                                                           | 1
                                                                           |
                                              +----------------------------+----------------------------+
                                              | *                                                       | *
                                     +--------------------+                                    +--------------------+
                                     |    predictions     |                                    |       alerts       |
                                     | (prob, risk_level, |                                    | (PROACTIVE_RISK /  |
                                     |  explanation)      |                                    |  MISSED_DOSE)      |
                                     +--------------------+                                    +--------------------+
```

---

## 6. Installation & Setup Instructions (Windows / VS Code)

### Prerequisites
- Python 3.11 or higher installed (`python --version`)
- Git installed (optional)
- VS Code or preferred IDE

### Step 1: Open Terminal in Project Directory
```powershell
cd "C:\Users\Aditi Thakare\.gemini\antigravity\scratch\meditrack"
```

### Step 2: Create and Activate Virtual Environment
```powershell
# Create virtual environment
python -m venv venv

# Activate on Windows PowerShell
.\venv\Scripts\Activate.ps1

# (If script execution is disabled on PowerShell, run: Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass)
```

### Step 3: Install Dependencies
```powershell
pip install -r requirements.txt
```

### Step 4: Train the ML Model Artifacts
```powershell
python train_model.py
```
*Outputs `ml_artifacts/model.joblib` and `ml_artifacts/metrics.json`.*

### Step 5: Seed the Database with Demo Records
```powershell
python seed_data.py
```

### Step 6: Start the Flask Application
```powershell
python app.py
```
Open your web browser and navigate to: **`http://127.0.0.1:5000`**

---

## 7. Pre-Configured Demo Accounts

| Role | Email | Password | Scenario / Characteristics |
| :--- | :--- | :--- | :--- |
| **System Admin** | `admin@meditrack.org` | `Admin@123` | Full administrative control, ML performance evaluation, CSV export |
| **Caregiver** | `sarah.caregiver@example.com` | `Caregiver@123` | Registered Nurse linked to John, Eleanor, and Robert |
| **Caregiver** | `raj.caregiver@example.com` | `Caregiver@123` | Attending Physician linked to Anita and John |
| **Patient (Low Risk)** | `john.patient@example.com` | `Patient@123` | **High Adherence (~92%)**, Low ML Risk, Metformin & Amlodipine |
| **Patient (Med Risk)** | `eleanor.patient@example.com` | `Patient@123` | **Moderate Adherence (~70%)**, Medium ML Risk, occasional skips |
| **Patient (High Risk)**| `robert.patient@example.com` | `Patient@123` | **Low Adherence (~45%)**, High ML Risk (>70%), triggers proactive alerts |
| **Patient (New Data)** | `anita.patient@example.com` | `Patient@123` | **Brand New Patient (<3 doses)**, tests "Insufficient Data" state |

---

## 8. Running Automated Tests

MediTrack includes a complete suite of unit and integration tests covering authentication, reminder escalation, snoozes, adherence calculation, ML inference, and caregiver authorization.

Execute tests with Pytest:
```powershell
.\venv\Scripts\pytest -v
```

Expected result:
```
tests/test_auth.py::test_user_registration PASSED
tests/test_auth.py::test_login_and_logout PASSED
tests/test_auth.py::test_invalid_login PASSED
tests/test_auth.py::test_role_authorization_protection PASSED
tests/test_ml.py::test_ml_insufficient_data PASSED
tests/test_ml.py::test_ml_prediction_with_sufficient_history PASSED
tests/test_reminders.py::test_generate_daily_reminders PASSED
tests/test_reminders.py::test_snooze_and_max_snoozes PASSED
tests/test_reminders.py::test_dose_taken_and_skipped PASSED
tests/test_reminders.py::test_escalation_and_missed_dose_alert PASSED
tests/test_reminders.py::test_adherence_calculation PASSED
tests/test_routes.py::test_caregiver_linking_patient PASSED
tests/test_routes.py::test_caregiver_unauthorized_patient_access PASSED
tests/test_routes.py::test_manage_medicine_and_schedule_flow PASSED
tests/test_routes.py::test_admin_csv_exports PASSED

====================== 15 passed in 8.34s ======================
```

---

## 9. Limitations & Future Roadmap

1. **Browser Notifications & Web Push:** Currently uses in-app visual and sound cues and caregiver alert feeds. Future versions can integrate Web Push API / Service Workers for background operating system notifications.
2. **Wearable IoT Ingestion Tracking:** Integration with smart blister packs or Bluetooth pill dispensers to supplement patient self-reporting.
3. **SMS & WhatsApp Alerts:** Extension using Twilio or WhatsApp Business API to deliver urgent missed-dose notices directly to caregiver phones.
4. **Multi-Language Accessibility:** Adding localization (Hindi, Marathi, Spanish, etc.) for elderly patients and diverse healthcare settings.

# MediTrack — AI-Assisted Medicine Adherence & Health Monitoring System

> MediTrack doesn't just remind patients to take their medicines. It helps caregivers identify when a patient may need attention.

MediTrack is an AI-assisted web application designed to support medicine adherence among patients, provide caregivers with transparent medication monitoring, and anticipate potential reminder non-response events using Machine Learning.

The system combines medication scheduling, reminder escalation, adherence analytics, predictive risk assessment and caregiver alerts in one platform.

---

## Table of Contents

1. [Project Overview](#1-project-overview)
2. [Objectives](#2-objectives)
3. [Features](#3-features)
4. [Reminder Management and Adherence Calculation](#4-reminder-management-and-adherence-calculation)
5. [Machine Learning Pipeline](#5-machine-learning-pipeline)
6. [Technology Stack](#6-technology-stack)
7. [Database Architecture](#7-database-architecture)
8. [Installation and Setup](#8-installation-and-setup)
9. [Running Automated Tests](#9-running-automated-tests)
10. [Deployment](#10-deployment)
11. [Limitations and Future Enhancements](#11-limitations-and-future-enhancements)
12. [Scope and Disclaimer](#12-scope-and-disclaimer)
13. [Author](#13-author)

---

## 1. Project Overview

Patients, particularly elderly individuals and people managing long-term medication routines, may forget scheduled medicines or fail to respond to reminders. Caregivers may not always be available to monitor these routines continuously.

MediTrack aims to address this challenge through a centralized medication-adherence monitoring platform.

The application provides three user roles:

- **Patient:** Manages daily medicine reminders and records dose responses.
- **Caregiver:** Manages medication schedules, monitors patient adherence and receives alerts.
- **Administrator:** Monitors system activity, evaluates ML performance and manages operational data.

## 2. Objectives

- Enable caregivers to create and manage medication schedules.
- Provide patients with a simple and accessible reminder interface.
- Record TAKEN, SKIP and SNOOZE responses.
- Detect missed doses through a structured reminder escalation process.
- Estimate potential non-response risk using Machine Learning.
- Notify caregivers about proactive risk and confirmed missed doses.
- Maintain auditable medication, prediction and alert histories.
- Provide adherence analytics for patient monitoring.

## 3. Features

### A. Patient Module

- Secure registration and authentication.
- Unique Patient Code for caregiver linking.
- Daily medication dashboard.
- Upcoming reminder countdown.
- Seven-day adherence overview.
- Lifetime dose breakdown.
- Accessible reminder interface with large action buttons.
- TAKEN, SKIP and SNOOZE responses.
- Optional reasons for skipped doses.
- Snooze functionality with a maximum of two snoozes per dose.
- Dose history with date and outcome filters.

### B. Caregiver Module

- Dashboard for all linked patients.
- Patient linking through unique Patient Codes.
- Relationship identification, such as Nurse, Guardian or Son/Daughter.
- Add, edit and deactivate medicines.
- Daily and selected-weekday medication schedules.
- Patient adherence and ML risk monitoring.
- Separate proactive-risk and confirmed-missed-dose alerts.
- Read/unread alert filtering.
- Individual and bulk alert acknowledgement.
- Patient-specific dose history and risk information.
- On-demand risk recalculation.

### C. Administrator Module

- Operational statistics for patients, caregivers and administrators.
- Total medicines, schedules and dose-event monitoring.
- High-risk patient surveillance.
- ML performance evaluation.
- Confusion matrix visualization.
- Precision, Recall, F1-Score and ROC-AUC reporting.
- Feature coefficient interpretability.
- Model retraining functionality.
- CSV exports for users, reminders, predictions and caregiver alerts.

---

## 4. Reminder Management and Adherence Calculation

MediTrack uses a structured reminder-response workflow.

### Dose Response Actions

| Action | System Behaviour |
|---|---|
| TAKEN | Records dose confirmation and response timestamp. |
| SKIP | Records an intentional skipped dose with an optional reason. |
| SNOOZE | Postpones the reminder by 10 minutes. Maximum two snoozes per dose. |
| No Response | Escalates reminders and eventually marks the dose as MISSED. |

### Reminder Escalation

The reminder system follows a 10, 20 and 30-minute escalation sequence.

Doses without a response after the 30-minute window are marked as MISSED, with a corresponding caregiver alert.

### Adherence Calculation

Adherence is calculated using eligible dose outcomes:

**Adherence (%) = (TAKEN Eligible Doses / Total Eligible Doses) × 100**

Where:

**Total Eligible Doses = TAKEN + SKIPPED + MISSED**

- Future and pending doses are excluded from the denominator.
- Skipped doses are distinguished from missed doses.
- Only eligible dose records are included in the calculation.

---

## 5. Machine Learning Pipeline

MediTrack uses a Logistic Regression classification model implemented with Scikit-learn.

### Objective

The model estimates:

`P(Missed = 1)`

This represents the estimated probability that a patient will not respond to an upcoming medicine reminder within the 30-minute response window.

### Input Features

| Feature | Description |
|---|---|
| `adherence_7d` | Patient's seven-day adherence percentage. |
| `missed_7d` | Number of missed reminders in the previous seven days. |
| `avg_delay_min` | Average response latency in minutes. |
| `meds_per_day` | Number of active medicines in the daily regimen. |
| `age` | Patient age, with mean imputation when unavailable. |
| `time_of_day` | Morning, afternoon or evening. |
| `day_of_week` | Day index, Monday = 0 through Sunday = 6. |

### Risk Classification

| Risk Level | Predicted Probability |
|---|---|
| LOW | Below 40% |
| MEDIUM | 40% to 70%, inclusive |
| HIGH | Above 70% |

A HIGH classification can trigger a proactive caregiver alert.

### Insufficient Data Handling

The system avoids generating an unsupported prediction when fewer than three completed dose records are available.

Instead, it displays:

`Insufficient data for prediction (at least 3 completed dose records required)`

### ML Pipeline Components

- Logistic Regression with L2 regularization.
- ColumnTransformer.
- StandardScaler.
- OneHotEncoder.
- Pandas and NumPy for data processing.
- Joblib for model artifact storage.

The administrator can view model performance metrics and retrain the model.

---

## 6. Technology Stack

| Component | Technology |
|---|---|
| Programming Language | Python 3.11+ |
| Backend Framework | Flask 3.1 |
| ORM | Flask-SQLAlchemy |
| Local Database | SQLite |
| Production Database | Neon PostgreSQL |
| Authentication | Flask-Login |
| Password Security | Werkzeug password hashing |
| Machine Learning | Scikit-learn |
| Data Processing | Pandas, NumPy |
| Model Storage | Joblib |
| Background Scheduling | APScheduler |
| Frontend | HTML5, CSS3, JavaScript |
| UI Framework | Bootstrap 5.3 |
| Icons | Bootstrap Icons |
| Visual Analytics | Chart.js |
| Testing | Pytest / Python unittest |
| Application Server | Gunicorn |
| Deployment | Render |
| Version Control | Git and GitHub |

---

## 7. Database Architecture

MediTrack uses a relational database structure to manage users, medication schedules, dose records, predictions and caregiver alerts.

### Main Database Entities

| Entity | Description |
|---|---|
| `users` | Stores patient, caregiver and administrator accounts. |
| `caregiver_patient` | Maintains relationships between caregivers and patients. |
| `medicines` | Stores medicine details and active status. |
| `schedules` | Stores medication timings, frequency and selected weekdays. |
| `reminder_events` | Stores dose snapshots, response statuses and snooze records. |
| `predictions` | Stores ML prediction probabilities, risk levels and explanations. |
| `alerts` | Stores proactive-risk and confirmed-missed-dose alerts. |

### Database Relationships

The database structure connects users to their medicines and schedules, schedules to reminder events, and reminder events to related predictions and caregiver alerts.

The application uses SQLite for local development and Neon PostgreSQL for the deployed environment.

---

## 8. Installation and Setup

### Prerequisites

- Python 3.11 or higher.
- Git (optional).
- VS Code or another Python-compatible IDE.

### Step 1: Clone the Repository

```bash
git clone https://github.com/aditithakare2008/MediTrack.git
cd MediTrack
```

Alternatively, download the repository as a ZIP file and extract it.

### Step 2: Create a Virtual Environment

For Windows:

```bash
python -m venv .venv
```

Activate it in Command Prompt:

```cmd
.venv\Scripts\activate
```

For PowerShell:

```powershell
.\.venv\Scripts\Activate.ps1
```

If script execution is disabled in PowerShell, run:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

Then activate the environment again.

### Step 3: Install Dependencies

```bash
pip install -r requirements.txt
```

### Step 4: Configure Environment Variables

Create a local `.env` file using the provided `.env.example` template.

Configure the required application settings, including:

- `SECRET_KEY`
- `DATABASE_URL`
- `TIMEZONE`

For local development, the database can use SQLite.

Do not upload `.env` files, database passwords or secret keys to GitHub.

### Step 5: Prepare the Database and ML Model

Follow the database initialization and model-training instructions provided by the current project files.

For local development, initialize the database using the application's supported database initialization command.

Train the ML model if the required model artifacts are not already available:

```bash
python train_model.py
```

The training process generates the model artifacts:

- `ml_artifacts/model.joblib`
- `ml_artifacts/metrics.json`

### Step 6: Start the Application

```bash
python app.py
```

Open the application in your browser:

`http://127.0.0.1:5000`

---

## 9. Running Automated Tests

MediTrack includes automated tests covering authentication, role-based access, reminder management, adherence calculations, ML predictions and caregiver authorization.

Run the test suite:

```cmd
.venv\Scripts\python.exe -m pytest -v
```

### Latest Recorded Test Result

**26 tests passed**

The test suite covers:

- User registration and authentication.
- Login and logout.
- Role-based access protection.
- ML prediction and insufficient-data handling.
- Reminder generation and escalation.
- Snooze limits.
- TAKEN and SKIP responses.
- Adherence calculations.
- Caregiver-patient linking.
- Unauthorized patient access protection.
- Medicine and schedule management.
- Administrator CSV exports.

---

## 10. Deployment

The project source code is maintained on GitHub, and the application is being deployed using Render.

### Deployment Architecture

| Component | Service |
|---|---|
| Source Code | GitHub |
| Web Application | Render |
| Production Database | Neon PostgreSQL |
| Backend Framework | Flask |
| Application Server | Gunicorn |

**GitHub Repository:**  
https://github.com/aditithakare2008/MediTrack

The deployed application requires appropriate environment variables, including the production database URL and a secure secret key.

**Deployment Note:** The free hosting configuration is intended for demonstration and evaluation. Free services may sleep during inactivity, and background reminder scheduling is not guaranteed to operate continuously.

---

## 11. Limitations and Future Enhancements

Potential future improvements include:

1. **Browser Push Notifications:** Integration with Service Workers and the Web Push API for background operating-system notifications.
2. **Wearable and IoT Integration:** Smart pill dispensers and connected medication devices.
3. **SMS and WhatsApp Alerts:** Additional caregiver notification channels.
4. **Multilingual Accessibility:** Support for Hindi, Marathi and other languages.
5. **Improved Deployment Reliability:** Dedicated background workers and dependable notification infrastructure.

---

## 12. Scope and Disclaimer

MediTrack is a medicine-adherence behavioral monitoring and reminder-support system.

- It is not a medical diagnostic device.
- It does not prescribe medicines or recommend treatment changes.
- It does not verify whether a patient has physically swallowed a medicine.
- Dose confirmations are based on patient-recorded responses.
- ML predictions are estimates of potential non-response, not medical conclusions.

The application should not replace professional medical advice or dependable clinical medication-monitoring arrangements.

---

## 13. Author

**Aditi Thakare**

Information Technology  
Government Polytechnic Nagpur

GitHub: [@aditithakare2008](https://github.com/aditithakare2008)

---

*Developed to explore the application of web technologies, Machine Learning and data-driven monitoring in medicine-adherence support.*

import os
import json
from pathlib import Path
import numpy as np
import pandas as pd
from sklearn.model_selection import train_test_split
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler, OneHotEncoder
from sklearn.compose import ColumnTransformer
from sklearn.pipeline import Pipeline
from sklearn.metrics import (
    accuracy_score, precision_score, recall_score, f1_score,
    confusion_matrix, roc_auc_score
)
import joblib

ARTIFACTS_DIR = Path(__file__).resolve().parent / 'ml_artifacts'
ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)

MODEL_FILE = ARTIFACTS_DIR / 'model.joblib'
METRICS_FILE = ARTIFACTS_DIR / 'metrics.json'

NUMERICAL_FEATURES = ['adherence_7d', 'missed_7d', 'avg_delay_min', 'meds_per_day', 'age']
CATEGORICAL_FEATURES = ['time_of_day', 'day_of_week']
FEATURE_COLUMNS = NUMERICAL_FEATURES + CATEGORICAL_FEATURES

def generate_synthetic_adherence_dataset(num_samples=1200, random_state=42):
    """
    Generates a realistic synthetic demonstration dataset for training
    and evaluating the medicine reminder missed-response predictor.
    
    Target: 1 if patient failed to respond within 30 min (MISSED), 0 if TAKEN/SKIPPED.
    """
    np.random.seed(random_state)
    
    # 1. Age: 25 to 88 years
    age = np.random.normal(62, 14, num_samples).clip(22, 90).astype(int)
    
    # 2. Number of scheduled medicines: 1 to 8
    meds_per_day = np.random.choice([1, 2, 3, 4, 5, 6], size=num_samples, p=[0.2, 0.3, 0.25, 0.15, 0.07, 0.03])
    
    # 3. 7-day adherence: beta distribution skewed towards higher adherence
    adherence_7d = (np.random.beta(5, 2, num_samples) * 100).round(1)
    
    # 4. Missed responses in past 7 days: correlated with low adherence
    missed_7d = np.zeros(num_samples, dtype=int)
    for i in range(num_samples):
        if adherence_7d[i] < 50:
            missed_7d[i] = np.random.choice([3, 4, 5, 6])
        elif adherence_7d[i] < 75:
            missed_7d[i] = np.random.choice([1, 2, 3])
        elif adherence_7d[i] < 90:
            missed_7d[i] = np.random.choice([0, 1, 2], p=[0.6, 0.3, 0.1])
        else:
            missed_7d[i] = np.random.choice([0, 1], p=[0.92, 0.08])
            
    # 5. Average response delay in minutes (0 to 28)
    avg_delay_min = np.clip(
        (100 - adherence_7d) * 0.25 + np.random.normal(4, 3, num_samples), 0, 28
    ).round(1)
    
    # 6. Time of day
    time_of_day = np.random.choice(['morning', 'afternoon', 'evening'], size=num_samples, p=[0.45, 0.25, 0.30])
    
    # 7. Day of week (0=Mon ... 6=Sun)
    day_of_week = np.random.choice([0, 1, 2, 3, 4, 5, 6], size=num_samples)
    
    # Latent log-odds of missing the reminder based on behavioral factors
    # Low adherence, multiple past misses, long delay, evening doses, and weekends increase risk
    evening_boost = np.where(time_of_day == 'evening', 0.65, 0.0)
    weekend_boost = np.where(day_of_week >= 5, 0.45, 0.0)
    polypharmacy_boost = np.where(meds_per_day >= 4, 0.4, 0.0)
    
    z = (
        -2.3
        - 0.045 * (adherence_7d - 75)
        + 0.55 * missed_7d
        + 0.08 * avg_delay_min
        + evening_boost
        + weekend_boost
        + polypharmacy_boost
        + 0.015 * (age - 55)
        + np.random.normal(0, 0.4, num_samples)
    )
    
    prob_missed = 1.0 / (1.0 + np.exp(-z))
    target_missed = (np.random.rand(num_samples) < prob_missed).astype(int)
    
    df = pd.DataFrame({
        'adherence_7d': adherence_7d,
        'missed_7d': missed_7d,
        'avg_delay_min': avg_delay_min,
        'meds_per_day': meds_per_day,
        'age': age,
        'time_of_day': time_of_day,
        'day_of_week': day_of_week,
        'missed_target': target_missed
    })
    
    return df

def build_ml_pipeline():
    """Constructs preprocessing and Logistic Regression pipeline."""
    preprocessor = ColumnTransformer(
        transformers=[
            ('num', StandardScaler(), NUMERICAL_FEATURES),
            ('cat', OneHotEncoder(handle_unknown='ignore', sparse_output=False), CATEGORICAL_FEATURES)
        ]
    )
    
    pipeline = Pipeline(steps=[
        ('preprocessor', preprocessor),
        ('classifier', LogisticRegression(class_weight='balanced', max_iter=1000, random_state=42))
    ])
    
    return pipeline

def train_and_evaluate(df=None, is_synthetic=True):
    """Trains the model, evaluates metrics, and saves model artifacts."""
    if df is None:
        print("Generating synthetic demonstration dataset...")
        df = generate_synthetic_adherence_dataset(num_samples=1500)
        is_synthetic = True
        
    X = df[FEATURE_COLUMNS]
    y = df['missed_target']
    
    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.20, random_state=42, stratify=y
    )
    
    pipeline = build_ml_pipeline()
    pipeline.fit(X_train, y_train)
    
    # Predictions on test set
    y_pred = pipeline.predict(X_test)
    y_proba = pipeline.predict_proba(X_test)[:, 1]
    
    # Evaluation metrics
    acc = float(accuracy_score(y_test, y_pred))
    prec = float(precision_score(y_test, y_pred, zero_division=0))
    rec = float(recall_score(y_test, y_pred, zero_division=0))
    f1 = float(f1_score(y_test, y_pred, zero_division=0))
    auc = float(roc_auc_score(y_test, y_proba))
    cm = confusion_matrix(y_test, y_pred).tolist()
    
    # Extract feature names & coefficients for explainability
    preprocessor = pipeline.named_steps['preprocessor']
    classifier = pipeline.named_steps['classifier']
    
    cat_feature_names = preprocessor.named_transformers_['cat'].get_feature_names_out(CATEGORICAL_FEATURES).tolist()
    all_feature_names = NUMERICAL_FEATURES + cat_feature_names
    coefficients = classifier.coef_[0].tolist()
    
    feature_importance = [
        {'feature': name, 'weight': round(float(coef), 4)}
        for name, coef in sorted(zip(all_feature_names, coefficients), key=lambda x: abs(x[1]), reverse=True)
    ]
    
    metrics = {
        'model_name': 'Logistic Regression (L2 Regularized)',
        'model_version': 'logreg_v1.0',
        'is_synthetic_data': is_synthetic,
        'dataset_size': len(df),
        'train_samples': len(X_train),
        'test_samples': len(X_test),
        'positive_ratio': float(round(y.mean(), 3)),
        'accuracy': round(acc, 4),
        'precision': round(prec, 4),
        'recall': round(rec, 4),
        'f1_score': round(f1, 4),
        'roc_auc': round(auc, 4),
        'confusion_matrix': {
            'true_negative': cm[0][0],
            'false_positive': cm[0][1],
            'false_negative': cm[1][0],
            'true_positive': cm[1][1]
        },
        'feature_importance': feature_importance,
        'evaluation_summary': (
            f"Trained on {len(df)} samples with {acc*100:.1f}% accuracy, "
            f"{prec*100:.1f}% precision, {rec*100:.1f}% recall, and {f1*100:.1f}% F1-score."
        )
    }
    
    # Save artifacts
    joblib.dump(pipeline, MODEL_FILE)
    with open(METRICS_FILE, 'w') as f:
        json.dump(metrics, f, indent=2)
        
    print("=" * 60)
    print("MediTrack ML Model Training Completed Successfully")
    print(f"Artifacts saved to: {ARTIFACTS_DIR}")
    print(f"Accuracy:  {acc:.4f}")
    print(f"Precision: {prec:.4f}")
    print(f"Recall:    {rec:.4f}")
    print(f"F1-Score:  {f1:.4f}")
    print(f"ROC-AUC:   {auc:.4f}")
    print(f"Confusion Matrix: {cm}")
    print("=" * 60)
    
    return pipeline, metrics

if __name__ == '__main__':
    train_and_evaluate()

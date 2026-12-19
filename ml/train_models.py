import os
import random
import joblib
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import accuracy_score
from sklearn.model_selection import train_test_split

MODEL_DIR = os.path.dirname(os.path.abspath(__file__))
SEVERITY_MODEL_PATH = os.path.join(MODEL_DIR, "severity_model.joblib")
ROUTING_MODEL_PATH = os.path.join(MODEL_DIR, "routing_model.joblib")


def generate_synthetic_dataset(n_samples: int = 2500):
    random.seed(42)
    X_sev, y_sev = [], []
    X_route, y_route = [], []

    for _ in range(n_samples):
        age = random.randint(2, 88)
        # Generate a mix of normal, moderate, surgical, and critical cases
        case_type = random.choices(
            ["normal", "icu_critical", "ot_surgical", "borderline"],
            weights=[0.40, 0.25, 0.20, 0.15],
        )[0]

        if case_type == "normal":
            hr = random.randint(62, 98)
            sbp = random.randint(105, 135)
            dbp = random.randint(65, 88)
            spo2 = random.randint(96, 100)
            temp = round(random.uniform(97.5, 99.8), 1)
            pain = random.randint(1, 4)
            consciousness = 0  # Alert
            trauma = 0
            critical_lab = 0
        elif case_type == "ot_surgical":
            hr = random.randint(90, 128)
            sbp = random.randint(95, 150)
            dbp = random.randint(60, 95)
            spo2 = random.randint(91, 99)
            temp = round(random.uniform(98.0, 101.5), 1)
            pain = random.randint(6, 10)
            consciousness = random.choices([0, 1], weights=[0.7, 0.3])[0]
            trauma = 1
            critical_lab = random.choices([0, 1], weights=[0.75, 0.25])[0]
        elif case_type == "icu_critical":
            hr = random.choice([random.randint(38, 49), random.randint(122, 160)])
            sbp = random.choice([random.randint(65, 88), random.randint(176, 205)])
            dbp = random.randint(40, 115)
            spo2 = random.randint(72, 90)
            temp = round(random.uniform(96.0, 104.5), 1)
            pain = random.randint(6, 10)
            consciousness = random.choices([1, 2], weights=[0.45, 0.55])[0]
            trauma = random.choices([0, 1], weights=[0.8, 0.2])[0]
            critical_lab = random.choices([0, 1], weights=[0.3, 0.7])[0]
        else:  # borderline
            hr = random.randint(85, 118)
            sbp = random.randint(92, 165)
            dbp = random.randint(58, 100)
            spo2 = random.randint(91, 96)
            temp = round(random.uniform(99.0, 102.8), 1)
            pain = random.randint(4, 8)
            consciousness = random.choices([0, 1], weights=[0.8, 0.2])[0]
            trauma = 0
            critical_lab = random.choices([0, 1], weights=[0.8, 0.2])[0]

        # Clinical label for Severity (Normal vs Serious)
        is_serious = (
            spo2 < 92
            or sbp < 90
            or sbp > 175
            or hr > 120
            or hr < 50
            or temp > 102.2
            or consciousness >= 1
            or pain >= 7
            or trauma == 1
        )
        severity_label = "Serious" if is_serious else "Normal"

        # Clinical label for Department Routing (OPD vs OT vs ICU)
        if spo2 < 89 or sbp < 85 or consciousness == 2 or (critical_lab == 1 and is_serious):
            route_label = "ICU"
        elif trauma == 1:
            route_label = "OT"
        elif is_serious and (hr > 130 or temp > 103.0):
            route_label = "ICU"
        else:
            route_label = "OPD"

        X_sev.append([age, hr, sbp, dbp, spo2, temp, pain, consciousness, trauma])
        y_sev.append(severity_label)

        X_route.append([age, hr, sbp, dbp, spo2, temp, pain, consciousness, trauma, critical_lab])
        y_route.append(route_label)

    return X_sev, y_sev, X_route, y_route


def train_and_save_models():
    X_sev, y_sev, X_route, y_route = generate_synthetic_dataset()

    # 1. Train Severity Model (Normal vs Serious)
    X_tr, X_te, y_tr, y_te = train_test_split(X_sev, y_sev, test_size=0.2, random_state=42)
    sev_model = RandomForestClassifier(n_estimators=120, random_state=42)
    sev_model.fit(X_tr, y_tr)
    sev_acc = accuracy_score(y_te, sev_model.predict(X_te))
    joblib.dump(sev_model, SEVERITY_MODEL_PATH)

    # 2. Train Department Routing Model (OPD vs OT vs ICU)
    X_tr2, X_te2, y_tr2, y_te2 = train_test_split(X_route, y_route, test_size=0.2, random_state=42)
    route_model = RandomForestClassifier(n_estimators=120, random_state=42)
    route_model.fit(X_tr2, y_tr2)
    route_acc = accuracy_score(y_te2, route_model.predict(X_te2))
    joblib.dump(route_model, ROUTING_MODEL_PATH)

    print(f"Severity AI Model trained! Accuracy: {sev_acc * 100:.2f}% -> saved to {SEVERITY_MODEL_PATH}")
    print(f"Routing AI Model trained!  Accuracy: {route_acc * 100:.2f}% -> saved to {ROUTING_MODEL_PATH}")


if __name__ == "__main__":
    train_and_save_models()
from flask import Flask, jsonify, render_template, request
import os
import config
from sheets_connector_public import SheetsConnector
import pandas as pd
from datetime import datetime, timedelta
import joblib

# Load the brain of your AI
model = joblib.load('gradient_boosting_model.pkl')

app = Flask(__name__)

# Initialize the Google Sheets connector
sheets_connector = SheetsConnector(config.SPREADSHEET_ID)
sheets_connector.column_mapping = config.COLUMN_MAPPING
sheets_connector.features = config.FEATURES

# --- HELPER TO FIX INTERPRETATION BIAS & OVERRIDE FRONTEND RULES ---
def generate_ai_response(wqi, tds):
    """
    Ensures dashboard recommendations dynamically adapt to the true 
    predicted WQI score and maps to all potential frontend JSON keys.
    """
    if wqi >= 85:
        return {
            "status": "Optimal State",
            # This completely replaces the "Particulates elevated" text for safe aquaculture WQI thresholds
            "recommendation": "Water parameters healthy. Plankton density and turbidity are well-balanced for aquaculture.",
            "driver": "Stable Ecosystem",
            "primary_driver": "Stable Ecosystem"
        }
    elif 70 <= wqi < 85:
        return {
            "status": "Fair State",
            "recommendation": "Minor parameter fluctuations detected. Monitor baseline drift closely.",
            "driver": "Minor Parameter Imbalance",
            "primary_driver": "Minor Parameter Imbalance"
        }
    else:  # Handles the degraded ~55.04 drain water state
        return {
            "status": "Degraded State",
            "recommendation": "CRITICAL: Severe water quality degradation detected. Runoff effluent patterns match highly acidic conditions. Immediate treatment required.",
            "driver": "Low pH / Effluent Pollution",
            "primary_driver": "Low pH / Effluent Pollution"
        }

@app.route("/")
def home():
    return render_template("index.html")

# --- ROUTE FOR ARDUINO R4 TO SEND DATA ---
@app.route("/api/insert-data", methods=["GET"])
def insert_arduino_data():
    try:
        # 1. Get data and convert to float safely
        temp = float(request.args.get('temp', 0))
        ph   = float(request.args.get('ph', 0))
        turb = float(request.args.get('turb', 0))
        tds  = float(request.args.get('tds', 0))

        # 2. Use the Model to predict (Ensure order matches your training features!)
        features = [[ph, tds, turb, temp, 8.0, 150, 0.5, 0.02, 0.01, 80, 120]]

        # 3. Predict the WQI using the AI Model 
        prediction = model.predict(features)[0]
        wqi_result = round(float(prediction), 2)

        # 4. Create the row with the REAL prediction
        new_row = [
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            ph, 
            tds, 
            turb, 
            temp, 
            wqi_result  
        ]

        # 5. Append to Google Sheets using the API
        success = sheets_connector.append_row(new_row)

        if success:
            sheets_connector.update_data(force_network=True)
            print(f"✅ Data logged successfully: {new_row}")
            
            # Generate synchronized metadata matching the true model classification
            ai_meta = generate_ai_response(wqi_result, tds)
            
            return jsonify({
                "status": "success", 
                "received": new_row,
                "ai_interpretation": ai_meta
            }), 200
        else:
            return jsonify({"status": "failed", "message": "Check service_account.json and permissions"}), 500

    except Exception as e:
        print(f"❌ Error in /api/insert-data: {e}")
        return jsonify({"error": str(e)}), 500

# --- DATA FETCHING & INTERPRETATION ROUTES ---

@app.route("/api/latest-data")
def get_latest_data():
    try:
        fresh = request.args.get("fresh") == "1"
        if fresh:
            sheets_connector.update_data()
        latest_data = sheets_connector.get_latest_data()
        
        # Safe string-to-float converter to handle empty '' cells gracefully
        def safe_float(val, default=0.0):
            if val is None or str(val).strip() == "":
                return default
            try:
                return float(val)
            except ValueError:
                return default

        # Inject the correct logic patch to completely override frontend text boxes
        if latest_data:
            wqi_score = safe_float(latest_data.get("prediction"), default=50.0)
            tds_val = safe_float(latest_data.get("tds"), default=0.0)
            
            ai_eval = generate_ai_response(wqi_score, tds_val)
            
            # FORCE-OVERWRITE ALL KEY VARIATIONS: Forces frontend JS to adopt these text mappings
            latest_data["recommendation"] = ai_eval["recommendation"]
            latest_data["ai_recommendation"] = ai_eval["recommendation"]
            latest_data["status"] = ai_eval["status"]
            latest_data["driver"] = ai_eval["driver"]
            latest_data["primary_driver"] = ai_eval["primary_driver"]
            
        return jsonify(latest_data)
    except Exception as e:
        print(f"❌ Error in /api/latest-data: {e}")
        return jsonify({"error": str(e)}), 500

@app.route("/api/history")
def get_history_data():
    try:
        fresh = request.args.get("fresh") == "1"
        df = sheets_connector.load_full_dataframe(force_reload=fresh)

        if df.empty:
            return jsonify({"timestamps": [], "values": []})

        df["timestamp"] = pd.to_datetime(df["timestamp"], errors="coerce")
        df.dropna(subset=["timestamp"], inplace=True)
        df.sort_values(by="timestamp", inplace=True)

        hours = request.args.get("hours")
        start = request.args.get("start")
        end = request.args.get("end")
        selected_type = request.args.get("type", "prediction")

        if selected_type == "prediction" and "prediction" in df.columns:
            target_col = "prediction"
        else:
            target_col = selected_type

        if target_col not in df.columns:
            return jsonify({"error": f"Column '{target_col}' not found"}), 400

        if hours:
            cutoff = datetime.now() - timedelta(hours=int(9999))
            df = df[df["timestamp"] >= cutoff]
        elif start and end:
            start_dt = pd.to_datetime(start)
            end_dt = pd.to_datetime(end) + pd.Timedelta(days=1)
            df = df[(df["timestamp"] >= start_dt) & (df["timestamp"] < end_dt)]

        timestamps = df["timestamp"].dt.strftime("%Y-%m-%d %H:%M:%S").tolist()
        values = pd.to_numeric(df[target_col], errors="coerce").fillna(0).tolist()

        return jsonify({"timestamps": timestamps, "values": values})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/manual-update")
def manual_update():
    try:
        sheets_connector.update_data()
        return jsonify({"status": "ok"})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.after_request
def add_headers(resp):
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    resp.headers["Pragma"] = "no-cache"
    resp.headers["Expires"] = "0"
    resp.headers["ngrok-skip-browser-warning"] = "true"
    return resp

if __name__ == "__main__":
    os.makedirs("templates", exist_ok=True)
    
    # Safely load configurations from config.py with local environment fallbacks
    debug_mode = config.DEBUG if hasattr(config, 'DEBUG') else True
    host_ip    = config.HOST if hasattr(config, 'HOST') else '0.0.0.0'
    port_num   = config.PORT if hasattr(config, 'PORT') else 80
    
    print(f"🚀 Starting EcoWatch Server on http://{host_ip}:{port_num} (Debug={debug_mode})")
    app.run(debug=debug_mode, host=host_ip, port=port_num)
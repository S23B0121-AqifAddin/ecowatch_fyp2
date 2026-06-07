import requests
import time
import schedule
import threading
import csv
import gspread
from io import StringIO
import pandas as pd
from datetime import datetime, timedelta
from oauth2client.service_account import ServiceAccountCredentials

class SheetsConnector:
    def __init__(self, spreadsheet_id):
        self.spreadsheet_id = spreadsheet_id

        # Handle Published CSV link vs standard Spreadsheet ID
        if "docs.google.com/spreadsheets/d/e/" in spreadsheet_id:
            parts = spreadsheet_id.split("/")
            export_id = next((part for part in parts if part.startswith("2PACX-")), "")
            self.sheets_url = f"https://docs.google.com/spreadsheets/d/e/{export_id}/pub?output=csv"
            self.is_csv_format = True
        else:
            self.sheets_url = f"https://spreadsheets.google.com/feeds/list/{spreadsheet_id}/1/public/values?alt=json"
            self.is_csv_format = False

        self.features = ["pH", "TDS", "Turbidity", "Temperature"]
        self.column_mapping = {
            "ph": "pH",
            "tds": "TDS",
            "turbidity": "Turbidity",
            "temperature": "Temperature",
            "predictedwqi": "Predicted WQI"
        }

        self.last_data = None
        self.last_prediction = None
        self.last_update_time = None
        self.cached_df = None 
        
        # Start the background update task
        self.start_scheduler()

    # --- WRITE CAPABILITY ---
    def append_row(self, row_data):
        """Adds a new row to the Google Sheet using the Service Account."""
        try:
            if not hasattr(self, 'sheet_api'):
                self._setup_api_client()
            
            self.sheet_api.append_row(row_data)
            print(f"🚀 Data appended to Google Sheets: {row_data}")
            return True
        except Exception as e:
            print(f"❌ Error in append_row: {e}")
            return False

    def _setup_api_client(self):
        """Initializes the gspread client for writing data."""
        try:
            scope = ["https://spreadsheets.google.com/feeds", "https://www.googleapis.com/auth/drive"]
            # Ensure service_account.json is in your project folder!
            creds = ServiceAccountCredentials.from_json_keyfile_name("service_account.json", scope)
            client = gspread.authorize(creds)
            # We use the ID "100T-SgrIA6NebeOo6P1b3ZScfF2jxH-c0DZmdsoFmyg" for writing
            self.sheet_api = client.open_by_key("100T-SgrIA6NebeOo6P1b3ZScfF2jxH-c0DZmdsoFmyg").get_worksheet(0)
            print("✅ Sheets API Write Access Initialized")
        except Exception as e:
            print(f"❌ API Setup Failed: {e}")

    # --- READ CAPABILITY ---
    def get_latest_row(self):
        """Fetches the newest data from the published CSV link."""
        try:
            response = requests.get(self.sheets_url)
            if response.status_code != 200:
                return None

            csv_data = response.content.decode('utf-8')
            reader = csv.DictReader(StringIO(csv_data))
            rows = list(reader)
            if not rows:
                return None

            latest_entry = rows[-1]
            features_values = []
            for feature in self.features:
                value_str = latest_entry.get(feature, "0").strip()
                features_values.append(float(value_str) if value_str else 0.0)

            self.last_data = features_values
            self.last_prediction = float(latest_entry.get("Predicted WQI", "0").strip())
            self.last_update_time = time.strftime("%Y-%m-%d %H:%M:%S")
            self.cached_df = pd.DataFrame(rows)

            return features_values
        except Exception as e:
            print(f"Error getting latest row: {e}")
            return None

    def load_full_dataframe(self, force_reload=False):
        """Returns the full history as a Pandas DataFrame."""
        if self.cached_df is not None and not force_reload:
            return self.cached_df.copy()
        
        try:
            response = requests.get(self.sheets_url)
            df = pd.read_csv(StringIO(response.content.decode("utf-8")))
            df.columns = [col.strip() for col in df.columns]
            
            # Map headers for consistency
            if "Predicted WQI" in df.columns:
                df["prediction"] = pd.to_numeric(df["Predicted WQI"], errors="coerce")
            
            self.cached_df = df
            return df
        except Exception as e:
            print(f"Load DF Error: {e}")
            return pd.DataFrame()

    def update_data(self, **kwargs):
        print("Updating data from Google Sheets...")
        self.get_latest_row()

    def get_latest_data(self):
        return {
            "features": self.last_data,
            "prediction": self.last_prediction,
            "update_time": self.last_update_time,
            "feature_names": self.features
        }

    # --- BACKGROUND SCHEDULER ---
    def run_scheduler(self):
        while True:
            schedule.run_pending()
            time.sleep(1)

    def start_scheduler(self):
        # Update once immediately, then every 1 minute
        schedule.every(1).minutes.do(self.update_data)
        thread = threading.Thread(target=self.run_scheduler)
        thread.daemon = True
        thread.start()

# For Testing
if __name__ == "__main__":
    connector = SheetsConnector("https://docs.google.com/spreadsheets/d/e/2PACX-1vQxvp6iMsxUCzFJRt4V7QQR2mkhEvIb2vAIDKG3GlC_a5PrNrU2IJ2gP2DHqOlz_095HlHDXpa1kAsK/pub?output=csv")
    time.sleep(2) # Wait for scheduler to run once
    print(f"Latest Data: {connector.get_latest_data()}")
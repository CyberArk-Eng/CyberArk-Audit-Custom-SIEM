import os
import sys
import time
import requests
import logging
from datetime import datetime, timedelta, timezone
from dotenv import load_dotenv
from requests.auth import HTTPBasicAuth
from oauthlib.oauth2 import BackendApplicationClient
from requests_oauthlib import OAuth2Session
from db_manager import DBManager

# Initialize logging to stdout for NSSM capture
logging.basicConfig(
    level=logging.INFO, 
    format='%(asctime)s - %(levelname)s - %(message)s', 
    stream=sys.stdout
)

# Load environment variables from .env file
load_dotenv()

def validate_config():
    """Validates that all required environment variables are present."""
    required = [
        'CYBERARK_TENANT_ID', 'CYBERARK_CLIENT_ID', 'CYBERARK_CLIENT_SECRET',
        'CYBERARK_APP_NAME', 'CYBERARK_AUDIT_URL', 'CYBERARK_API_KEY'
    ]
    missing = [var for var in required if not os.getenv(var)]
    if missing:
        logging.critical(f"Missing configuration variables in .env: {', '.join(missing)}")
        sys.exit(1)

class CyberArkPuller:
    def __init__(self, db_manager):
        self.db = db_manager
        self.access_token = None
        
        # TCP Connection Pooling: Reuses the underlying socket for all requests
        self.session = requests.Session()
        
        # System Footprint: (10s connect timeout, 30s read timeout) prevents infinite hanging
        self.timeout = (10, 30)
        
        # Internalize configuration
        self.tenant_id = os.getenv('CYBERARK_TENANT_ID')
        self.client_id = os.getenv('CYBERARK_CLIENT_ID')
        self.client_secret = os.getenv('CYBERARK_CLIENT_SECRET')
        self.app_name = os.getenv('CYBERARK_APP_NAME')
        self.audit_url = os.getenv('CYBERARK_AUDIT_URL')
        self.api_key = os.getenv('CYBERARK_API_KEY')
        
        self.token_url = f"https://{self.tenant_id}.id.cyberark.cloud/oauth2/token/{self.app_name}"
        self.scope = 'isp.audit.events:read'
        self.page_size = 500

    def authenticate(self):
        logging.info("Requesting new OAuth2 access token...")
        try:
            auth = HTTPBasicAuth(self.client_id, self.client_secret)
            client = BackendApplicationClient(client_id=self.client_id)
            oauth = OAuth2Session(client=client)
            
            token = oauth.fetch_token(
                token_url=self.token_url, 
                auth=auth, 
                scope=self.scope, 
                timeout=self.timeout
            )
            self.access_token = token['access_token']
            logging.info("Successfully acquired new access token.")
        except Exception as e:
            logging.error(f"Failed to acquire OAuth2 token: {e}")
            raise

    def get_headers(self):
        if not self.access_token:
            self.authenticate()
        return {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.access_token}",
            "x-api-key": self.api_key
        }

    def create_query(self, date_from, date_to):
        url = f"https://{self.audit_url}/api/audits/stream/createQuery"
        payload = {
            "query": {
                "pageSize": self.page_size,
                "selectedFields": [
                    "uuid", "tenantId", "timestamp", "username", "applicationCode", "auditCode",
                    "auditType", "action", "userId", "source", "actionType", "component", "serviceName",
                    "accessMethod", "accountId", "target", "command", "sessionId", "message",
                    "customData", "cloudProvider", "cloudWorkspacesAndRoles", "cloudIdentities",
                    "cloudAssets", "safe", "accountName", "targetPlatform", "targetAccount",
                    "identityType", "correlationId", "isDr", "originRegion"
                ],
                "filterModel": {
                    "timestamp": {
                        "dateFrom": date_from,
                        "dateTo": date_to
                    }
                }
            }
        }
        
        headers = self.get_headers() 
        response = self.session.post(url, headers=headers, json=payload, timeout=self.timeout)
        
        if response.status_code == 401:
            logging.warning("Token rejected (401). Refreshing and retrying...")
            self.authenticate()
            headers = self.get_headers() 
            response = self.session.post(url, headers=headers, json=payload, timeout=self.timeout)
        
        response.raise_for_status()
        return response.json().get("cursorRef")

    def fetch_results(self, cursor_ref):
        """Fetches a page of results, handles 401 expirations mid-stream, and extracts the NEXT cursor."""
        url = f"https://{self.audit_url}/api/audits/stream/results"
        payload = {"cursorRef": cursor_ref}
        
        headers = self.get_headers()
        response = self.session.post(url, headers=headers, json=payload, timeout=self.timeout)
        
        # Mid-stream 401 Check
        if response.status_code == 401:
            logging.warning("Token expired mid-stream (401). Refreshing and retrying...")
            self.authenticate()
            headers = self.get_headers()
            response = self.session.post(url, headers=headers, json=payload, timeout=self.timeout)
            
        response.raise_for_status()
        
        response_json = response.json()
        events = response_json.get("data", [])
        
        next_cursor = response_json.get("paging", {}).get("cursor", {}).get("cursorRef")
        
        return events, next_cursor

    def pull_events(self):
        last_timestamp_str = self.db.get_last_timestamp()
        
        if not last_timestamp_str:
            last_timestamp = datetime.now(timezone.utc) - timedelta(hours=1)
        else:
            last_timestamp = datetime.strptime(last_timestamp_str, "%Y-%m-%d %H:%M:%S")

        current_time = datetime.now(timezone.utc)
        date_from = last_timestamp.strftime("%Y-%m-%d %H:%M:%S")
        date_to = current_time.strftime("%Y-%m-%d %H:%M:%S")
        
        logging.info(f"Pulling events from {date_from} to {date_to}")

        try:
            cursor_ref = self.create_query(date_from, date_to)
            total_inserted = 0
            page_count = 0
            seen_first_uuids = set() 
            stream_complete = False 
            
            while cursor_ref:
                start_time = time.time()
                
                # Unpack the tuple
                events, next_cursor = self.fetch_results(cursor_ref)
                
                if not events:
                    logging.info("API returned empty data array. End of stream.")
                    stream_complete = True
                    break
                
                page_count += 1
                
                # --- INFINITE LOOP DETECTION ---
                first_uuid = events[0].get('uuid')
                if first_uuid in seen_first_uuids:
                    logging.critical(f"INFINITE LOOP DETECTED on Page {page_count}! Breaking.")
                    break
                seen_first_uuids.add(first_uuid)
                # -------------------------------

                inserted = self.db.insert_events(events)
                total_inserted += inserted
                
                duration = time.time() - start_time
                logging.info(f"  -> Page {page_count}: Fetched {len(events)} events, DB inserted {inserted} new. (Took {duration:.2f}s)")
                
                if len(events) < self.page_size:
                    logging.info(f"Page size ({len(events)}) is less than max ({self.page_size}). End of stream.")
                    stream_complete = True
                    break 
                
                # Advance the cursor!
                cursor_ref = next_cursor

            logging.info(f"Pull Complete. Total new events queued: {total_inserted}.")
            
            if stream_complete:
                self.db.update_last_timestamp(date_to)
            else:
                logging.warning(f"Stream did not complete naturally. High-water mark remains at {date_from} to prevent data gaps.")

        except requests.exceptions.RequestException as e:
            logging.error(f"API Request failed: {e}")
        except Exception as e:
            logging.error(f"Unexpected error during pull: {e}")

def run_service():
    # 1. Ensure env is healthy
    validate_config()
    
    # 2. Init components
    db = DBManager()
    puller = CyberArkPuller(db)
    
    # 3. Use the self-aware timer config
    interval = float(os.getenv('POLL_INTERVAL_SECONDS', 61.0))
    
    logging.info("Starting CyberArk Puller Service...")

    while True:
        loop_start_time = time.time()
        
        puller.pull_events()
        
        processing_time = time.time() - loop_start_time
        sleep_duration = interval - processing_time
        
        if sleep_duration > 0:
            time.sleep(sleep_duration)
        else:
            logging.warning(f"Pull processing took {processing_time:.2f}s. Skipping sleep.")

if __name__ == "__main__":
    run_service()

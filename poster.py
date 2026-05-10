import time
import requests
import json
import logging
import sys
from db_manager import DBManager

# --- SentinelOne Configuration ---
# Update these with your specific instance details
S1_BASE_URL = "https://your-instance.sentinelone.net"
S1_API_KEY = "your_s1_api_token"
S1_ACCOUNT_ID = "your_account_id" # Or Site ID depending on your scope

# Ingestion settings
BATCH_SIZE = 50 
POST_INTERVAL_SECONDS = 30 

logging.basicConfig(
    level=logging.INFO, 
    format='%(asctime)s - %(levelname)s - %(message)s',
    stream=sys.stdout
)

class SentinelOnePoster:
    def __init__(self, db_manager):
        self.db = db_manager
        self.url = f"{S1_BASE_URL}/web-api/v2.1/events"

    def post_batch(self, batch):
        """
        Sends a list of events to SentinelOne.
        'batch' is a list of (uuid, payload_str)
        """
        headers = {
            "Authorization": f"ApiToken {S1_API_KEY}",
            "Content-Type": "application/json"
        }
        
        # Parse the JSON strings back into objects for the S1 wrapper
        events_data = [json.loads(item[1]) for item in batch]
        
        # S1 Custom Ingestion usually requires a 'data' array and account/site context
        payload = {
            "data": events_data,
            "accountId": S1_ACCOUNT_ID
        }

        try:
            response = requests.post(self.url, headers=headers, json=payload)
            response.raise_for_status()
            return True
        except requests.exceptions.RequestException as e:
            logging.error(f"Failed to post to SentinelOne: {e}")
            if response := getattr(e, 'response', None):
                logging.error(f"Response: {response.text}")
            return False

    def run_cycle(self):
        """One pass of checking the queue and posting."""
        queued_events = self.db.get_queued_events(limit=BATCH_SIZE)
        
        if not queued_events:
            logging.debug("Queue empty. Waiting...")
            return

        logging.info(f"Retrieved {len(queued_events)} events from queue. Sending to S1...")
        
        if self.post_batch(queued_events):
            uuids = [e[0] for e in queued_events]
            self.db.mark_as_posted(uuids)
            logging.info(f"Successfully posted {len(queued_events)} events.")
        else:
            logging.warning("Post failed. Events remain in 'QUEUED' state for retry.")

def run_service():
    db = DBManager()
    poster = SentinelOnePoster(db)
    
    logging.info("Starting SentinelOne Poster Service...")

    while True:
        poster.run_cycle()
        time.sleep(POST_INTERVAL_SECONDS)

if __name__ == "__main__":
    run_service()

import sqlite3
import json
import logging

class DBManager:
    def __init__(self, db_path="events_queue.db"):
        self.db_path = db_path
        self._init_db()

    def get_connection(self):
        # Timeout of 10s helps prevent locked database errors under heavy load
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        # WAL mode allows concurrent reads (poster) and writes (puller)
        conn.execute("PRAGMA journal_mode=WAL;") 
        return conn

    def _init_db(self):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            
            # Events queue table
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS events (
                    cyberark_uuid TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    status TEXT DEFAULT 'QUEUED',
                    arrival_timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            """)
            
            # State management table for checkpointing
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
            """)
            
            # Initialize the state if it's a brand new database
            cursor.execute("""
                INSERT OR IGNORE INTO state (key, value) 
                VALUES ('last_successful_timestamp', '')
            """)
            conn.commit()

    def get_last_timestamp(self):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT value FROM state WHERE key = 'last_successful_timestamp'")
            row = cursor.fetchone()
            return row[0] if row else ""

    def update_last_timestamp(self, timestamp_str):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE state SET value = ? WHERE key = 'last_successful_timestamp'
            """, (timestamp_str,))
            conn.commit()

    def insert_events(self, events):
        """
        Optimized Disk I/O: Uses executemany to push iteration to the C level.
        """
        if not events:
            return 0
            
        # Prepare data into a list of tuples for bulk insertion
        bulk_data = []
        for event in events:
            event_uuid = event.get('uuid')
            if event_uuid:
                bulk_data.append((event_uuid, json.dumps(event)))
        
        if not bulk_data:
            return 0

        with self.get_connection() as conn:
            cursor = conn.cursor()
            try:
                # INSERT OR IGNORE silently drops rows if the UUID already exists
                cursor.executemany("""
                    INSERT OR IGNORE INTO events (cyberark_uuid, payload)
                    VALUES (?, ?)
                """, bulk_data)
                
                inserted_count = cursor.rowcount
                conn.commit()
                return inserted_count
            except Exception as e:
                logging.error(f"Bulk insert failed: {e}")
                return 0

    def get_queued_events(self, limit=100):
        """Fetches a batch of events that haven't been posted yet."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT cyberark_uuid, payload FROM events 
                WHERE status = 'QUEUED' 
                ORDER BY arrival_timestamp ASC 
                LIMIT ?
            """, (limit,))
            return cursor.fetchall()

    def mark_as_posted(self, uuids):
        """Updates the status of events to POSTED after successful transmission."""
        if not uuids:
            return
        with self.get_connection() as conn:
            cursor = conn.cursor()
            placeholders = ', '.join(['?'] * len(uuids))
            cursor.execute(f"""
                UPDATE events SET status = 'POSTED' 
                WHERE cyberark_uuid IN ({placeholders})
            """, uuids)
            conn.commit()

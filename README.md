# CyberArk-Audit-Custom-SIEM: CyberArk Audit to Custom SIEM Forwarder

[![Python Version](https://img.shields.io/badge/python-3.9%2B-blue.svg)]()
[![Platform](https://img.shields.io/badge/platform-Windows-lightgrey.svg)]()
[![Status](https://img.shields.io/badge/status-Stable-brightgreen.svg)]()

A decoupled, resilient pseudo-syslog forwarder that extracts audit events from the CyberArk API, queues them in a local durable SQLite database, and reliably forwards them to a downstream SIEM (e.g., SentinelOne). 

By splitting the ingestion and egress into two independent background services, this architecture guarantees zero data loss and prevents API rate-limit breaches during destination outages or network interruptions.

---

## Table of Contents
1. [Key Features](#key-features)
2. [Architecture](#architecture)
3. [Prerequisites](#prerequisites)
4. [Quickstart Guide](#quickstart-guide)
5. [Configuration Variable Reference](#configuration-variable-reference)
6. [CyberArk Reference Documentation](#cyberark-reference-documentation)
7. [Disclaimer](#disclaimer)

---

## Key Features
* **Decoupled Producer-Consumer Pattern:** Ingestion and forwarding operate independently. If your SIEM goes offline, the CyberArk puller safely continues buffering events locally.
* **Exact-Once Delivery (Idempotency):** Utilizes CyberArk event UUIDs as primary keys in the database, automatically ignoring duplicate records even if time-window pulls overlap.
* **Drift-Compensating Timer:** Intelligently calculates API processing time to ensure strict adherence to CyberArk's 1-minute rate limits without causing interval drift.
* **Automated OAuth2 Management:** Handles the full Client Credentials flow, automatically acquiring and refreshing Bearer tokens upon expiration.
* **Infrastructure-Light:** Uses a local SQLite database in WAL (Write-Ahead Logging) mode, providing message-broker-like concurrency without the overhead of RabbitMQ or Redis.

---

## Architecture

### System Components

#### A. The Producer: CyberArk Puller (`puller.py`)
Responsible solely for safely extracting data from the source.
* **Authentication:** Manages the OAuth2 client credentials flow using `requests-oauthlib`, automatically fetching tokens scoped to `isp.audit.events:read`.
* **Scheduling:** Utilizes a drift-compensating timer to strictly enforce a 60-second polling interval. 
* **Pagination:** Traverses the `/api/audits/stream/results` endpoint using a `POST` request with the `cursorRef` payload until the time-window query is exhausted.
* **State Checkpointing:** Records the `last_successful_timestamp` into the database *only* after a full pagination cycle completes. If the service crashes mid-pull, it automatically resumes from the last known good state.

#### B. The Durable Layer: SQLite Queue (`events_queue.db`)
A serverless, single-file database that bridges the Producer and Consumer.
* **Concurrency:** Operates in `WAL` mode, allowing the Puller to insert new events concurrently while the Poster reads and updates existing events without triggering database locks.
* **State Management:** Houses a `state` table to persist the Puller's high-water mark across service restarts.

#### C. The Consumer: SentinelOne Poster (`poster.py`)
Responsible for reading the local queue and pushing data to the SIEM.
* **Batch Processing:** Selects logical batches of events where `status = 'QUEUED'`.
* **Delivery & Acknowledgment:** Posts formatted JSON payloads to the SentinelOne Custom Ingestion API. Upon receiving an HTTP 200 OK, it updates the database rows to `status = 'POSTED'`.
* **Resiliency:** Events remain in the `QUEUED` state if the SIEM returns an error (e.g., 5xx or 429), naturally handling backpressure and retries.

### Data Flow
1. **[Timer Trigger]** -> `puller.py` awakes.
2. **[State Read]** -> Puller reads `last_successful_timestamp` from SQLite.
3. **[API Fetch]** -> Puller queries CyberArk for new events up to `datetime.now()`.
4. **[Queue Write]** -> Puller writes parsed events to SQLite `events` table (duplicates ignored via UUID).
5. **[State Update]** -> Puller updates `last_successful_timestamp` in SQLite and sleeps.
6. **[Queue Read]** -> `poster.py` selects a batch of `QUEUED` events from SQLite.
7. **[API Post]** -> Poster transmits events to SentinelOne.
8. **[Queue Update]** -> Poster marks transmitted events as `POSTED` in SQLite.

---

## Prerequisites
* **OS:** Windows Server / Windows 10+
* **Python:** 3.9 or higher
* **NSSM:** [Non-Sucking Service Manager](https://nssm.cc/) installed and added to your system `PATH`. *(Recommended: `choco install nssm`)*

---

## Quickstart Guide

### 1. Initialize the Environment
Open PowerShell, navigate to the cloned repository directory, and dot-source the setup script. This creates the virtual environment, installs dependencies, and generates your `.env` template.

```powershell
. .\setup_env.ps1
```

### 2. Configure Credentials
Open the newly created `.env` file in the project root. Provide your specific CyberArk Identity and SIEM integration parameters. *(See Configuration below).*

### 3. Build the Windows Services
Open a **new PowerShell window as Administrator**, navigate to the directory, and run the build script. This configures NSSM to register your Python scripts as background Windows Services.

```powershell
.\build_services.ps1
```

### 4. Start the Services
Because the architecture is decoupled, the services can be managed independently. 

Start collecting data from CyberArk:
```powershell
Start-Service AuditInterface_Puller
```

Start pushing data to your SIEM:
```powershell
Start-Service AuditInterface_Poster
```

---

## Configuration Variable Reference

Define these variables in your local `.env` file. Do not commit your `.env` file to version control.

| Variable | Description |
| :--- | :--- |
| `CYBERARK_TENANT_ID` | Your CyberArk Identity Tenant ID (e.g., `ABC1234`). |
| `CYBERARK_CLIENT_ID` | The Service User Identity (e.g., `user@cyberark.cloud.12345`). |
| `CYBERARK_CLIENT_SECRET` | The OAuth2 Client Secret for the Service User. |
| `CYBERARK_APP_NAME` | The Published App Name in Identity (e.g., `AuditAPI_App`). |
| `CYBERARK_AUDIT_URL` | The regional Audit Endpoint FQDN (e.g., `serviceslab-us-east-1.audit.cyberark.cloud`). |
| `CYBERARK_API_KEY` | The API Key generated from the *Export to SIEM* page. |
| `S1_BASE_URL` | The SentinelOne Management Console URL. |
| `S1_API_KEY` | The SentinelOne API Token with ingestion privileges. |
| `S1_ACCOUNT_ID` | The target Account ID or Site ID for the ingestion payload. |

---

## CyberArk Reference Documentation
* [Set up SIEM Integration (3rd Party)](https://docs.cyberark.com/setup/latest/en/content/siem-integration/siem-export-3rd-party.htm)
* [Configure OAuth2 Client Credentials Flow](https://docs.cyberark.com/manage/latest/en/content/identity/coreservices/authenticate/oauth2-client.htm)
* [SIEM Integration API Reference](https://docs.cyberark.com/audit-and-reports/latest/en/content/audit/isp_siem-integration-api.htm)

---

## Disclaimer
**Provided As-Is:** This software is provided "as is", without warranty of any kind, express or implied, including but not limited to the warranties of merchantability, fitness for a particular purpose, and noninfringement. In no event shall the author(s) or CyberArk Software Ltd. be liable for any claim, damages, or other liability, whether in an action of contract, tort, or otherwise, arising from, out of, or in connection with the software or the use or other dealings in the software.
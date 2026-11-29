# AppleMusicDecrypt Docker packaging

This directory contains a non-invasive Docker Compose packaging for the download host.
It does not replace the current systemd services until you explicitly stop them and run Compose.

## Files

-  builds the Python runtime for bot and dashboard album API.
-  selects  or .
-  runs both services and mounts existing data.
-  documents required environment variables.

## Data mounted from host

- 
- 
- 
- 
- 
- 
- 

## Wrapper manager

Current  uses . Inside Docker, localhost means the container itself.
Before switching production to Docker, either:

1. run wrapper-manager in the same Compose network and set ; or
2. keep wrapper-manager on host and set .

## Dry run



## Build



Do not run  while the systemd services are still active unless you intentionally want duplicate bot/dashboard workers.

# AMD Dashboard Docker packaging

This directory contains a non-invasive Docker Compose packaging for the web dashboard host.
It does not replace the current  until you explicitly stop it and run Compose.

## Files

-  builds a minimal Python runtime with .
-  starts .
-  runs the dashboard and mounts cache/keys/logs.
-  documents runtime variables.

## Data mounted from host

- 
- 
- 
- 
- 
-  for SSH access to the download host

## Download host connection

The dashboard currently talks to the download host through SSH using  and .
If both services later run in one Compose network, switch  only after changing /API routing accordingly.

## Dry run



## Build



Do not run  while  is still bound to port 8088.

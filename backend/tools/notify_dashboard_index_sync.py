#!/usr/bin/env python3
import os
import subprocess
import sys

VPN_TARGET = os.getenv('AMD_DASHBOARD_SYNC_TARGET', 'root@64.23.157.40')
VPN_KEY = os.getenv('AMD_DASHBOARD_SYNC_KEY', '/root/.ssh/cursor-remote')
KNOWN = os.getenv('AMD_DASHBOARD_SYNC_KNOWN_HOSTS', '/root/.ssh/known_hosts')


def main():
    cmd = [
        'ssh', '-i', VPN_KEY, '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=accept-new',
        '-o', f'UserKnownHostsFile={KNOWN}', '-o', 'ConnectTimeout=8', VPN_TARGET,
        'cd /opt/amd-dashboard && python3 -c "from search import sync_library_index; print(sync_library_index())"'
    ]
    try:
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90, check=False)
    except Exception:
        return 0
    return 0


if __name__ == '__main__':
    sys.exit(main())

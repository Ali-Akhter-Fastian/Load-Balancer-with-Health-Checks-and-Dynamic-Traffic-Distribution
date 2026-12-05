"""Print the Python load balancer's view of the backends (used by scripts/demo.sh status)."""

import json
import sys
import urllib.request

url = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8081/api/stats"
try:
    with urllib.request.urlopen(url, timeout=2) as resp:
        data = json.load(resp)
except OSError as exc:
    sys.exit(f"  cannot reach {url}: {exc}")

traffic = data["traffic"]
print(f"  algorithm: {data['algorithm']}   healthy: {data['healthy_backends']}/{len(data['backends'])}"
      f"   requests: {traffic['requests_total']}   retries: {traffic['retries_total']}")
for b in data["backends"]:
    state = b["state"] if b["enabled"] else "MAINT"
    health = b["health"]
    last = "ok" if health["last_check_ok"] else (health["last_check_error"] or "-")
    print(f"  {b['name']:<3} {b['address']:<16} {state:<5} in-flight {b['active']:<3} "
          f"requests {b['requests_total']:<8} last check: {last}")

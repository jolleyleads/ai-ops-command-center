"""Hourly watchdog for the durable five-minute outreach scheduler.

Retries only the authenticated, non-sending status probe. A 202 means delegated or
in progress, not that a message was delivered. The worker's durable heartbeat
remains the source of truth; persistent failure exits nonzero.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request


def main():
    url=os.environ.get("OUTREACH_PROCESS_URL","https://ai-ops-command-center.onrender.com/api/outreach/process-followups").strip()
    token=os.environ.get("OUTREACH_CRON_TOKEN","").strip()
    if not token:
        raise SystemExit("OUTREACH_CRON_TOKEN is required")
    req=urllib.request.Request(url,method="GET",headers={"X-Outreach-Cron-Token":token})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req,timeout=20) as response:
                result=json.load(response)
                if result.get("ok") is True:
                    print(json.dumps({"ok":True,"status":result.get("status"),"window_key":result.get("window_key")}))
                    return 0
                raise RuntimeError("WATCHDOG_REPORTED_FAILURE")
        except urllib.error.HTTPError as exc:
            # Authentication errors and other permanent 4xx need operator review.
            if exc.code not in (408,429,500,502,503,504):
                print("follow-up watchdog: HTTP",exc.code,file=sys.stderr)
                return 1
            try: requested=float(exc.headers.get("Retry-After") or 0)
            except (TypeError,ValueError): requested=0
            if requested>120:
                print("follow-up watchdog: provider cooldown exceeds retry budget",file=sys.stderr)
                return 1
            delay=max(requested,15*2**attempt)
        except (TimeoutError,urllib.error.URLError,RuntimeError,ValueError):
            delay=15*2**attempt
        if attempt<3:
            print(f"follow-up watchdog: transient failure; retry in {delay:.0f}s",file=sys.stderr)
            time.sleep(delay)
    print("follow-up watchdog: recovery budget exhausted; review scheduler heartbeat",file=sys.stderr)
    return 1


if __name__=="__main__":
    sys.exit(main())

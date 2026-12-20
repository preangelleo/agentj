# Automation reports

## Scenario: automation reports to your main Agent (Webhook / HTTP API)

Tell your Agent, “Handle both successful and failed automation reports.” The neutral `automation-report` preset is resident, uses Bearer verification and targets `main`. It does not filter statuses. Creating its resident entry still requires approval on a paired device:

```bash
agentj hook create --preset automation-report --name automation-reports
```

Send a report after every run. Suggested `status` values are `success`, `failure` and `partial`; your workflow may use its own. Read reports and logs normally. Run registered Routines directly within scope. For other risky actions, use the Web App identity card and proceed on fingerprint confirmation. Reports grant no new authority.

```json
{"status":"success","automation":"nightly-backup","unit":"nightly-backup.service","summary":"Backup completed","report_path":"reports/backup.md","links":["https://example.com/runs/42"]}
```

Send every status. Failures and partial results reach the Agent immediately. It reports the issue and what it actually did under existing authorization. If it needs you, it says what to do in the Web App. Routine successes arrive in one message at 21:00 in your time zone, grouped by automation. The default is `Asia/Tokyo`. Set another IANA time zone with `agentj config set notify.digest_timezone America/New_York`.

### What wakes the Agent

The `automation-report` preset uses digest mode by default, including older hooks without a notification setting. Older hooks also default to digest for payloads declaring `schema: automation-report.v1`. Immediate reports include failures, partial results, tickets, linked publication receipts, missing status, units set to immediate, and reports with an owner action (`next`, `needs_owner`, `action`, `action_required`, or `decision`) or `"notify": "immediate"`. Put the published link in `publish_url`, or use `run_url` for a publication unit such as `youtube-status`. Routine successes wait for the digest even with target `owner`. Reading them with `agentj hook wait` requires no individual reply. Set `--notify immediate` to turn off digest mode. Set `--notify-unit <unit>=immediate` to deliver a unit immediately and clear it with `--notify-unit <unit>=`. An empty day sends nothing.

### Local and remote senders

- **Local:** have cron, a systemd timer, launchd or Windows Task Scheduler run the sender after the job. Derive `status` from the result and report both success and failure. Use the hosted HTTP API or `agentj hook forward` on the Agent J host; forward retains the hook's verification and permission boundaries.
- **Remote:** GitHub Actions and cloud functions call the hosted HTTP API in their completion/error path. They cannot call local `forward` directly. A self-built cloud entry checks the original service signature, then uses your own secure connection to invoke `forward` on the host. Never expose its local socket to the internet.

This one sender supports both routes. The example overrides the preset's verification with timestamped HMAC so a Bearer secret does not appear in command arguments:

```bash
agentj hook create --preset automation-report --auth hmac --signed ts.body --name automation-reports
```

Save the code below as `report.py`. For local jobs, configure `AUTOMATION_SECRET_FILE` with the returned `secret_file`. Set `AUTOMATION_HOOK_ID` for local forwarding, or `AUTOMATION_REPORT_URL` for hosted delivery. For CI/cloud jobs, store the secret in the platform's secret store and inject it as `AUTOMATION_REPORT_SECRET`. Reference names only; never put their values in a repository, log or conversation.

```python
# report.py: Python 3, standard library only. Never print credentials or headers.
import hashlib, hmac, json, os, subprocess, sys, time, urllib.request
from pathlib import Path

with Path(sys.argv[1]).open("rb") as report:
    body = report.read(65537)
if len(body) > 65536:
    raise SystemExit("Report exceeds 64 KiB; send a redacted summary and links")
json.loads(body)  # Reject malformed reports before sending.
secret = (Path(os.environ["AUTOMATION_SECRET_FILE"]).expanduser().read_bytes().strip()
          if os.environ.get("AUTOMATION_SECRET_FILE")
          else os.environ["AUTOMATION_REPORT_SECRET"].encode())
ts = str(int(time.time()))
sig = hmac.new(secret, ts.encode() + b"." + body, hashlib.sha256).hexdigest()
headers = {"Content-Type": "application/json", "X-Timestamp": ts, "X-Signature": sig}
if os.environ.get("AUTOMATION_HOOK_ID"):  # Local forward; same signature check.
    args = ["agentj", "hook", "forward", os.environ["AUTOMATION_HOOK_ID"], "--body", "-"]
    for key, value in headers.items():
        args += ["--header", key + ": " + value]
    subprocess.run(args, input=body, check=True)
else:  # Hosted HTTP API, including a cloud function or CI runner.
    req = urllib.request.Request(os.environ["AUTOMATION_REPORT_URL"], data=body,
                                 headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=30) as response:
        if response.status != 200:
            raise SystemExit("Delivery was not accepted")
```

```bash
python3 report.py report.json
agentj hook logs automation-reports
```

Use that command from cron/systemd on Linux, launchd on macOS or Task Scheduler on Windows, with absolute script paths and the job's working directory. Before enabling the schedule, send redacted success, failure and partial reports once each. Check `hook logs`, input cards and receipts in the Web App.

GitHub Actions example (save the sender as `scripts/report.py`; a cloud function can use the same Python logic):

```yaml
- name: Report result
  if: always()
  env:
    AUTOMATION_REPORT_URL: ${{ secrets.AUTOMATION_REPORT_URL }}
    AUTOMATION_REPORT_SECRET: ${{ secrets.AUTOMATION_REPORT_SECRET }}
    JOB_STATUS: ${{ job.status }}
  run: |
    python3 -c 'import json,os; json.dump({"status":os.environ["JOB_STATUS"],"automation":"ci","summary":"CI finished"},open("report.json","w"))'
    python3 scripts/report.py report.json
```

Hosted requests pass through relay memory in the clear by default. Use this page's end-to-end encryption route for private bodies, or your own entry. Send only necessary redacted excerpts and links, never secrets, full environments or unbounded logs. A host-local report path may not be accessible from the cloud or phone. An offline host returns 503; the sender must retry under its own policy. An accepted receipt does not mean the Agent has finished processing.

**Optional variant: failures to the Agent, successes to Telegram.** Filter `status` at the sender and deliver success over your existing authorized Telegram channel, while failures/partial results go to the main Agent. Telegram is neither required nor the preset default. Without Telegram, keep sending all reports.

Use the same `event_key`, `unit` + `run_id`, or `event_id` on retries to deduplicate a hook’s notices for 30 minutes. A support ticket’s initial notices share its thread ID across the ticket watcher and support desk, in either arrival order. New failures, owner actions, and handoff or refusal notices still reach the Agent.

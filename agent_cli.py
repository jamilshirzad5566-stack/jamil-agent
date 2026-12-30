"""Run one JAMIL Web Agent task (inside GitHub Actions) and send the result back to the JAMIL AI app."""
import os, json, asyncio, urllib.request
import agent_core

def main():
    job, task = os.environ.get("JOB_ID", ""), (os.environ.get("TASK") or "")[:1500]
    lang = os.environ.get("LANG_NAME") or "the same language as the task"
    cb = agent_core.APP_ORIGIN + "/api/agent_result"
    try:
        r = asyncio.run(agent_core.run_task(task, lang)) if task else {"error": "empty task"}
    except Exception as e:
        r = {"error": "Agent error: " + str(e)[:300]}
    if r.get("screenshot") and len(r["screenshot"]) > 400_000: r["screenshot"] = ""
    body = json.dumps({"job_id": job, "result": r}).encode()
    req = urllib.request.Request(cb, data=body, headers={"Content-Type": "application/json", "User-Agent": "JAMIL-Agent"})
    try: print(urllib.request.urlopen(req, timeout=60).read()[:200])
    except Exception as e: print("callback:", e)
    print("answer:", (r.get("answer") or r.get("error") or "")[:500])

if __name__ == "__main__":
    main()

"""Submit a scheduled report to the local FastAPI instance from a systemd timer."""

import argparse
from http.client import HTTPConnection, HTTPException
import json
import os
from time import sleep


def submit_report(market: str) -> None:
    secret = os.environ["SCHEDULER_SECRET"]
    # Retry readiness while a deployment restarts the backend. Submit the POST once
    # because a lost HTTP response can still mean the job was accepted.
    for attempt in range(6):
        connection = HTTPConnection("127.0.0.1", 8000, timeout=5)
        try:
            connection.request("GET", "/health")
            if connection.getresponse().status == 200:
                break
        except (OSError, HTTPException):
            pass
        finally:
            connection.close()
        if attempt < 5:
            sleep(5)
    else:
        raise RuntimeError("Local backend failed its readiness check")

    connection = HTTPConnection("127.0.0.1", 8000, timeout=30)
    try:
        connection.request(
            "POST", f"/api/reports/{market}/generate", headers={"Authorization": f"Bearer {secret}"}
        )
        response = connection.getresponse()
        if response.status != 202:
            raise RuntimeError(f"Scheduled report request returned HTTP {response.status}")
        job_id = json.load(response)["job_id"]
        print(f"Accepted {market} report job {job_id}")
    finally:
        connection.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("market", choices=["domestic", "global"])
    submit_report(parser.parse_args().market)

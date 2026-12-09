"""
Piopiy worker crash drill.

Confirms, against a REAL call, what actually happens when the Piopiy bridge
worker process dies mid-call -- this can't be meaningfully simulated with
mocks, since the thing under test is Piopiy's own platform-side behavior
(does the caller get dead air? an error announcement? does the room just
sit there?) and whether docker-compose's restart: on-failure brings a
registered worker back fast enough for the NEXT call to dispatch.

Usage:
    1. Start the stack: `docker compose up -d piopiy-worker`
    2. Place (or receive) a real test call to a Piopiy AI-agent DID.
    3. Once the call has connected and the agent is talking, read its
       call_id from the worker's own log line:
           "[PiopiyBridge] call=<call_id> direction=..."
       then run:
           python -m src.scripts.piopiy_crash_drill --call-id <call_id>
    4. The script kills the worker container and reports:
         - whether docker-compose restarts it, and how long that took
         - the TalkoCDR row for <call_id> in Mongo (expected: stuck at
           call_status="initiated" -- _finalize_piopiy_cdr never runs
           because the process died before reaching bot()'s finally block)
       It then prompts you to place a second test call to confirm the
       restarted worker re-registered successfully.
    5. What it CANNOT check for you -- confirm these by ear/dashboard:
         - what the original caller actually heard the instant the
           worker died
         - whether Piopiy's own dashboard shows that call as failed/
           ended, or left dangling
         - whether Piopiy attempts to redispatch the room to another
           worker, or the call is simply over once the bot's
           participant drops
"""

import argparse
import asyncio
import subprocess
import time

from src.components.cdr.models import TalkoCDR
from src.core.doc_db import TalkoDocDatabaseSessionManager
from src.loggers.talko_service_logger import TalkoServiceLogger

CONTAINER_NAME = "talko-piopiy-worker"


def _kill_worker_container() -> None:
    subprocess.run(["docker", "kill", "--signal=SIGKILL", CONTAINER_NAME], check=True)


def _wait_for_restart(timeout_sec: float) -> float | None:
    """Poll `docker inspect` until the container is running again.

    Returns elapsed seconds, or None if it never came back within timeout.
    """
    start = time.monotonic()
    deadline = start + timeout_sec
    while time.monotonic() < deadline:
        result = subprocess.run(
            ["docker", "inspect", "-f", "{{.State.Running}}", CONTAINER_NAME],
            capture_output=True,
            text=True,
        )
        if result.returncode == 0 and result.stdout.strip() == "true":
            return time.monotonic() - start
        time.sleep(1.0)
    return None


async def _check_cdr(call_id: str) -> None:
    logger = TalkoServiceLogger()
    db_manager = TalkoDocDatabaseSessionManager(logger)
    async with db_manager.collection(TalkoCDR.CollectionName.TalkoCDR) as collection:
        cdr = await collection.find_one({"call_id": call_id})
        if cdr is None:
            print(f"No TalkoCDR found for call_id={call_id!r} -- did you copy it from the worker's own log line?")
            return
        print(
            "CDR call_status={!r} end_stamp={!r} total_call_duration={!r}".format(
                cdr.get("call_status"), cdr.get("end_stamp"), cdr.get("total_call_duration")
            )
        )
        if cdr.get("call_status") == "initiated":
            print(
                "Confirmed: CDR is stuck at 'initiated' -- _finalize_piopiy_cdr never "
                "ran because the process died before reaching bot()'s finally block."
            )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--call-id",
        required=True,
        help="Piopiy call_id of the live test call, from the worker's own log line",
    )
    parser.add_argument("--restart-timeout", type=float, default=60.0)
    args = parser.parse_args()

    print(f"Killing {CONTAINER_NAME} now (SIGKILL) -- listen to the test call as this runs.")
    _kill_worker_container()

    elapsed = _wait_for_restart(args.restart_timeout)
    if elapsed is None:
        print(
            f"Container did NOT come back within {args.restart_timeout:.0f}s -- restart: on-failure "
            "may not be applied, or the image is slow to boot."
        )
    else:
        print(f"Container back up after {elapsed:.1f}s. Place a NEW test call now to confirm the restarted worker re-registered with Piopiy.")

    print("\nChecking the CDR for the call that was in flight...")
    asyncio.run(_check_cdr(args.call_id))

    print(
        "\nManual checks (this script can't observe these for you):\n"
        "  - What did the ORIGINAL caller hear the instant the worker died?\n"
        "    (dead air vs. a platform error announcement vs. actual hangup)\n"
        "  - Does Piopiy's dashboard show that call as failed/ended, or left dangling?\n"
        "  - Does Piopiy attempt to redispatch the room to another worker, or is\n"
        "    the call simply over once the bot's participant drops?"
    )


if __name__ == "__main__":
    main()

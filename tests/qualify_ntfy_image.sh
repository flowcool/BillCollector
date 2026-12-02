#!/usr/bin/env bash
# Verify optional bearer authentication on an isolated ntfy server.
set -euo pipefail

image=${1:?Usage: bash tests/qualify_ntfy_image.sh IMAGE}
ntfy_image=binwiederhier/ntfy@sha256:5a051798d14138c3ecb12c038652558ab6a077e1aceeb867c151cbf5fa8451ef
# This public fixture token is valid only on the disposable server below.
token=tk_00000000000000000000000000000
server=
network=$(docker network create --internal "billcollector-ntfy-$$")
cleanup() {
    if [[ -n "$server" ]]; then
        docker stop "$server" >/dev/null
    fi
    docker network rm "$network" >/dev/null
}
trap cleanup EXIT

server=$(docker run --rm --detach --network "$network" --network-alias ntfy \
    -e NTFY_AUTH_FILE=/tmp/ntfy-auth.db -e NTFY_AUTH_DEFAULT_ACCESS=deny-all \
    -e 'NTFY_AUTH_USERS=sender:$2a$10$YLiO8U21sX1uhZamTLJXHuxgVC0Z/GKISibrKCLohPgtG7yIxSk4C:user' \
    -e NTFY_AUTH_ACCESS=sender:qualification:wo -e "NTFY_AUTH_TOKENS=sender:$token" \
    "$ntfy_image" serve)

docker image inspect "$image" --format 'Tested image ID {{.Id}}'
docker run --rm -i --network "$network" --entrypoint python3 \
    -e NTFY_HOST=http://ntfy -e "NTFY_TOKEN=$token" "$image" - <<'PY'
import os
import time
from unittest.mock import Mock

import requests

from billcollector import notify

host = os.environ["NTFY_HOST"]
for _ in range(30):
    try:
        if requests.get(f"{host}/v1/health", timeout=1).ok:
            break
    except requests.RequestException:
        pass
    time.sleep(1)
else:
    raise SystemExit("ntfy health check failed")

token = os.environ.pop("NTFY_TOKEN")
db = Mock()
db.get_setting.side_effect = {"ntfy_topic": "qualification", "ui_base_url": ""}.get
task = {"id": 1, "service": "fixture", "user": "test", "login_failures": 2}
db.get_task.return_value = task
run = {"id": 1, "pause_prompt": "Fixture pause"}
delivery = {"task_id": 1, "filename": "fixture.pdf"}
assert not notify.notify_run_result(db, "failure"), "anonymous publish accepted"
anonymous = requests.post(f"{host}/qualification", data=b"fixture", timeout=5)
assert anonymous.status_code in (401, 403), "expected an explicit authorization denial"
print(f"Anonymous publication refused (HTTP {anonymous.status_code})")
os.environ["NTFY_TOKEN"] = token
assert notify.notify_pause(db, run, task), "pause push rejected"
assert notify.notify_login_locked(db, task), "login-lock push rejected"
assert notify.notify_run_result(db, "failure"), "run-result push rejected"
assert notify.notify_delivery_failed(db, delivery), "delivery-failure push rejected"
print("All four authenticated notifications accepted")
PY

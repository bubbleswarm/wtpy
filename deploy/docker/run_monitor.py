from pathlib import Path
import os

from wtpy.monitor import WtMonSvr


state_dir = Path(os.getenv("WTPY_MONITOR_DIR", "/var/lib/wtpy/monitor"))
deploy_dir = Path(os.getenv("WTPY_MONITOR_DEPLOY_DIR", "/var/lib/wtpy/deploy"))
state_dir.mkdir(parents=True, exist_ok=True)
deploy_dir.mkdir(parents=True, exist_ok=True)
os.chdir(state_dir)

server = WtMonSvr(deploy_dir=str(deploy_dir))
token = os.getenv("WTPY_MONITOR_TOKEN", "").strip()
if token:
    server.enable_token(seckey=token)

server.run(
    port=int(os.getenv("WTPY_MONITOR_PORT", "8080")),
    host="0.0.0.0",
    bSync=True,
)

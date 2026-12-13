"""Prepare the mounted disk and drop privileges before starting Uvicorn."""

import os
from pathlib import Path


if __name__ == "__main__":
    if os.getuid() == 0:
        disk = Path("/var/data")
        os.chown(disk, 10001, 10001)
        os.setgroups([])
        os.setgid(10001)
        os.setuid(10001)
    os.environ["HOME"] = "/home/folio"
    os.execvp("uvicorn", ["uvicorn", "main:app", "--host", "0.0.0.0", "--port",
                         os.environ.get("PORT", "10000"), "--workers", "1"])

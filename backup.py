"""
Nightly backup for DevHub.  Usage:  python backup.py [keep]     (default keeps the newest 14)

Writes backups/devhub-YYYYMMDD-HHMM.zip containing a consistent copy of the database and all
uploaded files.  To restore: stop the app, unzip into the instance/ folder, start the app again.
Cron example (every night at 03:00):   0 3 * * *  cd /path/to/devhub && python backup.py
"""
import datetime
import glob
import os
import sqlite3
import sys
import tempfile
import zipfile

BASE = os.path.dirname(os.path.abspath(__file__))
INSTANCE = os.path.join(BASE, "instance")
OUT = os.path.join(BASE, "backups")


def main(keep=14):
    os.makedirs(OUT, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M")
    target = os.path.join(OUT, f"devhub-{stamp}.zip")
    with tempfile.TemporaryDirectory() as tmp:
        snap = os.path.join(tmp, "devhub.db")
        src, dst = sqlite3.connect(os.path.join(INSTANCE, "devhub.db")), sqlite3.connect(snap)
        src.backup(dst)               # safe even while the app is running
        src.close(); dst.close()
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(snap, "devhub.db")
            up = os.path.join(INSTANCE, "uploads")
            for root, _dirs, files in os.walk(up):
                for name in files:
                    full = os.path.join(root, name)
                    z.write(full, os.path.join("uploads", os.path.relpath(full, up)))
    for old in sorted(glob.glob(os.path.join(OUT, "devhub-*.zip")))[:-keep]:
        os.remove(old)
    print("Backup written:", target)


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 14)

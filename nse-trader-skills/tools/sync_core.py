"""Copy core/nsecore.py and core/nse_holidays.json into every skill folder (run after editing core/)."""
import glob
import os
import shutil

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for d in sorted(glob.glob(os.path.join(ROOT, "trader-*"))):
    for f in ("nsecore.py", "nse_holidays.json"):
        shutil.copyfile(os.path.join(ROOT, "core", f), os.path.join(d, f))
        print("synced", os.path.relpath(os.path.join(d, f), ROOT))

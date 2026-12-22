# File retention only. Audit metadata rows can be purged with the same cutoff
# through backend.services.audit_store.purge_runs(cutoff); scheduled
# retention policy is tracked separately in issue #14.
from pathlib import Path
from datetime import datetime, timedelta
from backend.core.config import UPLOADS, RESULTS
cutoff=datetime.now()-timedelta(hours=24)
for folder in (UPLOADS,RESULTS):
    for item in folder.iterdir():
        if item.is_file() and datetime.fromtimestamp(item.stat().st_mtime)<cutoff: item.unlink()
print('Expired local analysis artifacts removed.')

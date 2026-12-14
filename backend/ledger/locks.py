"""Process-wide locks.

WRITE_LOCK serializes writes that read rows and then change them based on what they read:
import commit and delete (planning included) and the Review › Pending actions. Without
it, two overlapping files could both insert their overlap (BUG-0001), and a Dismiss
racing a commit could hide a charge that had just posted. The app runs one uvicorn
worker; with several processes this would need `BEGIN IMMEDIATE` instead.
"""

import threading

WRITE_LOCK = threading.Lock()

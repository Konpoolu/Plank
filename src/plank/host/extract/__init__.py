"""Takes extraction jobs from the server, lets Inventor read the design and sends back extraction.json.

- `worker.py`: the loop that takes jobs, and the steps of one job
- `server.py`: the requests to the Plank server
- `workspace.py`: the folder that Inventor opens the design from
- `watchdog.py`: starts the reader in another process and ends it when it hangs
- `child.py`: that other process
- `result.py`: checks what was read and builds extraction.json
"""

# Stored in every extraction. Raise it when a change to the host can change what is read from the same files
EXTRACTOR_VERSION = "3"

# How the server and the Windows host communicate

The contract between `src/plank/server` and `src/plank/host`.

**The Windows host always starts the conversation.** It sends HTTP requests to the server; the server
never connects to it. The host needs no open ports, and either computer can restart at any time.

They do not use a shared folder, remote desktop or remote COM. The COM connection to Inventor stays
inside the Windows PC.

## What each side supplies
| Server gives the host | Host gives the server |
|---|---|
| A job: extract this version, or apply this approved edit | "Still working" and the current step |
| The manifest: every path, size and hash, and the top assembly | `extraction.json`, including violations |
| The files themselves, by hash | Or a failure with its reason |
| The version of each library to use | For an edit: the changed files, as a proposed version |
| The naming convention in force | Its health: Inventor running, signed in, build number |

The server does not need Inventor, and the host does not need a database or an AI model.

## Requests
All use JSON except file contents. The host sends its own token with each request.

| Request | When | Reply |
|---|---|---|
| `POST /api/host/status` | Every 30 seconds | - |
| `POST /api/host/jobs/claim` | Every 5 seconds when idle | A job, or 204 if there is none |
| `GET /api/host/jobs/{id}/files` | Start of a job | The manifests of the design and of its libraries |
| `GET /api/host/jobs/{id}/files/{sha256}` | For each file it does not already have | File contents |
| `POST /api/host/jobs/{id}/heartbeat` | Every 30 seconds during a job | Whether the lease still holds |
| `PUT /api/host/jobs/{id}/files/{sha256}` | An edit job: each file it changed, with the lease header | - |
| `PUT /api/host/jobs/{id}/edit-result` | An edit job: the changed files' hashes and the values read back (`EditResult`) | - |
| `PUT /api/host/jobs/{id}/result` | Success: the bytes of `extraction.json` | - |
| `POST /api/host/jobs/{id}/fail` | Failure | Whether it will be retried |
| `POST /api/host/model/next` | Only with a model, when it is free; stays open up to 5 seconds | A request for the model (messages and the form of the reply), or 204 |
| `POST /api/host/model/{number}/reply` | When the model has answered, or failed | 204, or 410 if nobody waits any more |

The two model requests are defined in `server/api/model_routes.py` and `host/extract/server.py`, not in
`plank.shared`, because only these two files use them ([agent.md](agent.md)). A reply holds at most 5,000 characters.
The server forgets a request after 4 minutes, and counts a PC as away 20 seconds after its last request.

The messages are defined in `src/plank/shared/jobs.py`. Each claim gives a new `lease_id`, which the host sends
back with every later request about that job. That is how the server recognises a late message. Requests without a
JSON body send it in the `Plank-Lease` header.

The result is not wrapped in a message and has its own size limit, because an extraction can be larger than the
server's limit for other requests. The server saves it piece by piece, then checks it.

## One push, start to finish
1. A designer's push is released. The server adds an `extract` job to its queue.
2. Within 5 seconds the host claims it and gets a two-minute lease, renewed by each heartbeat.
3. The host downloads the manifest and the files it lacks, checks the hashes and builds the workspace.
4. It opens the top assembly in Inventor, checks, reads, and closes without saving.
5. It sends the result. The server validates it, renders `CAD.md` and makes that version current.

## When something goes wrong
| Problem | What happens |
|---|---|
| Host crashes or loses power | Its lease expires and the job returns to the queue |
| Server is down | The host retries with growing delays, up to one minute |
| An upload (a result or an edited file) is cut while the server answers heartbeats | Tailscale Funnel drops a reply that the server sends before reading a large body, such as a refusal for size. After 3 such cuts the job fails, with a reason in the portal (K77) |
| Inventor hangs or crashes | The host's watchdog ends it and tries once more, but only on the server's first attempt. So a version is read three times at most. Then the host tests Inventor without a job, and takes none until that works |
| A job fails twice | Marked failed and shown in the portal; the last good cache stays current |
| Autodesk is signed out | The host reports it and claims no jobs until someone signs in |
| The same result arrives twice | The second is ignored |
| A result arrives after its lease ended or was reassigned | Rejected |
| The server cannot use a result | It counts as a failed attempt. The host does not report it again |
| The server is down for over two minutes during a job | The lease ends, which costs an attempt |
| The server stops between publishing and marking the job done | The job runs again and gives the same files. On the second attempt it is marked failed although its cache is there; `extract` repairs that |

No timer watches the leases: whoever next claims a job or looks at the status tidies up those that ended.

`python -m plank.server extract PROJECT [VERSION]` has a design read again. Use it for a failed version, for versions
released before milestone 3, and after a restore, because the backup does not hold the cache. Parts libraries are read
together with the designs that use them and have no jobs of their own.

## Running unattended
- Inventor needs a logged-in desktop, so the worker is **not** a Windows service. Windows signs in
  automatically and Task Scheduler starts the worker at sign-in.
- Sleep and screen lock are off. Windows Update restarts are limited to a set time.
- The worker starts Inventor itself, through COM.
- Auto-login means that anyone at the PC can use it. Use a separate account with nothing else on it.

## Security
- The server is public, so strangers can call these addresses too. Every one needs the host's own token, which is
  kept apart from people's tokens and opens nothing else.
- A host sees a question for the model only while it answers it. Questions and replies are kept in memory and never
  logged.
- The host can download only the files of the job it holds, and only while its lease is valid. A stolen host token
  therefore does not open every file on the server.
- At home the host uses the plain `http://` address, because it is faster. Its token then travels unencrypted on the
  home network (K39 in [KNOWN-ISSUES.md](KNOWN-ISSUES.md)). Anywhere else, use the `https://` address.

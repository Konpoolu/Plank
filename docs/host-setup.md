# Setting up the Windows computer

This PC reads pushed designs with Inventor and sends what it finds to the server. It needs Inventor 2027 and a Windows user
who is signed in to Autodesk. The worker uses its own hidden Inventor and never touches the one you work in. How the two
computers talk: [server-host-protocol.md](server-host-protocol.md).

## Install
1. On the server, make a token for this PC. It is shown only once: `sudo plank-server create-host "Shop PC"`
2. On the PC, as the Windows user that has Inventor, start `install\Install Plank worker.cmd` in the extracted Plank folder.
   It asks for the server's address, such as `http://192.168.1.10:8420` on your own network and an `https://` one
   anywhere else, and for the token.

The worker is now in `%LOCALAPPDATA%\PlankWorker`. It starts whenever you sign in to Windows, without a window. If it stops,
Windows starts it again within 5 minutes. To keep it off for a while: `Disable-ScheduledTask 'Plank worker'`.

- Inventor needs a signed-in desktop, so this is a scheduled task and not a Windows service. Stay signed in and switch
  sleep off.
- Autodesk has not said yet whether an education licence allows this (Q2 in [DECISIONS.md](DECISIONS.md)). If your licence
  does not, disable the task and start each batch by hand, in the worker's folder:
  `.venv\Scripts\python -m plank.host run --until-empty`. It reads every waiting version, says how each one went, and stops.

**From a copy of the repository**, for people who work on Plank: `python -m venv .venv`, then
`.venv\Scripts\python -m pip install -e ".[host]"`, `.venv\Scripts\python -m plank.host sign-in`, and
`powershell -ExecutionPolicy Bypass -File deploy\windows\install-worker.ps1`. `remove-worker.ps1` beside it undoes the last step.
A PC can have only one worker.

Paths below start at the worker's folder.

## Settings
`config/host.yaml` explains each one. Put changes for this PC in `config/host.local.yaml`. Keep `data_folder` short,
because Windows refuses paths over 259 characters.

### A local model
The worker can also answer the questions that people type on the portal's Ask page, with a model on this PC: in Ollama,
or in llama.cpp's `llama-server`, which the worker starts and stops itself. The steps for each are in
[agent.md](agent.md). Inventor always comes first: the worker unloads the model before it reads a design.

## When something is wrong
The portal's first page shows whether this PC is connected, and why a design could not be read. The log is in
`data\host\logs`.

| What you see | What to do |
|---|---|
| "Autodesk is signed out" | Open Inventor on the PC and sign in. The worker goes on by itself |
| "Inventor did not finish within 15 minutes" | Open that version in Inventor yourself to see whether it shows a message |
| "The server refused this PC's token" | Make a new token (`cancel-host`, then `create-host`) and run `sign-in` again. No restart is needed |
| A failed version that should be tried again | On the server: `sudo plank-server extract PROJECT` |

The token is stored as plain text in `data\host\sign-in.json`. If the PC is lost, run
`sudo plank-server cancel-host "Shop PC"` on the server.

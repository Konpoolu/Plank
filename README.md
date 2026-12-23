# Plank

Plank gives programmers and their AI tools the numbers that only the CAD knows: gear ratios, motor ports, masses, mount
positions. A designer pushes an Autodesk Inventor model. Plank reads it with Inventor and writes a versioned text cache,
`CAD.md`. Programmers then ask Claude Code or another AI tool, and each answer names the part and the CAD version it came
from.

```
Designer's PC            Linux server                      Windows PC with Inventor
 push a version  ----->  stores and releases it  ------->  reads it
                         writes CAD.md           <-------  sends what it found
Programmer's AI tool <-- answers over MCP
```

- **The values are read by ordinary code.** No AI model takes part in reading the CAD or in writing `CAD.md`.
- **Gear ratios are worked out** from the gears that mesh. Where that is not certain, Plank gives the reason and no ratio.
- **Redaction is on by default.** AI tools get placeholders in place of names and values, and a gateway puts the real
  ones back in the replies ([how, and its limits](docs/redaction.md)).
- **Also in it:** a file manager with versions and check-out, edits that a person approves, a small local model that
  answers questions, and a simulation in MuJoCo that a robot program can drive.

Three high school students built Plank with Claude Code for the 2027 Presidential SI Challenge. It was tried on real
FRC and FTC robots. It is young: read the [known issues](docs/KNOWN-ISSUES.md) before you rely on it.

## Install
Choose **Code > Download ZIP** on this page and extract the whole file. Each person needs only their own program:

| Who | Start this | What it needs |
|---|---|---|
| Whoever runs the server | `sudo bash install/linux-server.sh` | Linux with systemd. NixOS has [its own way](docs/server-setup.md) |
| One Windows PC that reads the CAD | `install\Install Plank worker.cmd` | Inventor 2027, signed in, and a token from the server |
| Each designer | `install\Install Plank for designers.cmd` | Windows. Inventor, to check for missing files |
| Programmers who want the simulation | `install\Install Plank simulation.cmd` | Windows. Elsewhere: `pip install ".[sim]"` |
| Programmers who use an AI tool | Nothing. [Connect it](docs/ai-tools.md) | Claude Code, or another tool that speaks MCP |

Install the server first and make the first admin with `sudo plank-server create-admin NAME`. The admin makes an account
for everyone else in the portal.

- The installers need the internet. They fetch Python and the libraries into Plank's own folder and change no other
  Python. On Windows they need no administrator rights.
- Windows may warn about a file from the internet, because the installers are not signed. They are short text files, so
  you can read them first.
- **Update:** download the new version and run the same installer again. Your settings and data stay. Update the
  server and the PCs together.
- **Remove:** "Uninstall Plank ..." in the Start menu, or `sudo bash install/uninstall-linux-server.sh`. Neither deletes
  CAD or settings.
- The local model is optional and is set up by hand: [docs/agent.md](docs/agent.md).

## Read more
| | |
|---|---|
| [Server](docs/server-setup.md), [Windows PC](docs/host-setup.md) | Setting up, backup, reaching the server from outside |
| [File manager](docs/file-manager.md) | How designers push and pull |
| [AI tools](docs/ai-tools.md), [redaction](docs/redaction.md) | For programmers |
| [Naming convention](docs/naming-convention.md) | What designers name so that programmers can find it. It is a setting |
| [Plan](docs/PLAN.md), [decisions](docs/DECISIONS.md) | How it is built, and why |
| Results: [Inventor](docs/inventor-test-results.md), [AI tools](docs/ai-tools-results.md), [agent](docs/agent-results.md), [redaction](docs/redaction-results.md), [file manager](docs/file-manager-results.md), [speed](docs/speed.md) | What was measured, failures included |

## Work on the code
Python 3.13 or newer:

```
python -m venv .venv
.venv\Scripts\activate          (Linux: source .venv/bin/activate)
python -m pip install -e ".[dev]"
python check.py
```

The tests need no Inventor: they use an invented robot. [CLAUDE.md](CLAUDE.md) has the rules for the code.

## License
Copyright (C) 2026 the Plank authors. Plank is free software under the GNU General Public License, version 3 or
later ([LICENSE](LICENSE)), without any warranty.

Files from others in `examples/` keep their own licenses: Gradle's wrapper, WPILib's build templates and CTRE's
`vendordeps` file. Autodesk and Inventor are trademarks of Autodesk, Inc., which has no part in this project.

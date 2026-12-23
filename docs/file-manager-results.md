# File manager: measured results

Only real measurements. Add a date, the computers and what was not covered.

## Push and pull of real CAD, 2026-12-15
Copies of the team's CAD, pushed from the project lead's PC (Wi-Fi) to the Linux server (2 cores, 7.4 GB RAM, wired), then
pulled into an empty workspace on the same PC. Everything went through an SSH tunnel, because the server's port was
not open yet, so a direct connection may differ. One run each.

| Project | Files | Size sent | First push | Pull into an empty folder |
|---|---|---|---|---|
| FRC parts library | 1,508 | 3.7 GB | 143.6 s | 93.3 s |
| FTC parts library | 1,307 | 0.8 GB | 41.2 s | 24.3 s |
| Robot 1 | 306 | 318 MB | 14.1 s | 8.0 s |
| Robot 2 | 151 | 126 MB | 5.6 s | 3.3 s |
| Robot 3 | 158 | 156 MB | 5.9 s | 4.0 s |

- **All 3,430 pulled files had the same SHA-256 as the originals.** None was missing or extra.
- The server's memory peaked at 78 MB over the whole test.
- The files take 4.8 GB on the server's disk; contents that occur twice are stored once. The database takes 1 MB.
- Recording a release took 1.0 to 2.3 s, which includes waiting for the server's disk.
- `plank status` with nothing changed took 0.7 to 0.9 s, the start of Python included.
- For comparison, copying 200 MB of zeros with a bare `ssh` took 13.4 s (15 MB/s). The largest push averaged 26 MB/s.

## Behind an HTTPS proxy, 2026-12-15
Not Tailscale Funnel itself, whose speed is unknown until it is switched on. A test server on the Linux server stood
behind a small HTTPS proxy that forwards requests with the same code as Tailscale 1.104.5, reached from the PC on the
home network through an SSH tunnel. Made-up files, one run of `deploy/try_outside.py`.

| What | Size | Time | Speed |
|---|---|---|---|
| Push 300 small files | 15 MB | 2.5 s | 6.0 MB/s |
| Push one file | 460 MB | 17.9 s | 25.7 MB/s |
| Pull 300 small files | 15 MB | 1.8 s | 8.4 MB/s |
| Pull one file | 460 MB | 12.9 s | 35.6 MB/s |

- All 301 files came back identical.
- 460 MB each way held to 1.2 MB/s took 374 s and was not cut off.
- Through the real Tailscale program, with a private test network in place of an account: 460 MB each way took 4.3 s and
  4.2 s on the server itself. It replaced an `X-Forwarded-For` that the visitor had made up with the visitor's own address.

## The finished file manager, 2026-12-15
The same PC, server and SSH tunnel. One run each, with `--no-check` where Inventor is not mentioned.

| What | Result |
|---|---|
| Small push: 3 changed files, 2 MB | 0.4 s for the transfer and release, 1.6 s for the whole command |
| Pull of that push | 0.5 s, 1.0 s for the whole command |
| Check for missing files with Inventor before a push | 40 s the first time, then about 23 s |
| Push of 480 MB of new files | 21.7 s |
| Client killed 5 s into that push | Nobody saw a new version. The same command then worked |
| Two designers push from the same version | The second was refused, and their file was untouched |
| Pulled files compared with the pushed ones | 158 of 158 identical |
| Server memory, highest | 71 MB |
| Longest moment that the window did not react, during a push with the check | 0.16 s and 0.33 s in two runs |

Backup of 3,287 contents, 5.1 GB, to a folder **on the server's own SSD**. An external drive will be slower.

| What | Time |
|---|---|
| First backup | 54.5 s |
| Backup with nothing new, which reads every file on both sides again | 37.8 s |
| Restore into an empty folder | 60.0 s |

- Every restored file matched its hash, and a robot pulled from the restored server was identical (158 files).
- `deploy/linux/plank.nix` ran in a virtual machine: the server started, opened its port in the firewall, came back after
  being killed, refused to back up without the drive, and backed up (an empty server) to a second virtual disk.

**Not covered in this section**: the real external drive, a connection without the tunnel, several designers at once over the network, and
weeks of use.

## Making it faster, 2026-12-15
"Before" is `main` after pull request 11, "after" is that plus the review's changes. Copies of real CAD.

### Check for missing files with Inventor
| What | Before | After |
|---|---|---|
| Walking through the parts of 614 assemblies from the robots and libraries, Inventor already open | 293 s | 107 s |
| The whole check during a push, first series of 4 | 20.5 to 30.0 s | 17.3 to 18.0 s |
| The whole check during a push, second series of 4 | 24.8 to 44.4 s | 14.8 to 22.0 s |

- Both ways gave the same answer for all 614 assemblies, and for 3 parts whose source file was missing. Two more
  assemblies could not be opened at all.
- The file list, sizes and times of the CAD folder were the same afterwards.
- What is left is mostly Inventor itself: about 6 s to start and 1 to 7 s to open the robot.
- "Before" ran first in both series, so it may have paid more for files that Windows had not yet read.

### Everything else, server on the same PC
Median of 3 runs each, taken in turn.

| What | Before | After |
|---|---|---|
| First push of the main library, 3.7 GB | 19.5 s | 20.1 s |
| Pull of that library into an empty folder | 27.4 s | 21.5 s |
| Pull of a robot, 306 files, into an empty folder | 5.0 s | 4.1 s |
| `plank status` of the library, nothing changed | 0.83 s | 0.78 s |
| Push of one new file | 0.90 s | 0.83 s |

About 0.5 s of every command is Python starting and loading its libraries.

### Over Wi-Fi to the Linux server
Nothing that can be measured: the library took 152 and 159 s to push before, 144 and 152 s after, and 94 and 109 s to pull
before, 105 and 106 s after. The connection is the limit. A cable or a direct connection without SSH may be faster; neither
was tried. Sending 8 files at once instead of 4 made no clear difference either, so it stayed at 4. Compressing files was not
worth it: the library would only shrink by 2%.

**Not covered**: several designers at once, and a robot much larger than these.

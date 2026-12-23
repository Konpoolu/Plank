# Setting up the Linux server

There are two ways. On **Ubuntu, Debian, Fedora and others with systemd**, use the installer. On **NixOS**, use
[`deploy/linux/plank.nix`](../deploy/linux/plank.nix). Both run the same service with the same limits, and both give the
command `plank-server`.

## With the installer
```bash
sudo bash install/linux-server.sh
sudo plank-server create-admin NAME
```

The second one prints a link to choose a password. Add `--designer` if this person also pushes CAD. The installer finds this
computer's address by itself; `--address` and `--port` change it. Other computers reach the server only if your firewall
lets them, and the installer shows the command for `ufw` and `firewalld`.

- **Settings:** `/etc/plank/server.yaml`, then `sudo systemctl restart plank`. [`config/server.yaml`](../config/server.yaml)
  explains every one. The naming convention is in `/etc/plank/convention.yaml`.
- **Update:** run the same script from the new version. It copies the database to `/var/lib/plank/before-update-...` first,
  because older code cannot open it afterwards.
- **Backup:** mount a drive, set `backup_folder` in the settings, make sure that the user `plank` owns that folder, run
  `sudo plank-server prepare-backup`, and run the installer again. It then makes a backup every night at 3:00.
  **Restore** is as below.
- **From outside:** install Tailscale yourself, run `sudo tailscale up`, set `public_url: https://NAME.YOUR-TAILNET.ts.net` and
  `secure_cookies: true` in the settings, restart Plank, then do steps 1, 2, 5 and 6 of **Reaching the server from outside**.
- **Remove:** `sudo bash install/uninstall-linux-server.sh`. The data and the settings stay.

Tried on 2026-12-23 on Ubuntu 26.04 in WSL only.

The rest of this page is for NixOS. Everything about the service is in `plank.nix`: the server, its port on the home
network, and the backup every night at 3:00.

## Install on NixOS
1. Put this repository on the server, for example in `/home/YOU/plank`. Write this computer's address and network card in
   `deploy/linux/plank.local.nix`, which git ignores. `ip address` shows both:

   ```nix
   { address = "192.168.1.10"; networkCard = "enp0s25"; }
   ```
2. Add it to the `imports` in `/etc/nixos/configuration.nix`:

   ```nix
   imports = [
     ./hardware-configuration.nix
     /home/YOU/plank/deploy/linux/plank.nix
   ];
   ```
3. Run `sudo nixos-rebuild switch`. The server now starts by itself, also after a power cut or a crash.
4. Make the first admin: `sudo plank-server create-admin NAME`. Add `--designer` if this person also pushes CAD. Open the
   link it prints to choose a password.

**Update:** get the new code in that folder, then run `sudo nixos-rebuild switch` again. The server keeps running the old
code until then. The database brings itself up to date, and older code cannot open it afterwards. So copy it first:

```
sudo systemctl stop plank
sudo mkdir /var/lib/plank/before-update
sudo sh -c 'cp -a /var/lib/plank/plank.sqlite3* /var/lib/plank/before-update/'
sudo nixos-rebuild switch
```

To go back: stop Plank, delete every `plank.sqlite3*` in `/var/lib/plank`, copy those from `before-update` there, and run `sudo nixos-rebuild switch --rollback`. Versions pushed since then are lost.

**Undo:** remove the line and run the same command. The data stays in `/var/lib/plank`.

## Tools for development (optional)
The service does not need these. They let people and Claude run the tests on the server. In
`/etc/nixos/configuration.nix`, add to `environment.systemPackages`:

```nix
(python313.withPackages (p: with p; [
  fastapi uvicorn pydantic jinja2 python-multipart pyyaml openpyxl python-docx pypdf httpx pytest
]))
sqlite
jq
```

Then run `sudo nixos-rebuild switch`. This also starts the Plank code that is in the server's folder, so if that code is
newer than what is running, follow **Update** above.

When Plank gets a new Python dependency, add it in two places: here for the tests, and in `plank.nix` if the server uses it.

Run the tests in a copy of the repository, not in the folder that the service is built from:
`PYTHONPATH=src python -m pytest -q`. Tested 2026-12-16: 1250 pass and 10 are skipped, in about 8 minutes.

## The backup drive
The whole drive is erased, so check its name with `lsblk` first. Here it is `sdX1`.

1. `sudo mkfs.ext4 -L PLANK-BACKUP /dev/sdX1`
2. `sudo chown plank: /mnt/plank-backup` (the drive connects by itself when that folder is used)
3. `sudo plank-server prepare-backup`, which refuses a folder that is not on another disk
4. `sudo systemctl start plank-backup` makes the first backup now

Each backup copies the database, then the files that the drive lacks. It also reads every file on both sides again and
repairs a damaged one from the other side. 30 copies of the database are kept. The drive holds all CAD and the password
hashes, so keep it somewhere safe.

**Is it working?** Admins see the time of the last complete backup on the first page, in red after 36 hours. Otherwise:
`systemctl status plank-backup`. An unplugged drive fails the backup; it never writes to the server's own disk instead.

## Restore
On the old server or a new one, with the drive connected:

1. `sudo systemctl stop plank`
2. If `/var/lib/plank` holds an old server, move its contents away. A restore never overwrites one.
3. `sudo plank-server restore-backup`. For an older one, add `--snapshot plank-20261215-030000.sqlite3`
4. `sudo systemctl start plank`

Every file is checked against its hash. Accounts, tokens and check-outs come back as they were at that backup. Anything
pushed after it is gone from the server, but still on the PCs that had it. Plank notices that on each PC, replaces
nothing, and shows those files as changes, so that someone can push them again.

The backup does not hold `CAD.md`, because Inventor can make it again. After a restore, run
`sudo plank-server extract PROJECT` once for each design. If you put back only the database beside newer files, delete
`/var/lib/plank/cache` first.

## Reaching the server from outside
Tailscale Funnel gives the server a public `https://` address, so designers install nothing but Plank. It is off by
default, and the settings alone never switch it on: that takes a command, typed on the server. Once it is on, anyone on
the internet can open the sign-in page, and strangers will find it: the address is listed publicly with its certificate.

### 1. Before switching on
- [ ] The server runs the newest code (**Update**, above).
- [ ] The backup drive is connected and the first page shows a backup.
- [ ] Every account has a strong password of its own. To change one: as an admin, open **Accounts** and make a new link,
      then choose a long random password from a password manager. Do this while the server is still private.
- [ ] On the Tokens page, cancel every token that you do not recognise or need. A new password does not cancel tokens.
- [ ] Accounts that nobody uses are disabled.

### 2. The Tailscale account
1. Make an account at <https://login.tailscale.com/start>. You sign in with another account, such as Google or GitHub, so
   turn on two-factor sign-in **there**. Whoever controls this account controls the connection to the server.
2. In the admin console, open **DNS**. Choose a tailnet name you like now: it becomes part of the address. Check that
   MagicDNS is on.
3. Add no other people or computers. They could reach every port of the server, not only Plank.

### 3. Install Tailscale on the server
In `~/plank/deploy/linux/plank.local.nix`, add `tailscale = true;` before the last `}`. Then:

```bash
sudo nixos-rebuild switch
sudo tailscale up --accept-dns=false --hostname=plank
```

The last one shows an address. Open it on your PC, sign in and approve the server. Then ask for the server's public name:

```bash
tailscale status --json | grep -m1 DNSName
```

### 4. Tell Plank its public name
In the same file, add the name from step 3, without the dot at its end: `publicName = "plank.YOUR-TAILNET.ts.net";`
Then run `sudo nixos-rebuild switch`.

From now on one-time links start with `https://` and passwords are accepted only there. At home,
`http://192.168.1.10:8420` sends people on to that address to sign in. The file manager keeps working at the home
address, which is faster for large files. Without this step Plank refuses every visitor from outside.

### 5. Switch it on
```bash
sudo tailscale funnel --bg 8420
```

The first time it shows an address where you approve Funnel and HTTPS. Run the command again if it stopped there. It
stays on after a restart, until you switch it off.

### 6. Check that it works
1. Turn off Wi-Fi on a phone and open `https://plank.YOUR-TAILNET.ts.net`. The sign-in page should appear. A new address
   can take several minutes to work everywhere.
2. Sign in there as a designer and make a token of the kind "File manager", named `connection test`.
3. Connect this PC to the phone's hotspot. The test uses **about 950 MB of mobile data**, or less with `--large-mb 50`.
   In a copy of this repository with Plank installed (CLAUDE.md, Commands), run:

   ```powershell
   .venv\Scripts\python deploy\try_outside.py https://plank.YOUR-TAILNET.ts.net
   ```

   It should end with `WORKS` and the speeds. Write those in `docs/file-manager-results.md`.
4. **Clean up:** cancel the `connection test` token. The script deletes its files on the PC. The server keeps them
   (475 MB each run, also in the backup) in the project `connection-test`, because released versions cannot be deleted.

A designer then types the public name in Plank, with a token made on the same address.

### Switch it off at once
```bash
sudo tailscale funnel reset
tailscale funnel status
```

The second one should say `No serve config`. To break transfers that are still running too:
`sudo systemctl restart tailscaled`. Away from home, remove the server on the **Machines** page of Tailscale's admin console.

The file manager still works at the home address, but nobody can sign in to the pages until Funnel is on again or you
put everything back:

1. `sudo tailscale funnel reset`
2. Take `tailscale` and `publicName` out of `plank.local.nix`.
3. `sudo nixos-rebuild switch`

Keep that order. Tailscale remembers that Funnel was on, so without the first command the server would be public again
as soon as Tailscale is installed again.

**Later:** Tailscale signs a computer out after 180 days. To prevent that, choose **Disable key expiry** for the server on
the Machines page. If Funnel is too slow, use Tailscale privately: each designer installs it, and nothing is public.

## Opening a project to AI tools
With redaction on, which is the default, this is not needed and does not count: AI tools read every design, with
placeholders for its names and values ([redaction.md](redaction.md)). The rest of this section is for redaction off.

Claude Code can read a project only after this, and then its text leaves the server ([ai-tools.md](ai-tools.md)). Add
`aiProjects` to the line in `~/plank/deploy/linux/plank.local.nix`, keep what is there, and run `sudo nixos-rebuild switch`:

```nix
{ address = "192.168.1.10"; networkCard = "enp0s25"; aiProjects = [ "demo" ]; }
```

To close it again, take the name out and run the same command.

## Where things are
| What | Where |
|---|---|
| Database, CAD files | `/var/lib/plank` |
| Logs | `/var/lib/plank/logs`, and `journalctl -u plank` |
| Settings (NixOS) | the top of `plank.nix`, and `plank.local.nix` beside it for the connection from outside and for AI tools; all of them are explained in `config/server.yaml` |

# Plank on a NixOS server: the server itself, its port, and the nightly backup.
# How to install it: docs/server-setup.md
{ lib, pkgs, ... }:
let
  # --- Settings for this computer ---
  # Put your own values in plank.local.nix beside this file: docs/server-setup.md
  address = local.address or ""; # what people type in a browser, such as "192.168.1.10"
  networkCard = local.networkCard or ""; # the port is opened only on this one, such as "enp0s25"
  port = 8420;
  backupFolder = "/mnt/plank-backup"; # where the external drive appears
  backupLabel = "PLANK-BACKUP"; # the name the drive was given when it was formatted

  # The connection from outside: docs/server-setup.md, "Reaching the server from outside".
  # This server's own values go in plank.local.nix beside this file, because git refuses to update a changed plank.nix.
  local = if builtins.pathExists ./plank.local.nix then import ./plank.local.nix else { };
  # true installs Tailscale. Even then nothing is public until you type the command that starts Funnel.
  tailscale = local.tailscale or false;
  # What Tailscale named this server, such as "plank.example.ts.net". Passwords then need HTTPS.
  publicName = local.publicName or "";

  outside = tailscale && publicName != "";
  # Projects whose CAD text AI tools may read, such as [ "demo" ]: see ai_projects in config/server.yaml
  aiProjects = local.aiProjects or [ ];

  python = pkgs.python313.withPackages (
    p: with p; [
      fastapi
      jinja2
      openpyxl
      pydantic
      pypdf
      python-docx
      python-multipart
      pyyaml
      uvicorn
    ]
  );
  # JSON is also YAML. What is not here has the default in src/plank/server/settings.py: the service runs in
  # /var/lib/plank, where there is no config folder
  settings = pkgs.writeText "plank-server.yaml" (
    builtins.toJSON (
      {
        address = "0.0.0.0";
        inherit port;
        public_url = if outside then "https://${publicName}" else "http://${address}:${toString port}";
        data_folder = "/var/lib/plank";
        convention_file = "${../../config/convention.yaml}";
        gear_words_file = "${../../config/gears.yaml}";
        backup_folder = backupFolder;
        ai_projects = aiProjects;
      }
      // lib.optionalAttrs outside { secure_cookies = true; }
    )
  );
  # Plank's code is copied into the Nix store, so after `git pull` run nixos-rebuild to use the new code
  plank = pkgs.writeShellScript "plank" ''
    export PYTHONPATH=${../../src} PYTHONDONTWRITEBYTECODE=1
    exec ${python}/bin/python -m plank.server --settings ${settings} "$@"
  '';
  # The same limits for the server and the backup: they can write only where they must
  service = {
    User = "plank";
    Group = "plank";
    WorkingDirectory = "/var/lib/plank";
    StateDirectory = "plank";
    StateDirectoryMode = "0700"; # the database holds password hashes
    UMask = "0077";
    NoNewPrivileges = true;
    PrivateTmp = true;
    ProtectHome = true;
    ProtectSystem = "strict";
  };
in
{
  users.users.plank = {
    isSystemUser = true;
    group = "plank";
    home = "/var/lib/plank";
  };
  users.groups.plank = { };

  systemd.services.plank = {
    description = "Plank server";
    wantedBy = [ "multi-user.target" ];
    after = [ "network.target" ];
    serviceConfig = service // {
      ExecStart = "${plank} run";
      Restart = "always";
      RestartSec = 5;
      # The second barrier, if a request makes Plank use far too much: it is ended and started again, and the rest of the
      # laptop (7 GB) goes on. The largest result that it accepts needs about half of this
      MemoryMax = "4G";
    };
  };

  systemd.services.plank-backup = {
    description = "Plank backup to the external drive";
    serviceConfig = service // {
      Type = "oneshot";
      ExecStart = "${plank} backup";
      ReadWritePaths = [ "-${backupFolder}" ];
    };
  };
  systemd.timers.plank-backup = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnCalendar = "03:00";
      Persistent = true; # if the server was off at 3:00, do it when it starts
    };
  };

  # The drive is connected when something needs it, and the server starts without it too
  fileSystems.${backupFolder} = {
    device = "/dev/disk/by-label/${backupLabel}";
    fsType = "ext4";
    options = [
      "nofail"
      "x-systemd.automount"
      "x-systemd.device-timeout=10s"
    ];
  };

  # It only makes connections outwards, so it needs no open port. Its sign-in is kept in /var/lib/tailscale, not here.
  services.tailscale = lib.mkIf tailscale {
    enable = true;
    disableTaildrop = true; # nobody needs to send files to the server this way
  };
  assertions = [
    {
      assertion = address != "" && networkCard != "";
      message = "plank.nix: write address and networkCard in plank.local.nix beside it (docs/server-setup.md, Install)";
    }
    {
      assertion =
        publicName == "" || builtins.match "[a-z0-9-]+\\.[a-z0-9-]+\\.ts\\.net" publicName != null;
      message = "plank.nix: publicName must look like plank.example.ts.net, without https:// and without a / at the end";
    }
  ];

  networking.firewall.interfaces.${networkCard}.allowedTCPPorts = [ port ];

  # `sudo plank-server create-admin NAME`, and the other commands, as the user that owns the data
  environment.systemPackages = [
    (pkgs.writeShellScriptBin "plank-server" ''
      cd /var/lib/plank && exec ${pkgs.util-linux}/bin/runuser -u plank -- ${plank} "$@"
    '')
  ];
}

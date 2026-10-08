# App Updates for Omarchy

A refresh icon on the right of the bar, after **Task Manager**, with a badge showing how many updates are waiting. Click it or press **Super+Shift+V**.

## What the buttons do

| Button | Updates | Why |
|---|---|---|
| **Update** on an AUR row | only that AUR package (`yay -S`) | AUR packages are built one at a time anyway |
| **Update** on a Flatpak row | only that app (user or system installation) | Flatpak apps are self-contained |
| **Update system** | all official Arch packages, through Omarchy's full `omarchy-update -y` (which also covers AUR, keyring, snapshots, migrations) | Arch does not support updating official packages one by one: partial upgrades can break the system |
| **Update all** (top) | system, then AUR, then every Flatpak app | one click for everything |

**Refresh** only checks; it never installs anything. The list refreshes itself after every update and every 30 minutes.

## How it runs

- No terminal opens. Updates run in a background **user systemd service**, so they survive a shell reload. An exclusive lock allows one update at a time.
- If a password is needed, a graphical Zenity dialog asks for it via a plugin-scoped `sudo` shim. System Flatpak uses its own Polkit dialog. Never type a password into this panel; the plugin never sees, logs, or stores it.
- Omarchy's interactive questions are skipped instead of waiting forever. Orphaned packages are kept (remove them later with `omarchy-update-orphan-pkgs` in a terminal), and nothing reboots automatically. When a reboot is needed (kernel, Hyprland, or Omarchy's reboot flag), the panel and tooltip say so.
- The sleep inhibitor runs as your user so Omarchy can release it after the update — Omarchy may start it through `sudo` or `pkexec` when there is no terminal, so both runners are plugin-scoped shims, and a no-terminal update can always release its own blocker.
- Logs: `~/.local/state/omarchy/app-updates/update.log` (private). System updates also write `/tmp/omarchy-update.log` for Omarchy's own log check.
- Checking uses a private package database, so it cannot collide with other `checkupdates` runs, and it retries once on a temporary failure.

If Omarchy hits a problem that needs a decision, the update stops and shows a failure instead of opening a terminal. Review the log and fix it manually before retrying. Nothing updates when you install or open the plugin.

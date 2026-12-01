# App Updates for Omarchy

A refresh icon on the Omarchy bar with a badge showing how many updates are waiting. Click it to see pending system (Arch), AUR, and Flatpak updates and apply them without opening a terminal.

## Install

```bash
omarchy plugin add https://github.com/Murali-lns/omarchy-app-updates.git --enable
```

Place the widget on the bar if Omarchy does not do it for you:

```bash
omarchy bar put io.github.murali-lns.app-updates --section right
```

Optional keyboard shortcut (add it to your own Hyprland bindings; the plugin does not change them):

```bash
omarchy-shell io.github.murali-lns.app-updates toggle
```

## Remove

```bash
omarchy plugin remove io.github.murali-lns.app-updates
```

Removal leaves the private state folder `~/.local/state/omarchy/app-updates/` behind; delete it by hand if you want.

## Requirements

- Omarchy 4.x shell (Quickshell)
- `python3`, `pacman-contrib` (`checkupdates`), `yay` and a `systemd` user session, all part of a standard Omarchy install
- `zenity` for the password dialog: `omarchy pkg add zenity`
- Optional: `flatpak`. Without it the Flatpak rows are simply absent

## What the buttons do

| Button | Updates | Why |
|---|---|---|
| **Update** on an AUR row | only that AUR package (`yay -S`) | AUR packages are built one at a time anyway |
| **Update** on a Flatpak row | only that app (user or system installation) | Flatpak apps are self-contained |
| **Update system** | all official Arch packages, through Omarchy's full `omarchy-update -y` (which also covers AUR, keyring, snapshots, migrations) | Arch does not support updating official packages one by one: partial upgrades can break the system |
| **Update all** (top) | system, then AUR, then every Flatpak app | one click for everything |

**Refresh** only checks; it never installs anything. The list refreshes itself after every update and every 30 minutes. Nothing updates when you install or open the plugin.

## Permissions and privacy

- The panel itself runs with ordinary user permissions. Installing packages needs root, so system and AUR updates call `sudo` through Omarchy's own updater, and system Flatpak updates use Flatpak's Polkit prompt.
- A plugin-scoped `sudo` wrapper (`bin/sudo`, only on the update job's `PATH`) forces sudo's graphical askpass path: a Zenity password dialog (`askpass.sh`). The password goes from Zenity straight to sudo through a pipe. The plugin never sees, logs, or stores it.
- The password dialog closes after 2 minutes. An unanswered prompt then stops the update with a clear message instead of leaving it waiting forever. While a prompt is open, the panel says "Waiting for your password".
- Omarchy's own updater may also show one Polkit prompt for its sleep inhibitor.
- `bin/pkexec` is a second scoped wrapper for older Omarchy releases that started that inhibitor through `pkexec`: it runs only that exact inhibitor command as your user and passes everything else to the real `pkexec`.
- The plugin never edits sudoers, never stores credentials, and does not change your shell or Hyprland configuration.

## How it runs

- Updates run in a background **user systemd service** (`systemd-run --user`), so they survive a shell reload. An exclusive lock allows one update at a time.
- Omarchy's interactive questions are skipped instead of waiting forever. Orphaned packages are kept (remove them later with `omarchy-update-orphan-pkgs` in a terminal), and nothing reboots automatically. When a reboot is needed (kernel, Hyprland, or Omarchy's reboot flag), the panel and tooltip say so.
- Logs: `~/.local/state/omarchy/app-updates/update.log` (mode `0600`). System updates also write `/tmp/omarchy-update.log` (opened without following links, mode `0600`) for Omarchy's own log check.
- Checking uses a private package database, so it cannot collide with other `checkupdates` runs, and it retries once on a temporary failure.

If Omarchy hits a problem that needs a decision, the update stops and shows a failure instead of opening a terminal. Review the log and fix it manually before retrying.

## Tests

```bash
python3 test_updater.py
omarchy plugin validate .
```

The tests never start a real update or a password dialog.

## License

MIT, see [LICENSE](LICENSE).

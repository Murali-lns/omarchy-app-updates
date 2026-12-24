# App Updates for Omarchy

A refresh icon on the Omarchy bar with a badge showing how many updates are waiting. Click it to see pending system (Arch), AUR, and Flatpak updates and apply them. Updates run quietly in the background: system and AUR updates ask for your password once in a small dialog, and a notification tells you when they finish. If one fails, the notification and the panel offer to rerun it in Omarchy's own update terminal.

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
- Optional: `flatpak`. Without it the Flatpak rows are simply absent

## What the buttons do

| Button | Updates | Why |
|---|---|---|
| **Update** on an AUR row | only that AUR package (`yay -S`) | AUR packages are built one at a time anyway |
| **Update** on a Flatpak row | only that app (user or system installation) | Flatpak apps are self-contained |
| **Update system** | all official Arch packages, through Omarchy's full `omarchy-update -y` (which also covers AUR, keyring, snapshots, migrations) | Arch does not support updating official packages one by one: partial upgrades can break the system |
| **Update all** (top) | system, then AUR, then every Flatpak app | one click for everything |

The **refresh** icon only checks; it never installs anything. The list refreshes itself after every background update, whenever the panel opens, and every 30 minutes. Nothing updates when you install or open the plugin.

The top of the panel says how many updates are ready and when everything was last checked. If a source cannot be reached (say, the AUR is down), the panel names it, keeps the rows it last knew marked as older, and never claims you are up to date. With no updates listed, a dot on the bar icon means a check or update failed (red) or a restart is waiting. **Show versions** lists every system package with its old and new version.

## Permissions and privacy

- The panel itself runs with ordinary user permissions. System and AUR updates start with one `sudo -A` call whose askpass helper (`askpass.sh`) shows a Zenity password dialog. The password goes from Zenity straight to `sudo` through sudo's private pipe; the plugin never reads, logs or stores it.
- That one prompt covers the whole update: sudo's ticket belongs to the update's own hidden terminal, and Omarchy's updater keeps it fresh until it finishes.
- The dialog closes itself after 2 minutes. Cancelling or ignoring it stops the update before anything changes.
- System Flatpak updates use Flatpak's own Polkit prompt.
- The plugin never edits sudoers, never stores credentials, and does not change your shell or Hyprland configuration.

## How it runs

- Every update runs in a background **user systemd service** (`systemd-run --user`), so it survives a shell reload. An exclusive lock allows one at a time. Log: `~/.local/state/omarchy/app-updates/update.log` (mode `0600`); Omarchy's own `/tmp/omarchy-update.log` is written too, as its terminal would.
- System and AUR updates run inside a hidden terminal (`script`), the same way Omarchy wraps its own updater, with `-y` so Omarchy skips its start and reboot questions. It never reboots for you; the panel shows a notice when a reboot is needed.
- Nothing can wait forever on a prompt nobody sees: a watchdog ends a leftover yes/no question after 45 seconds (counted as no) and a repeated password request after 90 seconds (the update then fails and says so).
- When an update fails, the notification shows the actual error line (for example a package conflict) with an **Open in terminal** action, and the panel shows the same button.
- Checking uses a private package database, so it cannot collide with other `checkupdates` runs, and it retries once on a temporary failure.

## Tests

```bash
python3 test_updater.py
node test_update_model.mjs
omarchy plugin validate .
```

The tests never start a real update, run sudo, or open a terminal: they swap in harmless fake tools.

## License

MIT, see [LICENSE](LICENSE).

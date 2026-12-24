# App Updates for Omarchy

A refresh icon on the Omarchy bar with a badge showing how many updates are waiting. Click it to see pending system (Arch), AUR, and Flatpak updates and apply them. Flatpak updates run in the background and a notification tells you when they finish. System and AUR updates open Omarchy's own update terminal, the same one the stock update icon uses.

![App Updates panel with sample data, showing the update count, Update all, and the System, AUR and Flatpak lists](preview.png)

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
| **Update** on an AUR row | only that AUR package (`yay -S`), in Omarchy's update terminal | AUR packages are built one at a time anyway |
| **Update** on a Flatpak row | only that app (user or system installation), in the background | Flatpak apps are self-contained |
| **Update system** | all official Arch packages, through Omarchy's full `omarchy-update` in its update terminal (which also covers AUR, keyring, snapshots, migrations) | Arch does not support updating official packages one by one: partial upgrades can break the system |
| **Update all** (top) | every Flatpak app, then `omarchy-update` (system and AUR), in Omarchy's update terminal | one click for everything. Omarchy asks before it starts its part, and its reboot question comes last |

The **refresh** icon only checks; it never installs anything. The list refreshes itself after packages change (from here, a terminal, or anywhere else), whenever the panel opens, and every 30 minutes. Nothing updates when you install or open the plugin.

The top of the panel says how many updates are ready and when everything was last checked. If a source cannot be reached (say, the AUR is down), the panel names it, keeps the rows it last knew marked as older, and never claims you are up to date. With no updates listed, a dot on the bar icon means a check or update failed (red) or a restart is waiting. **Show versions** lists every system package with its old and new version.

## Permissions and privacy

- The panel itself runs with ordinary user permissions. Anything that needs your administrator password (system and AUR updates) opens Omarchy's own update terminal (`omarchy-launch-floating-terminal-with-presentation`), where `sudo` asks on that terminal as usual.
- The plugin ships no password dialog, askpass helper, or `sudo`/`pkexec` wrapper, so nothing in the plugin folder ever handles your password.
- System Flatpak updates use Flatpak's own Polkit prompt.
- The plugin never edits sudoers, never stores credentials, and does not change your shell or Hyprland configuration.

## How it runs

- Flatpak updates from a row run in a background **user systemd service** (`systemd-run --user`), so they survive a shell reload. An exclusive lock allows one at a time. Log: `~/.local/state/omarchy/app-updates/update.log` (mode `0600`). If one fails, the notification and the panel show the actual error line.
- System and AUR updates run in Omarchy's update terminal, so you see every prompt and error, and Omarchy's own reboot question. While a full Omarchy update runs, whoever started it, the panel says so and its update buttons are off. It learns this by reading `/proc/locks`; it never touches Omarchy's lock.
- The plugin never reboots for you; the panel shows a notice when a reboot is needed.
- Checking uses a private package database, so it cannot collide with other `checkupdates` runs, and it retries once on a temporary failure.

## Tests

```bash
python3 test_updater.py
node test_update_model.mjs
omarchy plugin validate .
```

The tests never start a real update or open a terminal.

## License

MIT, see [LICENSE](LICENSE).

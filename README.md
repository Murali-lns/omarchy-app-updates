# App Updates for Omarchy

A refresh icon on the Omarchy bar with a badge showing how many updates are waiting. Click it to see pending system (Arch), AUR, and Flatpak updates and apply them. Flatpak updates run in the background; system and AUR updates open Omarchy's own update terminal, the same one the stock update icon uses.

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
| **Update** on a Flatpak row | only that app (user or system installation) | Flatpak apps are self-contained |
| **Update system** | all official Arch packages, through Omarchy's full `omarchy-update` in its update terminal (which also covers AUR, keyring, snapshots, migrations) | Arch does not support updating official packages one by one: partial upgrades can break the system |
| **Update all** (top) | system, then AUR, then every Flatpak app, in Omarchy's update terminal | one click for everything |

**Refresh** only checks; it never installs anything. The list refreshes itself after every background update, whenever the panel opens, and every 30 minutes. Nothing updates when you install or open the plugin.

## Permissions and privacy

- The panel itself runs with ordinary user permissions. Anything that needs your administrator password (system and AUR updates) opens Omarchy's own update terminal (`omarchy-launch-floating-terminal-with-presentation`), where `sudo` asks on that terminal as usual.
- The plugin ships no password dialog, askpass helper, or `sudo`/`pkexec` wrapper, so nothing in the plugin folder ever handles your password.
- System Flatpak updates use Flatpak's own Polkit prompt.
- The plugin never edits sudoers, never stores credentials, and does not change your shell or Hyprland configuration.

## How it runs

- Flatpak updates run in a background **user systemd service** (`systemd-run --user`), so they survive a shell reload. An exclusive lock allows one at a time. Log: `~/.local/state/omarchy/app-updates/update.log` (mode `0600`).
- System and AUR updates run in Omarchy's update terminal, so you see every prompt and Omarchy's own reboot question. Press **Refresh** (or reopen the panel) when it finishes.
- Checking uses a private package database, so it cannot collide with other `checkupdates` runs, and it retries once on a temporary failure.

## Tests

```bash
python3 test_updater.py
omarchy plugin validate .
```

The tests never start a real update or open a terminal.

## License

MIT, see [LICENSE](LICENSE).

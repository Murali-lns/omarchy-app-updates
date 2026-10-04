# App Updates for Omarchy

The icon sits directly after **AI Agents Usage** on the right side of the bar. Open it by clicking or pressing **Super+Shift+V**.

- **Refresh** checks pending repository, AUR and installed Flatpak app updates. It never installs anything.
- A repository/AUR row's **Update all** button (or **Update system + AUR**) launches Omarchy's full `omarchy-update -y` transaction. Arch package updates cannot safely be applied one at a time. This may include keyring changes, snapshots, migrations, and service restarts; Omarchy decides whether a reboot is necessary. The plugin never auto-reboots.
- A Flatpak row's **Update** button updates that app in its user or system installation.
- Neither action opens a visible terminal. The update runs without a terminal at all, so Omarchy's interactive questions (remove orphaned packages, reboot now) are skipped instead of waiting forever: orphans are kept and the panel shows **Reboot needed** when a kernel, Hyprland, or other reboot-requiring update landed. The plugin also writes `/tmp/omarchy-update.log` for Omarchy's own log analysis. A plugin-scoped `sudo` shim forces a graphical Zenity askpass dialog if authentication is required. The sleep inhibitor is run as the user on systems that allow it so Omarchy can release it after the update. System Flatpak uses its own Polkit path. Never type a password into this panel. Passwords are not logged or stored by the plugin.
- A transient **user systemd service** keeps the update alive if the shell reloads. It holds an exclusive job lock, and completion/failure is shown in the panel. A detailed local log is at `~/.local/state/omarchy/app-updates/update.log` (private state directory). Refresh to recheck after completion.

This is intentionally unattended: if Omarchy encounters an issue that requires a decision, its updater may stop and record a failure rather than opening a terminal. Review the log and resolve it manually before retrying. An update is **not** triggered by installing or opening this plugin.

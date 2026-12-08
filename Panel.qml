import QtQuick
import QtQuick.Controls
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Ui

Panel {
  id: root
  moduleName: "io.github.murali-lns.app-updates"
  ipcTarget: moduleName
  manageIpc: false
  // Without an implicit size the bar lays this widget out at 0 px (invisible).
  implicitWidth: icon.implicitWidth
  implicitHeight: icon.implicitHeight

  readonly property string helper: Qt.resolvedUrl("updater.py").toString().replace(/^file:\/\//, "")
  property var rows: []
  property var errors: []
  property var job: ({})
  property bool launching: false
  readonly property string updateTerminal: "/usr/share/omarchy/bin/omarchy-launch-floating-terminal-with-presentation"
  property bool scanning: false
  property string notice: ""
  property real lastScanAt: 0
  readonly property bool updating: launching || job.phase === "running" || job.phase === "starting"
  readonly property bool busy: updating || startProc.running
  readonly property var systemRows: rows.filter(function(r) { return r.source === "System" })
  readonly property var aurRows: rows.filter(function(r) { return r.source === "AUR" })
  readonly property var flatpakRows: rows.filter(function(r) { return r.source.indexOf("Flatpak ") === 0 })
  readonly property color foreground: bar ? bar.foreground : Color.foreground
  readonly property color subdued: Qt.darker(foreground, 1.5)
  readonly property string fontName: bar ? bar.fontFamily : Style.font.family

  // The helper gets only what checkupdates, yay, flatpak and systemctl --user
  // need to reach this user's session; nothing else from the shell environment.
  readonly property var childEnv: {
    var env = {}
    var keys = ["HOME", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "XDG_STATE_HOME", "XDG_CACHE_HOME", "LANG"]
    for (var i = 0; i < keys.length; i++) {
      var value = Quickshell.env(keys[i])
      if (value) env[keys[i]] = String(value)
    }
    return env
  }

  function decode(raw) {
    try { return JSON.parse(raw || "{}") } catch (e) { return { error: "Invalid updater response" } }
  }
  function plural(n, word) { return n + " " + word + (n === 1 ? "" : "s") }
  function scanNow() {
    if (!scanProc.running && !updating) {
      scanning = true
      scanProc.command = ["/usr/bin/python3", "-I", "-S", helper, "scan"]
      scanProc.running = true
    }
  }
  function refreshStatus() {
    if (!statusProc.running) {
      statusProc.command = ["/usr/bin/python3", "-I", "-S", helper, "status"]
      statusProc.running = true
    }
  }
  function applyUpdate(kind, installation, appid) {
    if (busy) return
    launching = true
    notice = "Starting update…"
    startProc.command = ["/usr/bin/python3", "-I", "-S", helper, "start", kind, installation || "", appid || ""]
    startProc.running = true
  }
  onOpenedChanged: if (opened) { refreshStatus(); scanNow() }

  Process {
    id: scanProc
    running: false
    clearEnvironment: true
    environment: root.childEnv
    command: []
    stdout: StdioCollector { id: scanOut; waitForEnd: true }
    onExited: function(code) {
      root.scanning = false
      root.lastScanAt = Date.now()
      var value = root.decode(scanOut.text)
      if (code !== 0 || value.error) {
        root.errors = [value.error || "Could not check for updates (exit " + code + ")"]
        return
      }
      // Build a new array: mutating a var property in place does not notify QML.
      var problems = (value.errors || []).slice()
      if (value.truncated) problems.push("List is truncated; refresh after updating.")
      root.rows = value.rows || []
      root.errors = problems
    }
  }
  // Past this the helper is stuck: its own tool timeouts add up to less.
  Timer {
    interval: 300000
    running: scanProc.running
    onTriggered: scanProc.running = false
  }
  Process {
    id: statusProc
    running: false
    clearEnvironment: true
    environment: root.childEnv
    command: []
    stdout: StdioCollector { id: statusOut; waitForEnd: true }
    onExited: function(code) {
      if (code !== 0) return
      var next = root.decode(statusOut.text)
      if (next.error) { root.notice = next.error; return }
      root.job = next
      if (next.phase === "running" || next.phase === "complete" || next.phase === "failed" || next.phase === "interrupted") {
        root.launching = false
        root.notice = ""
      }
      // Rescan whenever a job finished after the last scan. This also covers
      // Omarchy restarting the shell mid-update, which loses in-memory state.
      if (next.phase !== "running" && next.phase !== "starting" && next.finished
          && next.finished * 1000 > root.lastScanAt) root.scanNow()
    }
  }
  // Past this the helper is stuck: its own tool timeouts add up to less.
  Timer {
    interval: 20000
    running: statusProc.running
    onTriggered: statusProc.running = false
  }
  Process {
    id: startProc
    running: false
    clearEnvironment: true
    environment: root.childEnv
    command: []
    stdout: StdioCollector { id: startOut; waitForEnd: true }
    onExited: function(code) {
      var value = root.decode(startOut.text)
      root.launching = !!value.started
      root.notice = value.error || (code ? "Update could not start" : "")
      root.refreshStatus()
    }
  }
  // Past this the helper is stuck: its own tool timeouts add up to less.
  Timer {
    interval: 30000
    running: startProc.running
    onTriggered: startProc.running = false
  }
  Timer {
    interval: 1800000
    running: true
    repeat: true
    triggeredOnStart: true
    onTriggered: { root.refreshStatus(); root.scanNow() }
  }
  Timer {
    interval: 5000
    running: root.opened || root.updating
    repeat: true
    triggeredOnStart: true
    onTriggered: root.refreshStatus()
  }
  // Cheap background status check so a job that finished while the panel was
  // closed (or across a shell restart) still clears the badge via a rescan.
  Timer {
    interval: 60000
    running: !root.opened && !root.updating
    repeat: true
    onTriggered: root.refreshStatus()
  }
  IpcHandler {
    target: root.moduleName
    function open(): void { root.open() }
    function close(): void { root.close() }
    function show(): void { root.open() }
    function hide(): void { root.close() }
    function toggle(): void { root.toggle() }
    function refresh(): string { root.scanNow(); return "ok" }
    function summary(): string {
      return JSON.stringify({ width: root.width, opened: root.opened, total: root.rows.length,
                              system: root.systemRows.length, aur: root.aurRows.length,
                              flatpak: root.flatpakRows.length, errors: root.errors, phase: root.job.phase || "", lastScanAt: root.lastScanAt })
    }
  }
  BarIconButton {
    id: icon
    anchors.fill: parent
    bar: root.bar
    text: "\uf021"
    active: root.updating || root.rows.length > 0 || !!root.job.reboot
    // The count badge is the notice. Do not paint the glyph in the urgent color.
    useActiveColor: false
    tooltipText: root.updating ? "Updating in background"
               : root.job.reboot ? root.job.reboot
               : root.rows.length === 0 ? "Everything is up to date"
               : root.plural(root.rows.length, "update") + " available"
    onPressed: root.toggle()

    Rectangle {
      visible: root.rows.length > 0
      width: Style.space(13)
      height: width
      radius: width / 2
      color: Color.accent
      anchors.right: parent.right
      anchors.top: parent.top
      Text {
        anchors.centerIn: parent
        textFormat: Text.PlainText
        text: root.rows.length > 9 ? "9+" : String(root.rows.length)
        color: Color.popups.background
        font.family: root.fontName
        font.bold: true
        font.pixelSize: Style.font.caption * 0.65
      }
    }
  }
  KeyboardPanel {
    id: popup
    anchorItem: icon
    owner: root
    bar: root.bar
    open: root.opened
    focusTarget: keyCatcher
    contentWidth: popup.fittedContentWidth(Style.space(400))
    contentHeight: popup.fittedContentHeight(content.implicitHeight, Style.space(560))

    PanelKeyCatcher {
      id: keyCatcher
      anchors.fill: parent
      onMoveRequested: function(dx, dy) {
        if (dy) list.contentY = Math.max(0, Math.min(list.contentHeight - list.height,
                                                       list.contentY + dy * Style.space(52)))
      }
      onCloseRequested: root.close()
      onTabRequested: function(direction) { root.switchPanel(direction) }
      onTextKey: function(value) { if (value === "r" || value === "R") root.scanNow() }

      Flickable {
        id: list
        anchors.fill: parent
        contentWidth: width
        contentHeight: content.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        flickableDirection: Flickable.VerticalFlick
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

        Column {
          id: content
          width: list.width
          spacing: Style.space(10)

          Text {
            textFormat: Text.PlainText
            text: "Updates"
            color: root.foreground
            font.family: root.fontName
            font.bold: true
            font.pixelSize: Style.font.heading
          }
          Text {
            width: parent.width
            wrapMode: Text.WordWrap
            textFormat: Text.PlainText
            text: root.scanning ? "Checking…"
                : root.rows.length === 0 ? "Nothing to update."
                : root.plural(root.rows.length, "update") + " available"
            color: root.subdued
            font.family: root.fontName
            font.pixelSize: Style.font.bodySmall
          }
          Row {
            spacing: Style.space(8)
            Button {
              text: "Refresh"
              bordered: true
              focusable: true
              enabled: !root.scanning && !root.busy
              onClicked: root.scanNow()
            }
            Button {
              text: "Update all"
              tooltipText: "System, AUR and Flatpak, one after another"
              bordered: true
              focusable: true
              enabled: !root.busy && root.rows.length > 0
              onClicked: root.applyUpdate("all", "", "")
            }
          }
          Text {
            visible: root.notice !== "" || !!root.job.phase
            width: parent.width
            wrapMode: Text.WordWrap
            textFormat: Text.PlainText
            text: root.notice || ((root.job.label ? root.job.label + ": " : "") + (root.job.message || ""))
            color: root.job.phase === "failed" || root.job.phase === "interrupted" ? Color.urgent : root.foreground
            font.family: root.fontName
            font.pixelSize: Style.font.bodySmall
          }
          // A failed password job can be retried where every prompt is visible:
          // Omarchy's own launcher, as the stock update icon uses.
          Button {
            visible: !root.updating && root.job.phase === "failed" && !!root.job.terminal
            text: "Open in terminal"
            tooltipText: "Run the same update in Omarchy's update terminal to see and fix the problem"
            bordered: true
            focusable: true
            onClicked: Quickshell.execDetached([root.updateTerminal, String(root.job.terminal)])
          }
          Text {
            visible: !!root.job.reboot
            width: parent.width
            wrapMode: Text.WordWrap
            textFormat: Text.PlainText
            text: root.job.reboot || ""
            color: Color.urgent
            font.family: root.fontName
            font.bold: true
            font.pixelSize: Style.font.bodySmall
          }
          Text {
            visible: (root.job.phase === "running" || root.job.phase === "failed" || root.job.phase === "interrupted") && !!root.job.detail
            width: parent.width
            wrapMode: Text.WrapAnywhere
            textFormat: Text.PlainText
            text: root.job.detail || ""
            color: root.subdued
            font.family: root.fontName
            font.pixelSize: Style.font.bodySmall
          }
          Repeater {
            model: root.errors
            Text {
              required property string modelData
              width: content.width
              wrapMode: Text.WrapAnywhere
              textFormat: Text.PlainText
              text: modelData
              color: Color.urgent
              font.family: root.fontName
              font.pixelSize: Style.font.bodySmall
            }
          }

          // System (official Arch repos): only as a whole; partial upgrades are unsupported.
          Row {
            visible: root.systemRows.length > 0
            width: content.width
            spacing: Style.space(8)
            Text {
              width: parent.width - systemButton.width - parent.spacing
              anchors.verticalCenter: parent.verticalCenter
              textFormat: Text.PlainText
              text: "System · " + root.systemRows.length
              color: root.foreground
              font.family: root.fontName
              font.bold: true
              font.pixelSize: Style.font.body
            }
            Button {
              id: systemButton
              text: "Update system"
              tooltipText: "Omarchy's full update (also covers AUR)"
              bordered: true
              focusable: true
              enabled: !root.busy
              onClicked: root.applyUpdate("system", "", "")
            }
          }
          Text {
            visible: root.systemRows.length > 0
            width: parent.width
            wrapMode: Text.WordWrap
            textFormat: Text.PlainText
            text: "Arch updates system packages together, never one by one: " + root.systemRows.map(function(r) { return r.name }).join(", ")
            color: root.subdued
            font.family: root.fontName
            font.pixelSize: Style.font.bodySmall
          }

          Text {
            visible: root.aurRows.length > 0
            textFormat: Text.PlainText
            text: "AUR · " + root.aurRows.length
            color: root.foreground
            font.family: root.fontName
            font.bold: true
            font.pixelSize: Style.font.body
          }
          Repeater {
            model: root.aurRows
            Row {
              required property var modelData
              width: content.width
              spacing: Style.space(8)
              Column {
                width: parent.width - rowButton.width - parent.spacing
                spacing: Style.space(2)
                anchors.verticalCenter: parent.verticalCenter
                Text {
                  width: parent.width
                  elide: Text.ElideRight
                  textFormat: Text.PlainText
                  text: modelData.name
                  color: root.foreground
                  font.family: root.fontName
                  font.pixelSize: Style.font.body
                }
                Text {
                  width: parent.width
                  elide: Text.ElideRight
                  textFormat: Text.PlainText
                  text: modelData.version
                  color: root.subdued
                  font.family: root.fontName
                  font.pixelSize: Style.font.bodySmall
                }
              }
              Button {
                id: rowButton
                text: "Update"
                tooltipText: "Update only " + modelData.name
                bordered: true
                focusable: true
                enabled: !root.busy
                onClicked: root.applyUpdate("aur", "", modelData.id)
              }
            }
          }

          Text {
            visible: root.flatpakRows.length > 0
            textFormat: Text.PlainText
            text: "Flatpak apps · " + root.flatpakRows.length
            color: root.foreground
            font.family: root.fontName
            font.bold: true
            font.pixelSize: Style.font.body
          }
          Repeater {
            model: root.flatpakRows
            Row {
              required property var modelData
              width: content.width
              spacing: Style.space(8)
              Column {
                width: parent.width - rowButton.width - parent.spacing
                spacing: Style.space(2)
                anchors.verticalCenter: parent.verticalCenter
                Text {
                  width: parent.width
                  elide: Text.ElideRight
                  textFormat: Text.PlainText
                  text: modelData.name
                  color: root.foreground
                  font.family: root.fontName
                  font.pixelSize: Style.font.body
                }
                Text {
                  width: parent.width
                  elide: Text.ElideRight
                  textFormat: Text.PlainText
                  text: modelData.version
                  color: root.subdued
                  font.family: root.fontName
                  font.pixelSize: Style.font.bodySmall
                }
              }
              Button {
                id: rowButton
                text: "Update"
                tooltipText: "Update only " + modelData.name
                bordered: true
                focusable: true
                enabled: !root.busy
                onClicked: root.applyUpdate("flatpak", modelData.source.substring(8), modelData.id)
              }
            }
          }
        }
      }
    }
  }
}

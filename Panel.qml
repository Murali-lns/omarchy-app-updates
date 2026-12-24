import QtQuick
import QtQuick.Controls
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Ui
import "UpdateModel.js" as Model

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
  // Sources the latest check could not reach, and the last check that reached all.
  property var failed: []
  property real checkedAt: 0
  property real now: Date.now()
  property bool systemListOpen: false
  readonly property bool updating: launching || job.phase === "running" || job.phase === "starting"
  readonly property bool busy: updating || startProc.running
  readonly property var view: Model.overview({ count: rows.length, scanning: scanning, updating: updating,
                                                waiting: job.waiting === "password", failed: failed,
                                                checkedAt: checkedAt, now: now })
  readonly property bool jobFailed: !updating && (job.phase === "failed" || job.phase === "interrupted")
  readonly property var systemRows: rows.filter(function(r) { return r.source === "System" })
  readonly property var aurRows: rows.filter(function(r) { return r.source === "AUR" })
  readonly property var flatpakRows: rows.filter(function(r) { return r.source.indexOf("Flatpak ") === 0 })
  readonly property color foreground: bar ? bar.foreground : Color.foreground
  // Faded, not darkened: darkening makes quiet text the loudest on a light theme.
  readonly property color subdued: Qt.rgba(foreground.r, foreground.g, foreground.b, 0.67)
  // Some themes map "urgent" to a cream or grey that reads as normal text on a
  // small mark. Those get a plain red, so a warning still looks like one.
  readonly property color alarm: Color.urgent.hslSaturation > 0.25
                                 && (Color.urgent.hslHue < 0.09 || Color.urgent.hslHue > 0.9)
                                 && Color.urgent.hslLightness < 0.85 ? Color.urgent : "#e5645a"
  readonly property color surface: Qt.rgba(foreground.r, foreground.g, foreground.b, 0.045)
  readonly property color hairline: Qt.rgba(foreground.r, foreground.g, foreground.b, 0.1)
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
  onOpenedChanged: if (opened) { now = Date.now(); systemListOpen = false; refreshStatus(); scanNow() }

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
        root.failed = ["System", "AUR", "Flatpak"]
        root.errors = [value.error || "Could not check for updates (exit " + code + ")"]
        return
      }
      // Build a new array: mutating a var property in place does not notify QML.
      var problems = (value.errors || []).slice()
      if (value.truncated) problems.push("List is truncated; refresh after updating.")
      root.rows = Model.mergeRows(root.rows, value.rows, value.failed)
      root.failed = value.failed || []
      root.errors = problems
      root.now = Date.now()
      if (root.failed.length === 0) root.checkedAt = root.now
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
  Timer {
    interval: 30000
    running: root.opened
    repeat: true
    onTriggered: root.now = Date.now()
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
                              flatpak: root.flatpakRows.length, errors: root.errors, title: root.view.title, meta: root.view.meta, phase: root.job.phase || "", lastScanAt: root.lastScanAt })
    }
  }
  BarIconButton {
    id: icon
    anchors.fill: parent
    bar: root.bar
    text: "\uf021"
    active: root.updating || root.rows.length > 0 || dot.visible
    // The badge is the notice. Do not paint the glyph in the urgent color.
    useActiveColor: false
    tooltipText: Model.tooltip(root.view, root.job.reboot || "", root.failed)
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
    // With nothing to count, a dot still says "look here": a check or update
    // failed (red), or a restart is waiting (accent).
    Rectangle {
      id: dot
      visible: root.rows.length === 0 && !root.updating
               && (root.failed.length > 0 || root.jobFailed || !!root.job.reboot)
      width: Style.space(8)
      height: width
      radius: width / 2
      color: root.failed.length > 0 || root.jobFailed ? root.alarm : Color.accent
      border.width: 1
      border.color: Color.bar.background
      anchors.right: parent.right
      anchors.top: parent.top
      anchors.rightMargin: Style.space(2)
      anchors.topMargin: Style.space(3)
    }
  }

  component Txt: Text {
    textFormat: Text.PlainText
    color: root.foreground
    font.family: root.fontName
    font.pixelSize: Style.font.body
  }
  component Note: Txt {
    color: root.subdued
    font.pixelSize: Style.font.bodySmall
    wrapMode: Text.WordWrap
  }

  // A tinted block holding one subject; children stack inside its padding.
  component Block: Rectangle {
    id: block
    default property alias content: inner.data
    width: parent ? parent.width : 0
    implicitHeight: inner.implicitHeight + Style.space(20)
    radius: Style.cornerRadius
    color: root.surface
    border.width: 1
    border.color: root.hairline
    Column {
      id: inner
      x: Style.space(12)
      y: Style.space(10)
      width: block.width - Style.space(24)
      spacing: Style.space(8)
    }
  }

  // Something to notice: a mark, a headline, and what to do about it below.
  component Notice: Block {
    property string mark: ""
    property color markColor: root.foreground
    property bool spinning: false
    property string headline: ""
    Row {
      width: parent.width
      spacing: Style.space(10)
      Txt {
        id: markText
        text: mark
        color: markColor
        width: Style.space(16)
        horizontalAlignment: Text.AlignHCenter
        RotationAnimation on rotation {
          from: 0
          to: 360
          duration: 1100
          loops: Animation.Infinite
          running: spinning && root.opened
          onRunningChanged: if (!running) markText.rotation = 0
        }
      }
      Txt {
        width: parent.width - markText.width - parent.spacing
        text: headline
        font.bold: true
        wrapMode: Text.WordWrap
      }
    }
  }

  component GroupHead: Item {
    id: head
    property string mark: ""
    property string name: ""
    property int count: 0
    property bool stale: false
    property alias action: slot.data
    width: parent ? parent.width : 0
    implicitHeight: Math.max(nameText.implicitHeight, slot.childrenRect.height)
    Txt {
      id: glyph
      text: head.mark
      color: root.subdued
      width: Style.space(16)
      horizontalAlignment: Text.AlignHCenter
      anchors.verticalCenter: parent.verticalCenter
    }
    Txt {
      id: nameText
      anchors.left: glyph.right
      anchors.leftMargin: Style.space(10)
      anchors.verticalCenter: parent.verticalCenter
      text: head.name
      font.bold: true
    }
    Note {
      anchors.left: nameText.right
      anchors.leftMargin: Style.space(8)
      anchors.baseline: nameText.baseline
      text: head.count + (head.stale ? ", from an earlier check" : "")
    }
    Item {
      id: slot
      anchors.right: parent.right
      anchors.verticalCenter: parent.verticalCenter
      width: childrenRect.width
      height: childrenRect.height
    }
  }

  // One app that can be updated on its own.
  component AppRow: Item {
    id: appRow
    property string name: ""
    property string version: ""
    signal update()
    width: parent ? parent.width : 0
    implicitHeight: Math.max(words.implicitHeight, rowButton.implicitHeight)
    Column {
      id: words
      anchors.left: parent.left
      anchors.right: rowButton.left
      anchors.rightMargin: Style.space(8)
      anchors.verticalCenter: parent.verticalCenter
      spacing: Style.space(2)
      Txt { width: parent.width; elide: Text.ElideRight; text: appRow.name }
      Note { width: parent.width; wrapMode: Text.NoWrap; elide: Text.ElideRight; text: appRow.version }
    }
    Button {
      id: rowButton
      anchors.right: parent.right
      anchors.verticalCenter: parent.verticalCenter
      text: "Update"
      tooltipText: "Update only " + appRow.name
      fontSize: Style.font.bodySmall
      bordered: true
      focusable: true
      enabled: !root.busy
      opacity: enabled ? 1 : 0.4
      onClicked: appRow.update()
    }
  }

  KeyboardPanel {
    id: popup
    anchorItem: icon
    owner: root
    bar: root.bar
    open: root.opened
    focusTarget: keyCatcher
    contentWidth: popup.fittedContentWidth(Style.space(420))
    contentHeight: popup.fittedContentHeight(content.implicitHeight, Style.space(640))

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

          // The answer first: how many, and how fresh that answer is.
          Item {
            width: parent.width
            implicitHeight: Math.max(tile.height, words.implicitHeight)
            Rectangle {
              id: tile
              width: Style.space(40)
              height: width
              radius: Style.cornerRadius
              anchors.verticalCenter: parent.verticalCenter
              color: Qt.rgba(Color.accent.r, Color.accent.g, Color.accent.b, 0.14)
              Txt {
                anchors.centerIn: parent
                text: root.view.state === "failed" ? "\uf071"
                    : root.view.state === "current" ? "\uf00c"
                    : root.view.state === "ready" ? "\uf019" : "\uf021"
                color: root.view.state === "failed" ? root.alarm : root.foreground
                font.pixelSize: Style.font.iconLarge
              }
            }
            Column {
              id: words
              anchors.left: tile.right
              anchors.leftMargin: Style.space(12)
              anchors.right: refreshButton.left
              anchors.rightMargin: Style.space(8)
              anchors.verticalCenter: parent.verticalCenter
              spacing: Style.space(2)
              Txt {
                width: parent.width
                elide: Text.ElideRight
                text: root.view.title
                font.bold: true
                font.pixelSize: Style.font.heading
              }
              Note { width: parent.width; text: root.view.meta }
            }
            Button {
              id: refreshButton
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              iconText: "\uf021"
              iconSpinning: root.scanning && root.opened
              tooltipText: "Check again (R). Never installs anything"
              bordered: true
              focusable: true
              enabled: !root.scanning && !root.busy
              onClicked: root.scanNow()
            }
          }

          Button {
            visible: root.rows.length > 0 && !root.updating
            width: parent.width
            text: "Update all"
            tooltipText: "System, AUR and Flatpak, one after another"
            background: Qt.rgba(Color.accent.r, Color.accent.g, Color.accent.b, 0.16)
            verticalPadding: Style.space(9)
            bordered: true
            focusable: true
            enabled: !root.busy
            opacity: enabled ? 1 : 0.4
            onClicked: root.applyUpdate("all", "", "")
          }

          Notice {
            visible: root.updating
            mark: "\uf021"
            spinning: root.updating
            headline: root.job.label || "Starting update"
            Note {
              width: parent.width
              text: root.job.waiting === "password" ? (root.job.message || "")
                  : root.job.started && root.job.phase === "running"
                    ? "Running in the background, started " + Model.ago(root.job.started * 1000, root.now)
                    : root.notice || "Starting…"
            }
            Note {
              visible: root.job.phase === "running" && !!root.job.detail
              width: parent.width
              wrapMode: Text.WrapAnywhere
              maximumLineCount: 2
              elide: Text.ElideRight
              text: root.job.detail || ""
            }
          }

          Notice {
            visible: !root.updating && (root.jobFailed || root.notice !== "")
            mark: "\uf071"
            markColor: root.alarm
            headline: root.notice || root.job.message || "The last update did not finish"
            Note {
              visible: root.jobFailed && !!root.job.label
              width: parent.width
              text: root.job.label || ""
            }
            Note {
              visible: root.jobFailed && !!root.job.detail
              width: parent.width
              wrapMode: Text.WrapAnywhere
              text: root.job.detail || ""
            }
            // A failed password job can be retried where every prompt is visible:
            // Omarchy's own launcher, as the stock update icon uses.
            Button {
              visible: root.job.phase === "failed" && !!root.job.terminal
              text: "Open in terminal"
              tooltipText: "Run the same update in Omarchy's update terminal to see and fix the problem"
              bordered: true
              focusable: true
              onClicked: Quickshell.execDetached([root.updateTerminal, String(root.job.terminal)])
            }
          }

          Notice {
            visible: !root.updating && !!root.job.reboot
            mark: "\uf01e"
            headline: root.job.reboot || ""
          }

          Notice {
            visible: root.errors.length > 0
            mark: "\uf071"
            markColor: root.alarm
            headline: root.failed.length > 0 ? "Couldn't check " + Model.joinNames(Model.failedGroups(root.failed))
                                             : "Not everything is shown"
            Repeater {
              model: root.errors
              Note {
                required property string modelData
                width: parent ? parent.width : 0
                wrapMode: Text.WrapAnywhere
                text: modelData
              }
            }
          }

          // System (official Arch repos): only as a whole; partial upgrades are unsupported.
          Block {
            visible: root.systemRows.length > 0
            GroupHead {
              mark: "\uf303"
              name: "System"
              count: root.systemRows.length
              stale: root.failed.indexOf("System") >= 0
              action: Button {
                text: "Update system"
                tooltipText: "Omarchy's full update (also covers AUR)"
                fontSize: Style.font.bodySmall
                bordered: true
                focusable: true
                enabled: !root.busy
                opacity: enabled ? 1 : 0.4
                onClicked: root.applyUpdate("system", "", "")
              }
            }
            Note {
              visible: !root.systemListOpen
              width: parent.width
              maximumLineCount: 2
              elide: Text.ElideRight
              text: root.systemRows.map(function(r) { return r.name }).join(", ")
            }
            Column {
              visible: root.systemListOpen
              width: parent.width
              spacing: Style.space(5)
              Repeater {
                model: root.systemListOpen ? root.systemRows : []
                Item {
                  id: systemRow
                  required property var modelData
                  width: parent ? parent.width : 0
                  implicitHeight: Math.max(systemName.implicitHeight, systemVersion.implicitHeight)
                  Note {
                    id: systemName
                    width: Math.min(implicitWidth, parent.width * 0.45)
                    wrapMode: Text.NoWrap
                    elide: Text.ElideRight
                    color: root.foreground
                    text: systemRow.modelData.name
                  }
                  Note {
                    id: systemVersion
                    anchors.right: parent.right
                    width: parent.width - systemName.width - Style.space(10)
                    horizontalAlignment: Text.AlignRight
                    wrapMode: Text.NoWrap
                    elide: Text.ElideMiddle
                    text: systemRow.modelData.version
                  }
                }
              }
              Note { width: parent.width; text: "Arch updates these together, never one by one." }
            }
            Button {
              text: root.systemListOpen ? "Hide versions" : "Show versions"
              iconText: root.systemListOpen ? "\uf077" : "\uf078"
              iconSize: Style.font.caption
              fontSize: Style.font.bodySmall
              horizontalPadding: Style.space(4)
              verticalPadding: Style.space(2)
              focusable: true
              onClicked: root.systemListOpen = !root.systemListOpen
            }
          }

          Block {
            visible: root.aurRows.length > 0
            GroupHead {
              mark: "\uf1b2"
              name: "AUR"
              count: root.aurRows.length
              stale: root.failed.indexOf("AUR") >= 0
            }
            Repeater {
              model: root.aurRows
              AppRow {
                required property var modelData
                name: modelData.name
                version: modelData.version
                onUpdate: root.applyUpdate("aur", "", modelData.id)
              }
            }
          }

          Block {
            visible: root.flatpakRows.length > 0
            GroupHead {
              mark: "\uf1b3"
              name: "Flatpak"
              count: root.flatpakRows.length
              stale: Model.failedGroups(root.failed).indexOf("Flatpak") >= 0
            }
            Repeater {
              model: root.flatpakRows
              AppRow {
                required property var modelData
                name: modelData.name
                version: modelData.version
                onUpdate: root.applyUpdate("flatpak", modelData.source.substring(8), modelData.id)
              }
            }
          }

          Note {
            visible: !root.updating && root.job.phase === "complete" && !!root.job.finished
            width: parent.width
            text: "Last update " + Model.ago((root.job.finished || 0) * 1000, root.now) + ": "
                  + (root.job.label || "") + ". " + (root.job.message || "")
          }
        }
      }
    }
  }
}

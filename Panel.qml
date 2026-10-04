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

  readonly property string helper: Qt.resolvedUrl("updater.py").toString().replace(/^file:\/\//, "")
  property var rows: []
  property var errors: []
  property var job: ({})
  property bool launching: false
  property bool scanning: false
  property string notice: ""
  readonly property bool updating: launching || job.phase === "running" || job.phase === "starting"
  readonly property color foreground: bar ? bar.foreground : Color.foreground
  readonly property color subdued: Qt.darker(foreground, 1.5)
  readonly property string fontName: bar ? bar.fontFamily : Style.font.family

  function decode(raw) {
    try { return JSON.parse(raw || "{}") } catch (e) { return { error: "Invalid updater response" } }
  }
  function scanNow() {
    if (!scanProc.running && !updating) {
      scanning = true
      scanProc.command = ["/usr/bin/python3", helper, "scan"]
      scanProc.running = true
    }
  }
  function refreshStatus() {
    if (!statusProc.running) {
      statusProc.command = ["/usr/bin/python3", helper, "status"]
      statusProc.running = true
    }
  }
  function applyUpdate(kind, installation, appid) {
    if (updating || startProc.running) return
    launching = true
    notice = "Starting background update…"
    startProc.command = ["/usr/bin/python3", helper, "start", kind, installation || "", appid || ""]
    startProc.running = true
  }
  onOpenedChanged: if (opened) { refreshStatus(); scanNow() }

  Process {
    id: scanProc
    running: false
    command: []
    stdout: StdioCollector { id: scanOut; waitForEnd: true }
    onExited: function(code) {
      root.scanning = false
      var value = root.decode(scanOut.text)
      if (code !== 0 || value.error) {
        root.errors = [value.error || "Could not check for updates (exit " + code + ")"]
      } else {
        root.rows = value.rows || []
        root.errors = value.errors || []
        if (value.truncated) root.errors.push("List is truncated; refresh after updating.")
      }
    }
  }
  Process {
    id: statusProc
    running: false
    command: []
    stdout: StdioCollector { id: statusOut; waitForEnd: true }
    onExited: function(code) {
      if (code !== 0) return
      var next = root.decode(statusOut.text)
      if (next.error) { root.notice = next.error; return }
      var previous = root.job.phase
      root.job = next
      if (next.phase === "running" || next.phase === "complete" || next.phase === "failed" || next.phase === "interrupted") {
        root.launching = false
        root.notice = ""
      }
      if (previous === "running" && next.phase === "complete") root.scanNow()
    }
  }
  Process {
    id: startProc
    running: false
    command: []
    stdout: StdioCollector { id: startOut; waitForEnd: true }
    onExited: function(code) {
      var value = root.decode(startOut.text)
      root.launching = !!value.started
      root.notice = value.error || (code ? "Update could not start" : "")
      root.refreshStatus()
    }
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
  IpcHandler {
    target: root.moduleName
    function open(): void { root.open() }
    function close(): void { root.close() }
    function show(): void { root.open() }
    function hide(): void { root.close() }
    function toggle(): void { root.toggle() }
    function refresh(): string { root.scanNow(); return "ok" }
  }
  BarIconButton {
    id: icon
    anchors.fill: parent
    bar: root.bar
    text: "\uf021"
    active: root.updating || root.rows.length > 0 || !!root.job.reboot
    tooltipText: root.updating ? "Updating apps in background"
               : root.job.reboot ? root.job.reboot
               : root.rows.length + " app updates available"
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
            text: "App Updates"
            color: root.foreground
            font.family: root.fontName
            font.bold: true
            font.pixelSize: Style.font.heading
          }
          Text {
            width: parent.width
            wrapMode: Text.WordWrap
            textFormat: Text.PlainText
            text: root.scanning ? "Checking packages and Flatpak…" : root.rows.length + " pending · Refresh to check again"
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
              enabled: !root.scanning && !root.updating
              onClicked: root.scanNow()
            }
            Button {
              text: "Update system + AUR"
              bordered: true
              focusable: true
              enabled: !root.updating && !startProc.running && root.rows.some(function(r) { return r.source === "System" || r.source === "AUR" })
              onClicked: root.applyUpdate("system", "", "")
            }
          }
          Text {
            width: parent.width
            wrapMode: Text.WordWrap
            textFormat: Text.PlainText
            text: "System/AUR buttons run the full Omarchy upgrade, not a partial package upgrade. No terminal opens; enter your password only in the graphical authentication dialog."
            color: root.subdued
            font.family: root.fontName
            font.pixelSize: Style.font.bodySmall
          }
          Text {
            visible: root.notice !== "" || !!root.job.phase
            width: parent.width
            wrapMode: Text.WordWrap
            textFormat: Text.PlainText
            text: root.notice || root.job.message || ""
            color: root.job.phase === "failed" || root.job.phase === "interrupted" ? Color.urgent : root.foreground
            font.family: root.fontName
            font.pixelSize: Style.font.bodySmall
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
          Text {
            visible: !root.scanning && root.rows.length === 0 && root.errors.length === 0
            text: "Everything checked is up to date."
            textFormat: Text.PlainText
            color: root.foreground
            font.family: root.fontName
            font.pixelSize: Style.font.body
          }
          Repeater {
            model: root.rows
            Row {
              required property var modelData
              width: content.width
              spacing: Style.space(8)
              Column {
                width: parent.width - updateButton.width - parent.spacing
                spacing: Style.space(2)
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
                  text: modelData.source + " · " + modelData.version
                  color: root.subdued
                  font.family: root.fontName
                  font.pixelSize: Style.font.bodySmall
                }
              }
              Button {
                id: updateButton
                text: modelData.source.indexOf("Flatpak ") === 0 ? "Update" : "Update all"
                tooltipText: modelData.source.indexOf("Flatpak ") === 0 ? "Update this Flatpak app" : "Full Omarchy upgrade (all system and AUR packages)"
                bordered: true
                focusable: true
                enabled: !root.updating && !startProc.running
                onClicked: {
                  if (modelData.source.indexOf("Flatpak ") === 0)
                    root.applyUpdate("flatpak", modelData.source.substring(8), modelData.id)
                  else root.applyUpdate("system", "", "")
                }
              }
            }
          }
        }
      }
    }
  }
}

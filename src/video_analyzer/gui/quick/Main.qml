import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs

ApplicationWindow {
    id: root
    width: 1400; height: 900; visible: true
    title: "Video Analyzer · Qt Quick 验证版"
    property real zoom: 1.0
    FileDialog { id: fileDialog; title: "打开码流"; onAccepted: analysis.openUrl(selectedFile) }
    header: ToolBar {
        RowLayout {
            anchors.fill: parent
            Button { text: "打开"; onClicked: fileDialog.open() }
            Button { text: "取消"; onClicked: analysis.cancel() }
            Button { text: "上一帧"; onClicked: analysis.seek(analysis.frame - 1) }
            Button { text: "下一帧"; onClicked: analysis.seek(analysis.frame + 1) }
            Button { text: "适应窗口"; onClicked: root.zoom = Math.min(viewport.width / Math.max(1, analysis.videoWidth), viewport.height / Math.max(1, analysis.videoHeight)) }
            Button { text: "−"; onClicked: root.zoom = Math.max(0.05, root.zoom / 1.25) }
            Button { text: "+"; onClicked: root.zoom = Math.min(32, root.zoom * 1.25) }
            Label { text: "帧 " + analysis.frame + " / " + Math.max(0, analysis.frameCount - 1) }
            Item { Layout.fillWidth: true }
        }
    }
    RowLayout {
        anchors.fill: parent; spacing: 8
        Flickable {
            id: viewport
            Layout.fillWidth: true; Layout.fillHeight: true
            clip: true
            contentWidth: Math.max(width, analysis.videoWidth * root.zoom)
            contentHeight: Math.max(height, analysis.videoHeight * root.zoom)
            Item {
                id: canvas
                x: Math.max(0, (viewport.width - width) / 2)
                y: Math.max(0, (viewport.height - height) / 2)
                width: analysis.videoWidth * root.zoom
                height: analysis.videoHeight * root.zoom
                Image { anchors.fill: parent; source: analysis.baseSource; cache: false; smooth: root.zoom < 1.5 }
                Image { anchors.fill: parent; source: analysis.overlaySource; cache: false; smooth: false }
                Rectangle {
                    visible: analysis.selected.length === 4
                    x: visible ? analysis.selected[0] * root.zoom : 0
                    y: visible ? analysis.selected[1] * root.zoom : 0
                    width: visible ? analysis.selected[2] * root.zoom : 0
                    height: visible ? analysis.selected[3] * root.zoom : 0
                    color: "transparent"; border.color: "yellow"; border.width: 2
                }
                MouseArea {
                    anchors.fill: parent
                    onClicked: (mouse) => analysis.selectBlock(Math.floor(mouse.x / root.zoom), Math.floor(mouse.y / root.zoom))
                    onWheel: (wheel) => {
                        if (wheel.modifiers & Qt.ControlModifier) {
                            root.zoom = Math.min(32, Math.max(0.05, root.zoom * (wheel.angleDelta.y > 0 ? 1.15 : 1 / 1.15)))
                            wheel.accepted = true
                        } else wheel.accepted = false
                    }
                }
            }
        }
        ColumnLayout {
            Layout.preferredWidth: 320; Layout.fillHeight: true
            Label { text: "图层（勾选顺序决定组合顺序）" }
            Repeater {
                model: [ { key: "mb_partition", label: "块划分" }, { key: "qp_heatmap", label: "QP" },
                         { key: "motion_vector", label: "运动矢量" }, { key: "mb_type", label: "块类型" },
                         { key: "geo_partition", label: "GPM" }, { key: "affine_control", label: "仿射" } ]
                CheckBox { required property var modelData; text: modelData.label; onToggled: analysis.setLayer(modelData.key, checked) }
            }
            CheckBox { text: "色度树"; onToggled: analysis.setChroma(checked) }
            Label { text: "图层透明度" }
            Slider { from: 0; to: 1; value: 0.6; onMoved: analysis.setOpacity(value) }
            Label { text: "块详情" }
            ScrollView {
                Layout.fillWidth: true; Layout.fillHeight: true
                TextArea { text: analysis.detail; readOnly: true; wrapMode: TextEdit.Wrap }
            }
        }
    }
    footer: ColumnLayout {
        Slider { Layout.fillWidth: true; from: 0; to: Math.max(1, analysis.frameCount - 1); stepSize: 1; value: analysis.frame; onMoved: analysis.seek(Math.round(value)) }
        Label { Layout.fillWidth: true; text: analysis.status; elide: Text.ElideRight }
    }
}

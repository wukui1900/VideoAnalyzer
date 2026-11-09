import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs
import VideoAnalyzer 1.0

ApplicationWindow {
    id: root
    width: 1400; height: 900; visible: true
    title: "Video Analyzer · Qt Quick 验证版"
    property real zoom: 1.0
    function applyQuantizer() {
        analysis.setQuantizerStyle(qpPreset.currentIndex === 0 ? "sequential" : "heat",
                                   qpLock.checked, qpLow.value, qpHigh.value)
    }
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
        Item {
            Layout.fillWidth: true; Layout.fillHeight: true
            Layout.minimumWidth: 240
            Flickable {
                id: viewport
                anchors.fill: parent
                clip: true
                contentWidth: Math.max(width, analysis.videoWidth * root.zoom)
                contentHeight: Math.max(height, analysis.videoHeight * root.zoom)
                Item {
                    id: canvas
                    objectName: "videoCanvas"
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
            BlockAnnotations {
                objectName: "blockAnnotations"
                anchors.fill: parent
                analysisBridge: analysis
                zoom: root.zoom
                offsetX: canvas.x - viewport.contentX
                offsetY: canvas.y - viewport.contentY
            }
        }
        ColumnLayout {
            objectName: "analysisSidebar"
            Layout.minimumWidth: 300; Layout.maximumWidth: 400
            Layout.preferredWidth: 350; Layout.fillHeight: true
            Label { text: "图层（勾选顺序决定组合顺序）" }
            Repeater {
                model: [ { key: "mb_partition", label: "块划分" }, { key: "qp_heatmap", label: "QP" },
                         { key: "motion_vector", label: "运动矢量" }, { key: "mb_type", label: "块类型" },
                         { key: "geo_partition", label: "GPM" }, { key: "affine_control", label: "仿射" } ]
                CheckBox {
                    required property var modelData
                    objectName: "layer_" + modelData.key
                    text: modelData.label
                    onToggled: analysis.setLayer(modelData.key, checked)
                }
            }
            CheckBox { text: "色度树"; onToggled: analysis.setChroma(checked) }
            Label { text: "图层透明度" }
            Slider { from: 0; to: 1; value: 0.6; onMoved: analysis.setOpacity(value) }
            Label { text: analysis.quantizerSummary; wrapMode: Text.Wrap; Layout.fillWidth: true }
            ComboBox {
                id: qpPreset
                model: ["顺序亮度", "蓝→绿→红"]
                onActivated: applyQuantizer()
            }
            CheckBox { id: qpLock; text: "固定 QP / QIndex 范围"; onToggled: applyQuantizer() }
            RowLayout {
                SpinBox { id: qpLow; from: -128; to: 254; value: 0; enabled: qpLock.checked; editable: true; onValueModified: applyQuantizer() }
                Label { text: "至" }
                SpinBox { id: qpHigh; from: -127; to: 255; value: 51; enabled: qpLock.checked; editable: true; onValueModified: applyQuantizer() }
            }
            Label { text: "QP 数字密度（不重新提取数据）" }
            ComboBox {
                model: ["关闭", "稀疏", "标准", "密集"]
                currentIndex: 2
                onActivated: analysis.setLabelBudget([0, 200, 800, 1600][currentIndex])
            }
            Button {
                objectName: "zoomSelectedBlock"
                text: "放大选块"
                enabled: analysis.selected.length === 4
                onClicked: {
                    root.zoom = Math.max(.05, Math.min(32,
                        viewport.width / Math.max(1, analysis.selected[2] * 3),
                        viewport.height / Math.max(1, analysis.selected[3] * 3)))
                    viewport.contentX = Math.max(0, Math.min(viewport.contentWidth-viewport.width,
                        (analysis.selected[0]+analysis.selected[2]/2)*root.zoom-viewport.width/2))
                    viewport.contentY = Math.max(0, Math.min(viewport.contentHeight-viewport.height,
                        (analysis.selected[1]+analysis.selected[3]/2)*root.zoom-viewport.height/2))
                }
            }
            Label { text: "块详情" }
            Image {
                objectName: "blockPreview"
                Layout.fillWidth: true
                Layout.preferredHeight: visible ? 170 : 0
                visible: analysis.detailSource !== ""
                source: analysis.detailSource
                fillMode: Image.PreserveAspectFit
                cache: false; smooth: false
            }
            ScrollView {
                Layout.fillWidth: true; Layout.fillHeight: true
                contentWidth: availableWidth
                TextArea { text: analysis.detail; readOnly: true; wrapMode: TextEdit.Wrap }
            }
        }
    }
    footer: ColumnLayout {
        Slider { Layout.fillWidth: true; from: 0; to: Math.max(1, analysis.frameCount - 1); stepSize: 1; value: analysis.frame; onMoved: analysis.seek(Math.round(value)) }
        Label { Layout.fillWidth: true; text: analysis.status; elide: Text.ElideRight }
    }
}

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
    function applyQuantizer(preset, locked, minimum, maximum) {
        analysis.setQuantizerStyle(preset, locked, minimum, maximum)
    }
    ColorDialog {
        id: qpColorDialog
        objectName: "qpColorDialog"
        property string endpoint: "low"
        title: endpoint === "low" ? "低值颜色" : "高值颜色"
        onAccepted: analysis.setQuantizerColor(endpoint, selectedColor)
    }
    FileDialog { id: fileDialog; title: "打开码流"; onAccepted: analysis.openUrl(selectedFile) }
    FileDialog {
        id: statisticsExport
        title: "导出当前帧块统计"
        fileMode: FileDialog.SaveFile
        nameFilters: ["JSON (*.json)", "统计 CSV (*.csv)"]
        defaultSuffix: selectedNameFilter.index === 1 ? "csv" : "json"
        onAccepted: analysis.exportBlockStatistics(selectedFile)
    }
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
        ScrollView {
            id: sidebarScroll
            objectName: "analysisSidebar"
            Layout.minimumWidth: 300; Layout.maximumWidth: 400
            Layout.preferredWidth: 350; Layout.fillHeight: true
            contentWidth: availableWidth
            ColumnLayout {
            width: sidebarScroll.availableWidth
            spacing: 6
            Label { text: "图层（勾选顺序决定组合顺序）" }
            Repeater {
                model: [ { key: "mb_partition", label: "块划分" }, { key: "qp_heatmap", label: "QP" },
                         { key: "motion_vector", label: "运动矢量" },
                         { key: "simple_motion", label: "简化运动" }, { key: "reference_index", label: "引用索引 L0 / L1" }, { key: "mb_type", label: "块类型" },
                         { key: "geo_partition", label: "GPM" }, { key: "affine_control", label: "仿射" } ]
                CheckBox {
                    required property var modelData
                    objectName: "layer_" + modelData.key
                    text: modelData.label
                    checked: analysis.enabledLayers.indexOf(modelData.key) >= 0
                    onToggled: analysis.setLayer(modelData.key, checked)
                }
            }
            CheckBox { text: "色度树"; onToggled: analysis.setChroma(checked) }
            Label { text: "图层透明度" }
            Slider { from: 0; to: 1; value: 0.6; onMoved: analysis.setOpacity(value) }
            Label { text: analysis.layerLegend; visible: text !== ""; wrapMode: Text.Wrap; Layout.fillWidth: true }
            Label { visible: analysis.enabledLayers.indexOf("qp_heatmap") >= 0; text: analysis.quantizerSummary; wrapMode: Text.Wrap; Layout.fillWidth: true }
            QuantizerScale {
                objectName: "quantizerScale"
                Layout.fillWidth: true
                Layout.preferredHeight: 40
                visible: analysis.quantizerLegendAvailable
                analysisBridge: analysis
                textColor: root.palette.text
            }
            ToolButton {
                objectName: "editQuantizer"
                text: qpSettings.visible ? "收起色标设置 ▴" : "调整色标 ▾"
                onClicked: qpSettings.visible = !qpSettings.visible
            }
            GroupBox {
                id: qpSettings
                objectName: "quantizerSettings"
                visible: false
                Layout.fillWidth: true
                ColumnLayout {
                    anchors.fill: parent
                    ComboBox {
                        objectName: "qpPreset"
                        Layout.fillWidth: true
                        model: ["顺序亮度", "蓝→绿→红", "自定义渐变"]
                        currentIndex: ["sequential", "heat", "custom"].indexOf(analysis.quantizerConfig.preset)
                        onActivated: applyQuantizer(["sequential", "heat", "custom"][currentIndex],
                            analysis.quantizerConfig.locked, analysis.quantizerConfig.minimum, analysis.quantizerConfig.maximum)
                    }
                    RowLayout {
                        Button {
                            objectName: "qpLowColor"
                            text: "低值 " + analysis.quantizerConfig.lowColor
                            onClicked: {
                                qpColorDialog.endpoint = "low"
                                qpColorDialog.selectedColor = analysis.quantizerConfig.lowColor
                                qpColorDialog.open()
                            }
                        }
                        Button {
                            objectName: "qpHighColor"
                            text: "高值 " + analysis.quantizerConfig.highColor
                            onClicked: {
                                qpColorDialog.endpoint = "high"
                                qpColorDialog.selectedColor = analysis.quantizerConfig.highColor
                                qpColorDialog.open()
                            }
                        }
                    }
                    CheckBox {
                        objectName: "qpLock"
                        text: "固定当前 QP / QIndex 范围"
                        checked: analysis.quantizerConfig.locked
                        onToggled: applyQuantizer(analysis.quantizerConfig.preset, checked,
                            analysis.quantizerConfig.minimum, analysis.quantizerConfig.maximum)
                    }
                    RowLayout {
                        SpinBox {
                            objectName: "qpMinimum"
                            Layout.fillWidth: true
                            from: -128; to: Math.min(254, analysis.quantizerConfig.maximum - 1)
                            value: analysis.quantizerConfig.minimum
                            enabled: analysis.quantizerConfig.locked; editable: true
                            onValueModified: applyQuantizer(analysis.quantizerConfig.preset, true, value, analysis.quantizerConfig.maximum)
                        }
                        Label { text: "至" }
                        SpinBox {
                            objectName: "qpMaximum"
                            Layout.fillWidth: true
                            from: Math.max(-127, analysis.quantizerConfig.minimum + 1); to: 255
                            value: analysis.quantizerConfig.maximum
                            enabled: analysis.quantizerConfig.locked; editable: true
                            onValueModified: applyQuantizer(analysis.quantizerConfig.preset, true, analysis.quantizerConfig.minimum, value)
                        }
                    }
                    Label {
                        text: "范围外颜色饱和，数字保留原值；缺失值留空。自动范围按编码和当前帧确定。"
                        Layout.fillWidth: true; wrapMode: Text.Wrap
                    }
                    Button { objectName: "resetQuantizer"; text: "恢复默认色标 / 自动范围"; onClicked: analysis.resetQuantizerStyle() }
                }
            }
            Label { text: "数值标注密度（QP / 引用）" }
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
            Button {
                objectName: "requestBlockStatistics"
                text: "统计当前帧编码块（按需）"
                onClicked: { statisticsGroup.visible = true; analysis.requestBlockStatistics() }
            }
            GroupBox {
                id: statisticsGroup
                objectName: "blockStatisticsGroup"
                visible: false
                Layout.fillWidth: true
                property var bins: analysis.blockStatistics.groups ? analysis.blockStatistics.groups[
                    ["prediction","block_type","size","quantizer","motion"][statisticsCategory.currentIndex]] : []
                ColumnLayout {
                    anchors.fill: parent
                    Label { text: analysis.statisticsSummary; Layout.fillWidth: true; wrapMode: Text.Wrap }
                    Label { text: "次数/面积占比按记录计；MV双向可重复。覆盖率按画面并集；重叠时不提供面积均值。当前帧不代表全流。"; Layout.fillWidth: true; wrapMode: Text.Wrap }
                    RowLayout {
                        Button { text: "导出…"; enabled: analysis.blockStatistics.report_type !== undefined; onClicked: statisticsExport.open() }
                        Button { text: "收起"; onClicked: statisticsGroup.visible = false }
                    }
                    ComboBox { id: statisticsCategory; Layout.fillWidth: true; model: ["预测类型","适配器类型枚举","编码块尺寸","量化值/缺失","MV长度/列表"] }
                    Label { text: "显示前 " + Math.min(100, statisticsGroup.bins.length) + " 组；导出包含完整分布"; wrapMode: Text.Wrap; Layout.fillWidth: true }
                    Repeater {
                        model: statisticsGroup.bins.slice(0,100)
                        Label {
                            required property var modelData
                            Layout.fillWidth: true; wrapMode: Text.Wrap
                            text: modelData.value + ": " + modelData.count + " 次 / " + modelData.area + " 像素 · 次数 " + modelData.count_percent.toFixed(2) + "% / 面积 " + modelData.area_percent.toFixed(2) + "%"
                        }
                    }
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
                Layout.fillWidth: true; Layout.preferredHeight: 180
                contentWidth: availableWidth
                TextArea { text: analysis.detail; readOnly: true; wrapMode: TextEdit.Wrap }
            }
            }
        }
    }
    footer: ColumnLayout {
        Slider { Layout.fillWidth: true; from: 0; to: Math.max(1, analysis.frameCount - 1); stepSize: 1; value: analysis.frame; onMoved: analysis.seek(Math.round(value)) }
        Label { Layout.fillWidth: true; text: analysis.status; elide: Text.ElideRight }
    }
}

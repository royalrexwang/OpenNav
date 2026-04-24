import logging

import qt
import slicer
import vtk

import slicer.modules

from slicer.ScriptedLoadableModule import (
    ScriptedLoadableModule,
    ScriptedLoadableModuleWidget,
    ScriptedLoadableModuleLogic,
)
from slicer.util import VTKObservationMixin

import OpenNavUtils

from LandmarkManager import (
    LandmarkManagerLogic,
    PlanningLandmarkTableManager,
)


class Planning(ScriptedLoadableModule):
    """Uses ScriptedLoadableModule base class, available at:
    https://github.com/Slicer/Slicer/blob/main/Base/Python/slicer/ScriptedLoadableModule.py
    """

    def __init__(self, parent):
        ScriptedLoadableModule.__init__(self, parent)
        self.parent.title = "OpenNav Planning"
        self.parent.categories = ["OpenNav.Workflows"]
        self.parent.dependencies = ["SegmentEditor", "LandmarkManager"]
        self.parent.contributors = ["Samuel Gerber (Kitware Inc.)"]
        self.parent.helpText = """
This is the Home module for the OpenNav application
"""
        self.parent.helpText += self.getDefaultModuleDocumentationLink()
        self.parent.acknowledgementText = """
This file was originally developed by Jean-Christophe Fillion-Robin, Kitware Inc.
and Steve Pieper, Isomics, Inc. and was partially funded by NIH grant 3P41RR013218-12S1.
"""  # replace with organization, grant and thanks.


class PlanningWidget(ScriptedLoadableModuleWidget, VTKObservationMixin):
    """Uses ScriptedLoadableModuleWidget base class, available at:
    https://github.com/Slicer/Slicer/blob/main/Base/Python/slicer/ScriptedLoadableModule.py
    """

    def __init__(self, parent):
        ScriptedLoadableModuleWidget.__init__(self, parent)
        VTKObservationMixin.__init__(self)

        # Load widget from .ui file (created by Qt Designer)
        self.uiWidget = slicer.util.loadUI(self.resourcePath("UI/Planning.ui"))
        self.layout.addWidget(self.uiWidget)
        self.ui = slicer.util.childWidgetVariables(self.uiWidget)

        # Create logic class
        self.logic = PlanningLogic()
        self.undoRedoTag = None
        self.oldSeg = None

        self.workflow = OpenNavUtils.Workflow(
            "planning",
            nested=(
                OpenNavUtils.Workflow("skin", setup=self.planningStep1Skin, teardown=self.teardownPlanningStep1, widget=self.ui.PlanningStep1, validate=self.validate),
                OpenNavUtils.Workflow("target", setup=self.planningStep2Target, teardown=self.logic.resetDefaultNodeAppearance, widget=self.ui.PlanningStep2, validate=self.validateTargetSegmentation),
                OpenNavUtils.Workflow("trajectory", setup=self.planningStep3Trajectory, teardown=self.logic.resetDefaultNodeAppearance, widget=self.ui.PlanningStep3, validate=self.validateTrajectorySegmentation),
                OpenNavUtils.Workflow("landmarks", setup=self.planningStep4Landmarks, teardown=self.logic.resetDefaultNodeAppearance, widget=self.ui.PlanningStep4, validate=self.validateDefineLandmarks),
            ),
            setup=self.enter,
            teardown=self.exit,
            validate=self.validate,
        )

    def setup(self):
        ScriptedLoadableModuleWidget.setup(self)

        # Dark palette does not propogate on its own?
        self.uiWidget.setPalette(slicer.util.mainWindow().style().standardPalette())

        # Planning Tab Bar
        self.planningTabBar = qt.QTabBar()
        self.planningTabBar.setObjectName("PlanningTabBar")
        OpenNavUtils.addCssClass(self.planningTabBar, "secondary-tabbar")
        self.planningTabBar.visible = False
        secondaryTabWidget = slicer.util.findChild(slicer.util.mainWindow(), "SecondaryCenteredWidget")
        secondaryTabWidgetUI = slicer.util.childWidgetVariables(secondaryTabWidget)
        secondaryTabWidgetUI.CenterArea.layout().addWidget(self.planningTabBar)

        def addSecondaryTab(name, text):
            tabIndex = self.planningTabBar.addTab(text)
            self.planningTabBar.setTabData(tabIndex, name)

        addSecondaryTab("skin", "分割轮廓")
        addSecondaryTab("target", "目标分割")
        addSecondaryTab("trajectory", "轨迹规划")
        addSecondaryTab("landmarks", "选取特征点")

        # Bottom toolbar
        (
            self.bottomToolBar,
            self.backButton,
            self.backButtonAction,
            self.advanceButton,
            self.advanceButtonAction,
        ) = OpenNavUtils.setupWorkflowToolBar("Planning")

        self.ui.paintButton.clicked.connect(self.paintSelect)
        self.ui.eraseButton.clicked.connect(self.eraseSkin)
        self.ui.levelTracingButton.clicked.connect(self.levelTracingSelect)
        self.ui.islandButton.clicked.connect(self.keepLargestIslandSkin)
        self.ui.scissorsButton.clicked.connect(self.scissorsSkin)

        self.ui.skinThresholdSlider.setValue(30)
        self.ui.skinThresholdSlider.valueChanged.connect(self.updateSkinSegmentationPreview)
        self.ui.skinSmoothingSlider.setValue(3)
        self.ui.skinApply.clicked.connect(self.createSkinSegmentation)

        self.ui.targetPaintInside.clicked.connect(self.paintInside)
        self.ui.targetPaintOutside.clicked.connect(self.paintOutside)
        self.ui.targetErase.clicked.connect(self.eraseAll)
        self.ui.targetPreview.clicked.connect(self.previewTarget)
        self.ui.targetApply.clicked.connect(self.segmentTarget)
        self.ui.targetReset.clicked.connect(self.resetTargetSegmentation)
        self.ui.targetUndo.clicked.connect(self.undo)
        self.ui.targetRedo.clicked.connect(self.redo)

        self.ui.trajectoryEntry.clicked.connect(self.setTrajectoryEntry)
        self.ui.trajectoryTarget.clicked.connect(self.setTrajectoryTarget)

        header = self.ui.defineLandmarkTableWidget.horizontalHeader()
        header.setSectionResizeMode(header.Stretch)

        self.landmarkLogic = LandmarkManagerLogic()
        self.tableManager = PlanningLandmarkTableManager(
            self.landmarkLogic,
            self.ui.defineLandmarkTableWidget,
            {
                "NotStarted": qt.QIcon(self.landmarkLogic.resourcePath("Icons/NotStarted.svg")),
                "Done": qt.QIcon(self.landmarkLogic.resourcePath("Icons/Done.svg")),
            },
        )

    def exit(self):
        # Hide current
        slicer.util.findChild(slicer.util.mainWindow(), "SecondaryToolBar").visible = False
        self.bottomToolBar.visible = False
        self.planningTabBar.visible = False
        self.logic.endEffect()
        self.logic.setPlanningNodesVisibility(skinModel=False, targetSegmentation=False, seedSegmentation=False, trajectory=False, landmarks=False)

        self.removeObservers()
        self.undoRedoTag = None

    def validateTargetSegmentation(self):
        skin = self.logic.skin_segmentation
        if skin is None:
            return "Please segment skin before proceeding"

        # check for 3d representation
        # poly = vtk.vtkPolyData()
        if not self.logic.skin_model:
            return "Finalize skin segmentation before continuing"

    def validateTrajectorySegmentation(self):
        error = self.validateTargetSegmentation()
        if error:
            return error

        if not self.logic.target_segmentation:
            return "Create target segmentation before continuing"

        # check for 3d representation
        poly = vtk.vtkPolyData()
        if not self.logic.target_segmentation.GetClosedSurfaceRepresentation(self.logic.SEED_INSIDE_SEGMENT, poly):
            return "Finalize target segmentation before continuing"

    def validateDefineLandmarks(self):
        error = self.validateTrajectorySegmentation()
        if error:
            return error

        trajectory = self.logic.trajectory_markup
        if trajectory is None:
            return "Define trajectory before continuing"

    def validate(self):
        volume = self.logic.source_volume
        if volume is None:
            return "No source volume is set and no volume is active. Choose a source volume."

    def enter(self):
        # Show current
        slicer.util.findChild(slicer.util.mainWindow(), "SecondaryToolBar").visible = True
        self.bottomToolBar.visible = True
        self.planningTabBar.visible = True

        # Styling
        modulePanel = slicer.util.findChild(slicer.util.mainWindow(), "ModulePanel")
        sidePanel = slicer.util.findChild(slicer.util.mainWindow(), "SidePanelDockWidget")
        centralPanel = slicer.util.findChild(slicer.util.mainWindow(), "CentralWidget")
        for widget in [modulePanel, sidePanel, centralPanel]:
            OpenNavUtils.setCssClass(widget, "widget--color-light")
            OpenNavUtils.polish(widget)

        # set slice viewer background
        volume = self.logic.source_volume
        if volume is None:
            slicer.util.errorDisplay(
                "No source volume is set and no volume is active. Choose a source volume.",
            )
            return

        slicer.util.setSliceViewerLayers(foreground=volume, background=None, label=None, fit=True)
        OpenNavUtils.setSliceViewBackgroundColor("#000000")
        OpenNavUtils.goToFourUpLayout(volumeNode=volume)

        # Set threshold slider extremes and default
        volumeDisplay = self.logic.source_volume.GetDisplayNode()
        min = volumeDisplay.GetWindowLevelMin()
        max = volumeDisplay.GetWindowLevelMax()
        window = volumeDisplay.GetWindow()
        self.ui.skinThresholdSlider.setMinimum(min - window)
        self.ui.skinThresholdSlider.setMaximum(max + window)
        self.ui.skinThresholdSlider.setValue(min + window / 10)
        if self.landmarkLogic.landmarks:
            self.landmarkLogic.landmarks.SetDisplayVisibility(True)

    def disconnectAll(self, widget):
        try:
            widget.clicked.disconnect()
        except Exception:
            pass

    @OpenNavUtils.backButton(text="返回病例")
    @OpenNavUtils.advanceButton(text="图像分割")
    def planningStep1Skin(self):
        self.tableManager.advanceButton = None

        self.logic.setPlanningNodesVisibility(skinModel=False, seedSegmentation=False, trajectory=False, landmarks=False)
        self.logic.setSkinSegmentForEditing()

        self.advanceButton.enabled = self.logic.source_volume is not None
        self.updateSkinSegmentationPreview()

    def teardownPlanningStep1(self):
        self.logic.endEffect()
        self.logic.resetDefaultNodeAppearance()

    @OpenNavUtils.backButton(text="分割轮廓")
    @OpenNavUtils.advanceButton(text="轨迹规划")
    def planningStep2Target(self):
        self.tableManager.advanceButton = None

        self.logic.setPlanningNodesVisibility(skinModel=True, seedSegmentation=True, trajectory=False, landmarks=False)
        self.logic.skin_model.GetDisplayNode().SetOpacity(0.5)
        self.logic.setSkinSegmentFor3DDisplay()
        if self.logic.target_segmentation:
            self.logic.target_segmentation.GetDisplayNode().SetOpacity3D(1.0)
        self.updateTargetPanelButtons()

    @OpenNavUtils.backButton(text="分割轮廓")
    @OpenNavUtils.advanceButton(text="选取特征点")
    def planningStep3Trajectory(self):
        self.tableManager.advanceButton = None

        self.logic.setPlanningNodesVisibility(skinModel=True, seedSegmentation=False, targetSegmentation=True, trajectory=True, landmarks=False)
        self.logic.skin_model.GetDisplayNode().SetOpacity(0.5)
        self.logic.skin_segmentation.GetDisplayNode().SetVisibility2D(False)
        self.logic.setSkinSegmentFor3DDisplay()
        self.logic.target_segmentation.GetDisplayNode().SetOpacity3D(0.3)

    @OpenNavUtils.backButton(text="返回术前规划")
    @OpenNavUtils.advanceButton(text="")
    def planningStep4Landmarks(self):
        self.landmarkLogic.setupPlanningLandmarksNode()
        self.tableManager.reconnect()
        self.tableManager.updateLandmarksDisplay()
        self.logic.setPlanningNodesVisibility(skinModel=True, seedSegmentation=False, trajectory=False, landmarks=True)
        self.logic.setSkinSegmentFor3DDisplay()

        self.tableManager.advanceButton = self.advanceButton

    def paintSelect(self):
        volume = self.logic.source_volume
        if not volume:
            slicer.util.errorDisplay("There is no volume in the scene.")
            return

        try:
            segmentation, segmentID = self.logic.prepareSkinSegmentForEditing()
            self.setUndoRedoObservers(segmentation)
            self.logic.beginPaintSkin()
        except Exception as exc:
            slicer.util.errorDisplay(str(exc))

    def eraseSkin(self):
        volume = self.logic.source_volume
        if not volume:
            slicer.util.errorDisplay("There is no volume in the scene.")
            return

        try:
            segmentation, segmentID = self.logic.prepareSkinSegmentForEditing()
            self.setUndoRedoObservers(segmentation)
            self.logic.beginEraseSkin()
        except Exception as exc:
            slicer.util.errorDisplay(str(exc))

    def levelTracingSelect(self):
        volume = self.logic.source_volume
        if not volume:
            slicer.util.errorDisplay("There is no volume in the scene.")
            return

        try:
            segmentation, segmentID = self.logic.prepareSkinSegmentForEditing()
            self.setUndoRedoObservers(segmentation)
            self.logic.beginLevelTracingSkin()
        except Exception as exc:
            slicer.util.errorDisplay(str(exc))

    def keepLargestIslandSkin(self):
        volume = self.logic.source_volume
        if not volume:
            slicer.util.errorDisplay("There is no volume in the scene.")
            return

        try:
            segmentation, segmentID = self.logic.prepareSkinSegmentForEditing()
            self.setUndoRedoObservers(segmentation)
            self.logic.keepLargestIslandSkin()
        except Exception as exc:
            slicer.util.errorDisplay(str(exc))

    def scissorsSkin(self):
        volume = self.logic.source_volume
        if not volume:
            slicer.util.errorDisplay("There is no volume in the scene.")
            return

        try:
            segmentation, segmentID = self.logic.prepareSkinSegmentForEditing()
            self.setUndoRedoObservers(segmentation)
            self.logic.beginScissorsSkin()
        except Exception as exc:
            slicer.util.errorDisplay(str(exc))


    def updateSkinSegmentationPreview(self):
        volume = self.logic.source_volume
        if not volume:
            slicer.util.errorDisplay("There is no volume in the scene.")
            return

        self.logic.setupSkinSegmentationNode()

        segmentation = self.logic.skin_segmentation
        segment = self.logic.SKIN_SEGMENT

        self.logic.setEditorTargets(volume, segmentation, segment)
        self.setUndoRedoObservers(segmentation)
        # Only use a lower threshold and use the max value of volume as upper bound:
        self.logic.updateSkinSegmentationPreview(
            thresholdMin=self.ui.skinThresholdSlider.value,
            thresholdMax=self.logic.source_volume.GetImageData().GetScalarRange()[1],
        )

    # def createSkinSegmentation(self):
    #     volume = self.logic.source_volume
    #     if not volume:
    #         slicer.util.errorDisplay("There is no volume in the scene.")
    #         return

    #     self.logic.setupSkinSegmentationNode()
    #     self.logic.setupSkinModelNode()

    #     segmentation = self.logic.skin_segmentation
    #     segment = self.logic.SKIN_SEGMENT

    #     messageBox = qt.QMessageBox(qt.QMessageBox.Information, "Computing", "Computing segmentation", qt.QMessageBox.NoButton)
    #     messageBox.setStandardButtons(0)
    #     messageBox.show()
    #     slicer.app.processEvents()
    #     messageBox.deleteLater()

    #     self.logic.setEditorTargets(volume, segmentation, segment)
    #     self.setUndoRedoObservers(segmentation)
        # Only use a lower threshold and use the max value of volume as upper bound:
        # self.logic.applySkinSegmentation(
        #     thresholdMin=self.ui.skinThresholdSlider.value,
        #     thresholdMax=self.logic.source_volume.GetImageData().GetScalarRange()[1],
        #     smoothingSize=self.ui.skinSmoothingSlider.value,
        # )
        # self.logic.finalizeCurrentSkinSegmentation(
        # smoothingSize=self.ui.skinSmoothingSlider.value,)
        # self.logic.endEffect()

        # skinSegment = segmentation.GetSegmentation().GetSegment(segment)
        # slicer.modules.segmentations.logic().ExportSegmentToRepresentationNode(skinSegment, self.logic.skin_model)
        # self.logic.skin_model.GetDisplayNode().SetVisibility(True)
        # self.logic.skin_model.GetDisplayNode().SetColor(177.0 / 255.0, 122.0 / 255.0, 101.0 / 255.0)

        # skinSegment.RemoveRepresentation("Closed surface")

        # OpenNavUtils.centerCam()

        # messageBox.hide()

    def createSkinSegmentation(self):
        """Finalize the current skin segment and create/update the 3D skin model.

        Important: this method does not blindly recompute the skin segment from threshold.
        It preserves edits made by Paint / Erase / Scissors / Islands. If the skin segment
        is empty, it falls back to initial threshold segmentation so the Apply button still
        produces a model in the original workflow.
        """
        volume = self.logic.source_volume
        if not volume:
            slicer.util.errorDisplay("There is no volume in the scene.")
            return

        messageBox = qt.QMessageBox(
            qt.QMessageBox.Information,
            "Computing",
            "Computing segmentation",
            qt.QMessageBox.NoButton,
        )
        messageBox.setStandardButtons(0)
        messageBox.show()
        slicer.app.processEvents()

        try:
            segmentation = self.logic.createOrUpdateSkinModelFromCurrentSegment(
                thresholdMin=self.ui.skinThresholdSlider.value,
                thresholdMax=self.logic.source_volume.GetImageData().GetScalarRange()[1],
                smoothingSize=self.ui.skinSmoothingSlider.value,
                fallbackToThresholdIfEmpty=True,
            )
            self.setUndoRedoObservers(segmentation)
            OpenNavUtils.centerCam()

        except Exception as exc:
            slicer.util.errorDisplay(str(exc))

        finally:
            messageBox.hide()
            messageBox.deleteLater()

    def eraseAll(self):
        volume = self.logic.source_volume
        if not volume:
            slicer.util.errorDisplay("There is no volume in the scene.")
            return

        self.logic.setupSeedSegmentationNode()
        self.logic.setPlanningNodesVisibility(skinModel=True, seedSegmentation=True, trajectory=False, landmarks=False)

        segmentation = self.logic.seed_segmentation
        segment = self.logic.SEED_INSIDE_SEGMENT

        self.logic.setEditorTargets(volume, segmentation, segment)
        self.setUndoRedoObservers(segmentation)
        self.logic.beginErase()

    def paintInside(self):
        volume = self.logic.source_volume
        if not volume:
            slicer.util.errorDisplay("There is no volume in the scene.")
            return

        self.logic.setupSeedSegmentationNode()
        self.logic.setPlanningNodesVisibility(skinModel=True, seedSegmentation=True, trajectory=False, landmarks=False)

        segmentation = self.logic.seed_segmentation
        segment = self.logic.SEED_INSIDE_SEGMENT

        self.logic.setEditorTargets(volume, segmentation, segment)
        self.setUndoRedoObservers(segmentation)
        self.logic.beginPaint()

    def paintOutside(self):
        volume = self.logic.source_volume
        if not volume:
            slicer.util.errorDisplay("There is no volume in the scene.")
            return

        self.logic.setupSeedSegmentationNode()
        self.logic.setPlanningNodesVisibility(skinModel=True, seedSegmentation=True, trajectory=False, landmarks=False)

        segmentation = self.logic.seed_segmentation
        segment = self.logic.SEED_OUTSIDE_SEGMENT

        self.logic.setEditorTargets(volume, segmentation, segment)
        self.setUndoRedoObservers(segmentation)
        self.logic.beginPaint()

    def resetTargetSegmentation(self):
        self.logic.endEffect()
        self.logic.resetGrowFromSeeds()
        slicer.mrmlScene.RemoveNode(self.logic.seed_segmentation)
        slicer.mrmlScene.RemoveNode(self.logic.target_segmentation)
        if self.logic.seed_segmentation:
            self.logic.seed_segmentation = None
        if self.logic.target_segmentation:
            self.logic.target_segmentation = None
        self.updateTargetPanelButtons()

    def previewTarget(self):
        self.logic.endEffect()
        self.logic.setupTargetSegmentationNode()
        volume = self.logic.source_volume
        if not volume:
            slicer.util.errorDisplay("There is no volume in the scene.")
            return
        segmentation = self.logic.target_segmentation
        self.logic.copySeedSegmentsToTargetSegmentationNode()
        self.logic.setPlanningNodesVisibility(skinModel=True, targetSegmentation=True, trajectory=False, landmarks=False)

        self.logic.setEditorTargets(volume, segmentation)
        self.setUndoRedoObservers(segmentation)
        self.logic.previewTargetSegmentation()

    def segmentTarget(self):
        self.logic.applyTargetSegmentation()
        self.logic.endEffect()

        self.logic.setPlanningNodesVisibility(skinModel=True, targetSegmentation=True, trajectory=False, landmarks=False)
        segmentation = self.logic.target_segmentation
        segmentation.CreateClosedSurfaceRepresentation()

    def setTrajectoryEntry(self):
        self.logic.placeTrajectoryEntry()

    def setTrajectoryTarget(self):
        self.logic.placeTrajectoryTarget()

    def updateTargetPanelButtons(self, caller=None, event=None):
        self.ui.targetUndo.enabled = self.logic.undoAvailable()
        self.ui.targetRedo.enabled = self.logic.redoAvailable()

        self.ui.targetPreview.enabled = bool(self.logic.seed_segmentation)
        self.ui.targetApply.enabled = bool(self.logic.target_segmentation)

    def setUndoRedoObservers(self, segmentationNode):
        seg = segmentationNode.GetSegmentation()
        if self.undoRedoTag:
            self.oldSeg.RemoveObserver(self.undoRedoTag)

        # self.undoRedoTag = self.addObserver(seg, seg.SourceRepresentationModified, self.updateTargetPanelButtons)
        self.undoRedoTag = seg.AddObserver(seg.SourceRepresentationModified, self.updateTargetPanelButtons)
        self.oldSeg = seg
        self.updateTargetPanelButtons()

    def undo(self):
        self.logic.undo()
        self.updateTargetPanelButtons()

    def redo(self):
        self.logic.redo()
        self.updateTargetPanelButtons()


def default_source_volume():
    logging.warning("No source volume is set.")

    node_id = OpenNavUtils.getActiveVolume()
    if not node_id:
        logging.warning("There is no active volume.")
        return None

    node = slicer.mrmlScene.GetNodeByID(node_id)
    logging.warning("Using active volume %r", node)
    return node


class PlanningLogic(ScriptedLoadableModuleLogic, VTKObservationMixin):
    """This class should implement all the actual
    computation done by your module.  The interface
    should be such that other python code can import
    this class and make use of the functionality without
    requiring an instance of the Widget.
    Uses ScriptedLoadableModuleLogic base class, available at:
    https://github.com/Slicer/Slicer/blob/main/Base/Python/slicer/ScriptedLoadableModule.py
    """

    source_volume = OpenNavUtils.nodeReferenceProperty("SOURCE_VOLUME", factory=default_source_volume)
    skin_segmentation = OpenNavUtils.nodeReferenceProperty("SKIN_SEGMENTATION", default=None)
    seed_segmentation = OpenNavUtils.nodeReferenceProperty("SEED_SEGMENTATION", default=None)
    target_segmentation = OpenNavUtils.nodeReferenceProperty("TARGET_SEGMENTATION", default=None)
    trajectory_markup = OpenNavUtils.nodeReferenceProperty("TRAJECTORY_MARKUP", default=None)
    trajectory_target_markup = OpenNavUtils.nodeReferenceProperty("TRAJECTORY_TARGET", default=None)
    trajectory_entry_markup = OpenNavUtils.nodeReferenceProperty("TRAJECTORY_ENTRY", default=None)
    skin_model = OpenNavUtils.nodeReferenceProperty("SKIN_MODEL", default=None)

    current_step = OpenNavUtils.parameterProperty("CURRENT_TAB")
    case_name = OpenNavUtils.parameterProperty("CASE_NAME", default=None)

    def __init__(self):
        ScriptedLoadableModuleLogic.__init__(self)
        VTKObservationMixin.__init__(self)

        self.SKIN_SEGMENT = "OpenNav_SKIN"

        self.SEED_INSIDE_SEGMENT = "OpenNav_INSIDE"
        self.SEED_OUTSIDE_SEGMENT = "OpenNav_OUTSIDE"

        self.SMOOTHING_LEVEL_TARGET_SEGMENTATION = 5

        self.editor_widget = slicer.qMRMLSegmentEditorWidget()
        self.editor_widget.setMRMLScene(slicer.mrmlScene)
        # self.editor_widget.visible = True

        self.editor_node = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLSegmentEditorNode")
        self.editor_widget.setMRMLSegmentEditorNode(self.editor_node)

        self.landmarkLogic = LandmarkManagerLogic()

    def removePatientImageData(self):
        shNode = slicer.vtkMRMLSubjectHierarchyNode.GetSubjectHierarchyNode(slicer.mrmlScene)
        nodeItem = shNode.GetItemByDataNode(self.source_volume)
        studyItem = shNode.GetItemAncestorAtLevel(nodeItem, "Study")
        patientItem = shNode.GetItemAncestorAtLevel(nodeItem, "Patient")

        slicer.mrmlScene.RemoveNode(self.source_volume)
        if studyItem != 0:
            shNode.RemoveItem(studyItem)
        if patientItem != 0:
            shNode.RemoveItem(patientItem)

    def clearPlanningData(self):
        self.removePatientImageData()
        self.endEffect()
        slicer.mrmlScene.RemoveNode(self.skin_segmentation)
        slicer.mrmlScene.RemoveNode(self.seed_segmentation)
        slicer.mrmlScene.RemoveNode(self.target_segmentation)
        slicer.mrmlScene.RemoveNode(self.trajectory_markup)
        slicer.mrmlScene.RemoveNode(self.trajectory_entry_markup)
        slicer.mrmlScene.RemoveNode(self.trajectory_target_markup)
        slicer.mrmlScene.RemoveNode(self.skin_model)
        self.case_name = None

    def setPlanningNodesVisibility(self, skinModel=False, seedSegmentation=False, targetSegmentation=False, trajectory=False, landmarks=False):
        if self.skin_segmentation:
            # Display 3D model instead of segmentation node:
            if self.skin_model:
                self.skin_model.GetDisplayNode().SetVisibility(skinModel)
                self.setSkinSegmentFor3DDisplay()

        if self.seed_segmentation:
            self.seed_segmentation.SetDisplayVisibility(seedSegmentation)
        if self.target_segmentation:
            self.target_segmentation.SetDisplayVisibility(targetSegmentation)
        if self.trajectory_markup:
            self.trajectory_markup.SetDisplayVisibility(trajectory)
        if self.trajectory_target_markup:
            self.trajectory_target_markup.SetDisplayVisibility(trajectory)
        if self.trajectory_entry_markup:
            self.trajectory_entry_markup.SetDisplayVisibility(trajectory)
        if self.landmarkLogic.landmarks:
            self.landmarkLogic.landmarks.SetDisplayVisibility(landmarks)

    def resetDefaultNodeAppearance(self):
        if self.skin_model:
            self.skin_model.GetDisplayNode().SetOpacity(1.0)
        if self.target_segmentation:
            self.target_segmentation.GetDisplayNode().SetOpacity3D(1.0)
            self.target_segmentation.GetDisplayNode().SetVisibility(False)

    def setupSkinModelNode(self):
        if not self.skin_model:
            node = slicer.mrmlScene.AddNewNodeByClass(
                "vtkMRMLModelNode",
                "OpenNav_SKIN_MODEL",
            )
            node.CreateDefaultDisplayNodes()
            node.GetDisplayNode().SetVisibility(False)
            self.skin_model = node

    def setupSkinSegmentationNode(self):
        if not self.skin_segmentation:
            node = slicer.mrmlScene.AddNewNodeByClass(
                "vtkMRMLSegmentationNode",
                "OpenNav_SKIN_SEGMENTATION",
            )
            node.CreateDefaultDisplayNodes()
            segmentation = node.GetSegmentation()
            skin_segment = segmentation.GetSegment(
                segmentation.AddEmptySegment(
                    "OpenNav_SKIN",
                    "OpenNav_SKIN",
                    [0.40, 0.35, 0.35],
                )
            )
            node.GetDisplayNode().SetSegmentOpacity3D(skin_segment.GetName(), 1.0)
            self.skin_segmentation = node

    def setSkinSegmentForEditing(self):
        self.setupSkinSegmentationNode()
        segment = self.skin_segmentation.GetSegmentation().GetSegment(self.SKIN_SEGMENT)
        segment.SetColor(0, 1, 0)
        self.skin_segmentation.SetDisplayVisibility(True)
        self.skin_segmentation.GetDisplayNode().SetVisibility2D(True)
        self.skin_segmentation.GetDisplayNode().SetVisibility3D(False)

    def setSkinSegmentFor3DDisplay(self):
        if not self.skin_segmentation:
            return
        self.skin_segmentation.SetDisplayVisibility(False)
        self.skin_segmentation.GetDisplayNode().SetVisibility2D(False)
        self.skin_segmentation.GetDisplayNode().SetVisibility3D(False)

    def setupSeedSegmentationNode(self):
        if not self.seed_segmentation:
            node = slicer.mrmlScene.AddNewNodeByClass(
                "vtkMRMLSegmentationNode",
                "OpenNav_SEED_SEGMENTATION",
            )
            node.CreateDefaultDisplayNodes()
            segmentation = node.GetSegmentation()
            inside_segment = segmentation.GetSegment(
                segmentation.AddEmptySegment(  # noqa: F841
                    "OpenNav_INSIDE",
                    "OpenNav_INSIDE",
                    [0.10, 0.90, 0.10],
                )
            )
            outside_segment = segmentation.GetSegment(
                segmentation.AddEmptySegment(  # noqa: F841
                    "OpenNav_OUTSIDE",
                    "OpenNav_OUTSIDE",
                    [0.90, 0.10, 0.10],
                )
            )

            node.GetDisplayNode().SetOpacity2DFill(0.2)
            node.GetDisplayNode().SetOpacity2DOutline(0.5)
            node.GetDisplayNode().SetSliceIntersectionThickness(1)
            self.seed_segmentation = node

    def setupTargetSegmentationNode(self):
        if self.target_segmentation:
            print("removing old target")
            slicer.mrmlScene.RemoveNode(self.target_segmentation)
        node = slicer.mrmlScene.AddNewNodeByClass(
            "vtkMRMLSegmentationNode",
            "OpenNav_TARGET_SEGMENTATION",
        )
        node.CreateDefaultDisplayNodes()
        self.target_segmentation = node
        node.GetDisplayNode().SetVisibility2DFill(False)
        node.GetDisplayNode().SetSliceIntersectionThickness(1)

    def copySeedSegmentsToTargetSegmentationNode(self):
        targetSegmentation = self.target_segmentation.GetSegmentation()
        seedSegmentation = self.seed_segmentation.GetSegmentation()
        targetSegmentation.RemoveAllSegments()
        targetSegmentation.CopySegmentFromSegmentation(seedSegmentation, self.SEED_INSIDE_SEGMENT)
        targetSegmentation.CopySegmentFromSegmentation(seedSegmentation, self.SEED_OUTSIDE_SEGMENT)
        self.target_segmentation.GetDisplayNode().SetSegmentVisibility(self.SEED_OUTSIDE_SEGMENT, False)

    def setupTrajectoryMarkupNodes(self):
        if not self.trajectory_markup:
            node = slicer.mrmlScene.AddNewNodeByClass(
                "vtkMRMLMarkupsLineNode",
                "OpenNav_TRAJECTORY",
            )
            node.CreateDefaultDisplayNodes()
            display = node.GetDisplayNode()
            display.SetPropertiesLabelVisibility(False)
            display.SetLineDiameter(3)  # mm
            display.SetUseGlyphScale(False)
            display.SetGlyphSize(4)  # 4mm
            display.SetCurveLineSizeMode(display.UseLineDiameter)
            node.AddControlPointWorld(vtk.vtkVector3d())
            node.AddControlPointWorld(vtk.vtkVector3d())
            node.SetLocked(True)
            display.SetVisibility(False)
            self.trajectory_markup = node

        if not self.trajectory_target_markup:
            node = slicer.mrmlScene.AddNewNodeByClass(
                "vtkMRMLMarkupsFiducialNode",
                "OpenNav_TRAJECTORY_TARGET",
            )
            display = node.GetDisplayNode()
            display.SetPointLabelsVisibility(False)
            display.SetUseGlyphScale(False)
            display.SetGlyphSize(4)  # 4mm
            display.SetSelectedColor(0.0, 0.9, 0.0)  # green
            display.SetActiveColor(0.4, 1.0, 0.4)  # hover: pale green
            self.trajectory_target_markup = node

        if not self.trajectory_entry_markup:
            node = slicer.mrmlScene.AddNewNodeByClass(
                "vtkMRMLMarkupsFiducialNode",
                "OpenNav_TRAJECTORY_ENTRY",
            )
            display = node.GetDisplayNode()
            display.SetPointLabelsVisibility(False)
            display.SetUseGlyphScale(False)
            display.SetGlyphSize(4)  # 4mm
            display.SetSelectedColor(0.8, 0.4, 0.4)  # skin color; brighter, saturated
            display.SetActiveColor(1.0, 0.7, 0.7)  # hover: paler selected color
            self.trajectory_entry_markup = node

        self.reconnect()

    def reconnect(self):
        self.endEffect()
        self.removeObservers()

        for event in [
            slicer.vtkMRMLMarkupsNode.PointAddedEvent,
            slicer.vtkMRMLMarkupsNode.PointModifiedEvent,
            slicer.vtkMRMLMarkupsNode.PointRemovedEvent,
        ]:
            if self.trajectory_target_markup:
                self.addObserver(self.trajectory_target_markup, event, self.updateTrajectory)
            if self.trajectory_entry_markup:
                self.addObserver(self.trajectory_entry_markup, event, self.updateTrajectory)

    def setEditorTargets(self, volume, segmentation, segmentID=""):
        """Set the persistent segment editor to edit the given volume and segmentation.
        If segmentID is provided, also select that segment in the editor.
        """
        # make sure the active segmentation uses the active volume
        segmentation.SetReferenceImageGeometryParameterFromVolumeNode(volume)

        self.editor_node.SetAndObserveSourceVolumeNode(volume)
        self.editor_node.SetAndObserveSegmentationNode(segmentation)

        if segmentID:
            self.editor_widget.setCurrentSegmentID(segmentID)

    def isEffectActive(self):
        effect = self.editor_widget.activeEffect()
        if effect is None:
            return False
        else:
            return True

    def isUndoableEffectActive(self):
        effect = self.editor_widget.activeEffect()
        if effect is None:
            return False
        if effect.name == "Paint" or effect.name == "Erase":
            return True
        else:
            return False

    def activateEffect(self, effectName):
        """Activate a Segment Editor effect and return it."""

        availableEffects = list(self.editor_widget.availableEffectNames())
        if effectName not in availableEffects:
            raise RuntimeError(
                f'Segment Editor effect "{effectName}" is not available. '
                f"Available effects: {availableEffects}"
            )

        self.editor_widget.setActiveEffectByName(effectName)
        effect = self.editor_widget.activeEffect()
        if effect is None:
            raise RuntimeError(f'Failed to activate Segment Editor effect "{effectName}".')
        return effect

    def prepareSkinSegmentForEditing(self):
        """Prepare skin segmentation and skin segment for Segment Editor effects."""

        if not self.source_volume:
            raise ValueError("Source volume does not exist.")

        self.setupSkinSegmentationNode()

        segmentationNode = self.skin_segmentation
        segmentID = self.SKIN_SEGMENT

        segmentationNode.SetReferenceImageGeometryParameterFromVolumeNode(self.source_volume)

        displayNode = segmentationNode.GetDisplayNode()
        if displayNode is None:
            segmentationNode.CreateDefaultDisplayNodes()
            displayNode = segmentationNode.GetDisplayNode()

        segmentationNode.SetDisplayVisibility(True)
        displayNode.SetVisibility2D(True)
        displayNode.SetVisibility3D(False)
        displayNode.SetSegmentVisibility(segmentID, True)

        self.editor_node.SetAndObserveSourceVolumeNode(self.source_volume)
        self.editor_node.SetAndObserveSegmentationNode(segmentationNode)
        self.editor_widget.setCurrentSegmentID(segmentID)

        return segmentationNode, segmentID

    def skinSegmentHasContent(self):
        """Return True if the skin segment contains any voxels."""

        if not self.skin_segmentation:
            return False

        try:
            import numpy as np
            array = slicer.util.arrayFromSegmentBinaryLabelmap(
                self.skin_segmentation,
                self.SKIN_SEGMENT,
                self.source_volume,
            )
            return array is not None and array.size > 0 and np.max(array) > 0
        except Exception:
            # Fallback: try to generate a closed surface and inspect the resulting polydata.
            try:
                self.skin_segmentation.CreateClosedSurfaceRepresentation()
                polyData = vtk.vtkPolyData()
                success = self.skin_segmentation.GetClosedSurfaceRepresentation(self.SKIN_SEGMENT, polyData)
                return bool(success and polyData.GetNumberOfPoints() > 0)
            except Exception:
                return False

    def updateSkinSegmentationPreview(self, thresholdMin=30, thresholdMax=1000):
        """Recompute the initial skin segment from threshold.

        This is intended for the threshold slider preview. It overwrites the current
        skin segment, so do not call it from final Apply if you want to keep manual edits.
        """

        self.prepareSkinSegmentForEditing()

        effect = self.activateEffect("Threshold")
        effect.setParameter("MinimumThreshold", str(thresholdMin))
        effect.setParameter("MaximumThreshold", str(thresholdMax))
        effect.self().onApply()

    def beginPaintSkin(self, brushRelativeDiameter=1.5):
        """Begin Paint effect for skin segmentation."""

        self.prepareSkinSegmentForEditing()
        effect = self.activateEffect("Paint")
        effect.setCommonParameter("BrushRelativeDiameter", str(brushRelativeDiameter))
        return effect

    def beginEraseSkin(self, brushRelativeDiameter=1.5):
        """Begin Erase effect for skin segmentation."""

        self.prepareSkinSegmentForEditing()
        effect = self.activateEffect("Erase")
        effect.setCommonParameter("BrushRelativeDiameter", str(brushRelativeDiameter))
        effect.setParameter("EraseAllSegments", "0")
        return effect

    def keepLargestIslandSkin(self):
        """Keep only the largest connected island in the skin segment."""

        self.prepareSkinSegmentForEditing()
        effect = self.activateEffect("Islands")
        effect.setParameter("Operation", "KEEP_LARGEST_ISLAND")
        effect.self().onApply()
        self.endEffect()

    def beginScissorsSkin(
        self,
        operation="EraseInside",
        shape="FreeForm",
        sliceCutMode="Symmetric",
        sliceCutDepthMm=0.0,
    ):
        """Begin Scissors effect for skin segmentation."""

        self.prepareSkinSegmentForEditing()
        effect = self.activateEffect("Scissors")
        effect.setParameter("ApplyToAllVisibleSegments", "0")
        effect.setParameter("Operation", operation)
        effect.setParameter("Shape", shape)
        effect.setParameter("SliceCutMode", sliceCutMode)
        effect.setParameter("SliceCutDepthMm", str(float(sliceCutDepthMm)))
        return effect

    def beginLevelTracingSkin(self):
        """Begin Level tracing effect for skin segmentation, if available."""

        self.prepareSkinSegmentForEditing()
        availableEffects = list(self.editor_widget.availableEffectNames())
        for effectName in ["Level tracing", "LevelTracing"]:
            if effectName in availableEffects:
                return self.activateEffect(effectName)

        raise RuntimeError(
            "Level tracing effect is not available. "
            f"Available effects: {availableEffects}"
        )

    def applyInitialSkinThresholdSegmentation(
        self,
        thresholdMin=30,
        thresholdMax=1000,
        smoothingSize=3,
    ):
        """Create the initial skin segmentation from threshold.

        This function intentionally recomputes the segment. It is useful as a fallback
        when the segment is empty, but should not be used to finalize manual edits.
        """

        self.prepareSkinSegmentForEditing()

        effect = self.activateEffect("Threshold")
        effect.setParameter("MinimumThreshold", str(thresholdMin))
        effect.setParameter("MaximumThreshold", str(thresholdMax))
        effect.self().onApply()

        self.finalizeCurrentSkinSegmentation(smoothingSize=smoothingSize)

    def finalizeCurrentSkinSegmentation(self, smoothingSize=3, keepLargestIsland=True, closingSizeMm=0):
        """Finalize current skin segment without recomputing threshold.

        This keeps manual edits from Paint / Erase / Scissors / Islands.
        """

        self.prepareSkinSegmentForEditing()

        if keepLargestIsland:
            effect = self.activateEffect("Islands")
            effect.setParameter("Operation", "KEEP_LARGEST_ISLAND")
            effect.self().onApply()

        if closingSizeMm and closingSizeMm > 0:
            effect = self.activateEffect("Smoothing")
            effect.setParameter("SmoothingMethod", "CLOSING")
            effect.setParameter("KernelSizeMm", str(closingSizeMm))
            effect.self().onApply()

        if smoothingSize and smoothingSize > 0:
            effect = self.activateEffect("Smoothing")
            effect.setParameter("SmoothingMethod", "MEDIAN")
            effect.setParameter("KernelSizeMm", str(smoothingSize))
            effect.self().onApply()

        self.endEffect()

    def exportSkinSegmentToModel(self):
        """Create or update the skin model from the current skin segment."""

        if not self.skin_segmentation:
            raise ValueError("Skin segmentation node does not exist.")

        self.setupSkinModelNode()

        segmentationNode = self.skin_segmentation
        segmentID = self.SKIN_SEGMENT

        if not self.skinSegmentHasContent():
            raise RuntimeError(
                "Skin segment is empty. Adjust the threshold or paint the skin segment before applying."
            )

        # Force closed surface creation/update from the current binary labelmap.
        segmentationNode.CreateClosedSurfaceRepresentation()
        polyData = vtk.vtkPolyData()
        success = segmentationNode.GetClosedSurfaceRepresentation(segmentID, polyData)
        if not success or polyData.GetNumberOfPoints() == 0:
            raise RuntimeError(
                "Failed to create a closed surface from the skin segment. "
                "The segment may be empty or too small."
            )

        modelPolyData = vtk.vtkPolyData()
        modelPolyData.DeepCopy(polyData)

        self.skin_model.SetAndObservePolyData(modelPolyData)
        self.skin_model.CreateDefaultDisplayNodes()
        displayNode = self.skin_model.GetDisplayNode()
        displayNode.SetVisibility(True)
        displayNode.SetColor(177.0 / 255.0, 122.0 / 255.0, 101.0 / 255.0)
        displayNode.SetOpacity(1.0)

        return self.skin_model

    def createOrUpdateSkinModelFromCurrentSegment(
        self,
        thresholdMin=30,
        thresholdMax=1000,
        smoothingSize=3,
        fallbackToThresholdIfEmpty=True,
    ):
        """Finalize current skin segment and create/update the 3D model.

        If the current skin segment already has content, this preserves manual edits.
        If it is empty and fallbackToThresholdIfEmpty is True, it first creates an
        initial segmentation from the threshold values.
        """

        segmentationNode, segmentID = self.prepareSkinSegmentForEditing()

        if not self.skinSegmentHasContent():
            if not fallbackToThresholdIfEmpty:
                raise RuntimeError("Skin segment is empty.")
            self.applyInitialSkinThresholdSegmentation(
                thresholdMin=thresholdMin,
                thresholdMax=thresholdMax,
                smoothingSize=smoothingSize,
            )
        else:
            self.finalizeCurrentSkinSegmentation(smoothingSize=smoothingSize)

        self.exportSkinSegmentToModel()
        self.setSkinSegmentFor3DDisplay()

        return segmentationNode

    def previewTargetSegmentation(self):
        """Preview target segmentation effects. Be sure to use setEditorTargets
         beforehand, so the effect is applied correctly.

        Effects: Grow from seeds
        """
        messageBox = qt.QMessageBox(qt.QMessageBox.Information, "Computing", "Computing segmentation", qt.QMessageBox.NoButton)
        messageBox.setStandardButtons(0)
        messageBox.show()
        slicer.app.processEvents()
        messageBox.deleteLater()

        self.editor_widget.setActiveEffectByName("Grow from seeds")
        effect = self.editor_widget.activeEffect()
        # Make sure both segments are visible
        self.target_segmentation.GetDisplayNode().SetSegmentVisibility(self.SEED_INSIDE_SEGMENT, True)
        self.target_segmentation.GetDisplayNode().SetSegmentVisibility(self.SEED_OUTSIDE_SEGMENT, True)
        self.target_segmentation.GetDisplayNode().SetSegmentVisibility3D(self.SEED_OUTSIDE_SEGMENT, False)

        effect.setParameter("AutoUpdate", 0)
        effect.self().onPreview()

        # Rehide target segments:
        self.target_segmentation.GetDisplayNode().SetSegmentVisibility(self.SEED_INSIDE_SEGMENT, False)
        self.target_segmentation.GetDisplayNode().SetSegmentVisibility(self.SEED_OUTSIDE_SEGMENT, False)

        # Set preview style:
        previewDisplayNode = slicer.util.getNode(self.target_segmentation.GetName() + " preview").GetDisplayNode()
        previewDisplayNode.SetVisibility2DOutline(True)
        previewDisplayNode.SetVisibility2DFill(False)
        previewDisplayNode.SetOpacity2DOutline(1.0)
        previewDisplayNode.SetSliceIntersectionThickness(1)
        previewDisplayNode.SetSegmentVisibility(self.SEED_INSIDE_SEGMENT, True)
        previewDisplayNode.SetSegmentVisibility(self.SEED_OUTSIDE_SEGMENT, False)

        messageBox.hide()

    def applyTargetSegmentation(self):
        """Preview target segmentation effects. Be sure to use setEditorTargets
         beforehand, so the effect is applied correctly.

        Effects: Grow from seeds, Smoothing
        """
        messageBox = qt.QMessageBox(qt.QMessageBox.Information, "Finalizing", "Finalizing segmentation", qt.QMessageBox.NoButton)
        messageBox.setStandardButtons(0)
        messageBox.show()
        slicer.app.processEvents()
        messageBox.deleteLater()

        self.editor_widget.setActiveEffectByName("Grow from seeds")
        effect = self.editor_widget.activeEffect()
        if effect.self().getPreviewNode() is None:
            return
        effect.self().onApply()

        # Make sure both segments are visible
        self.target_segmentation.GetDisplayNode().SetSegmentVisibility(self.SEED_INSIDE_SEGMENT, True)
        self.target_segmentation.GetDisplayNode().SetSegmentVisibility(self.SEED_OUTSIDE_SEGMENT, True)
        self.target_segmentation.GetDisplayNode().SetSegmentVisibility3D(self.SEED_OUTSIDE_SEGMENT, False)

        self.editor_widget.setActiveEffectByName("Smoothing")
        effect = self.editor_widget.activeEffect()
        effect.setParameter("SmoothingMethod", "MEDIAN")
        effect.setParameter("KernelSizeMm", self.SMOOTHING_LEVEL_TARGET_SEGMENTATION)
        effect.self().onApply()

        # Rehide outside segment
        self.target_segmentation.GetDisplayNode().SetSegmentVisibility(self.SEED_OUTSIDE_SEGMENT, False)

        messageBox.hide()

    def beginPaint(self):
        """Begin a paint effect. Be sure to use setEditorTargets beforehand, so
        the effect is applied correctly.
        """

        # Make both segments visible when painting
        self.seed_segmentation.GetDisplayNode().SetSegmentVisibility(self.SEED_INSIDE_SEGMENT, True)
        self.seed_segmentation.GetDisplayNode().SetSegmentVisibility(self.SEED_OUTSIDE_SEGMENT, True)
        self.seed_segmentation.GetDisplayNode().SetSegmentVisibility3D(self.SEED_OUTSIDE_SEGMENT, False)

        self.editor_widget.setActiveEffectByName("Paint")
        paint = self.editor_widget.effectByName("Paint")
        paint.setCommonParameter("BrushRelativeDiameter", 1.5)
        # paint effect does not need onApply().

    def beginErase(self):
        self.seed_segmentation.GetDisplayNode().SetSegmentVisibility(self.SEED_INSIDE_SEGMENT, True)
        self.seed_segmentation.GetDisplayNode().SetSegmentVisibility(self.SEED_OUTSIDE_SEGMENT, True)
        self.seed_segmentation.GetDisplayNode().SetSegmentVisibility3D(self.SEED_OUTSIDE_SEGMENT, False)
        self.editor_widget.setActiveEffectByName("Erase")
        erase = self.editor_widget.effectByName("Erase")
        erase.setCommonParameter("BrushRelativeDiameter", 1.5)
        erase.setParameter("EraseAllSegments", 1)

    def undo(self):
        self.editor_widget.undo()

    def redo(self):
        self.editor_widget.redo()

    def undoAvailable(self):
        self.editor_widget.updateWidgetFromMRML()
        undoButton = slicer.util.findChild(self.editor_widget, "UndoButton")
        return undoButton.enabled and self.isUndoableEffectActive()

    def redoAvailable(self):
        self.editor_widget.updateWidgetFromMRML()
        redoButton = slicer.util.findChild(self.editor_widget, "RedoButton")
        return redoButton.enabled and self.isUndoableEffectActive()

    def endEffect(self):
        """End the active effect, returning mouse control to normal."""
        self.editor_widget.setActiveEffectByName("None")

    def resetGrowFromSeeds(self):
        gfs = self.editor_widget.effectByName("Grow from seeds")
        gfs.self().reset()

    def placeTrajectoryEntry(self):
        self.setupTrajectoryMarkupNodes()

        markup = self.trajectory_entry_markup
        markup.RemoveAllControlPoints()

        selection_node = slicer.mrmlScene.GetNodeByID("vtkMRMLSelectionNodeSingleton")
        interaction_node = slicer.mrmlScene.GetNodeByID("vtkMRMLInteractionNodeSingleton")

        selection_node.SetActivePlaceNodeID(markup.GetID())
        selection_node.SetActivePlaceNodeClassName(markup.GetClassName())
        interaction_node.SetCurrentInteractionMode(interaction_node.Place)

    def placeTrajectoryTarget(self):
        self.setupTrajectoryMarkupNodes()

        markup = self.trajectory_target_markup
        markup.RemoveAllControlPoints()

        selection_node = slicer.mrmlScene.GetNodeByID("vtkMRMLSelectionNodeSingleton")
        interaction_node = slicer.mrmlScene.GetNodeByID("vtkMRMLInteractionNodeSingleton")

        selection_node.SetActivePlaceNodeID(markup.GetID())
        selection_node.SetActivePlaceNodeClassName(markup.GetClassName())
        interaction_node.SetCurrentInteractionMode(interaction_node.Place)

    def updateTrajectory(self, o, e):
        line = self.trajectory_markup

        entry = self.trajectory_entry_markup
        target = self.trajectory_target_markup

        entry_exists = entry.GetNumberOfControlPoints() > 0
        target_exists = target.GetNumberOfControlPoints() > 0
        enabled = entry_exists and target_exists

        line.GetDisplayNode().SetVisibility(enabled)
        if enabled:
            line.SetNthControlPointPosition(
                0,
                entry.GetNthControlPointPositionVector(0)[0],
                entry.GetNthControlPointPositionVector(0)[1],
                entry.GetNthControlPointPositionVector(0)[2],
            )
            line.SetNthControlPointPosition(
                1,
                target.GetNthControlPointPositionVector(0)[0],
                target.GetNthControlPointPositionVector(0)[1],
                target.GetNthControlPointPositionVector(0)[2],
            )

# UXO_DP.py
# -*- coding: utf-8 -*-

import os
from qgis.PyQt.QtWidgets import QAction
from qgis.PyQt.QtGui import QIcon
from .UXO_DP_dialog import UXO_DPDialog


class UXOAutomationPlugin:

    def __init__(self, iface):
        self.iface = iface
        self.action = None
        self.dlg = None

    def initGui(self):
        icon_path = os.path.join(os.path.dirname(__file__), "icon.png")

        self.action = QAction(
            QIcon(icon_path),
            "UXO Automation PRO",
            self.iface.mainWindow()
        )

        self.action.triggered.connect(self.run)

        self.iface.addToolBarIcon(self.action)
        self.iface.addPluginToMenu("UXO Automation", self.action)

    def unload(self):
        if self.dlg is not None:
            self.dlg.cleanup()
            self.dlg.close()
            self.dlg.deleteLater()
            self.dlg = None
        if self.action:
            self.iface.removeToolBarIcon(self.action)
            self.iface.removePluginMenu("UXO Automation", self.action)

    def run(self):
        if self.dlg is None:
            self.dlg = UXO_DPDialog(self.iface)

        self.dlg.show()
        self.dlg.raise_()
        self.dlg.activateWindow()

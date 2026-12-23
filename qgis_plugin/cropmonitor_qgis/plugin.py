import os

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QIcon
try:
    from qgis.PyQt.QtGui import QAction          # Qt6 (QGIS 4)
except ImportError:
    from qgis.PyQt.QtWidgets import QAction      # Qt5 (QGIS 3)

from .i18n import t


class CropMonitorPlugin:
    def __init__(self, iface):
        self.iface = iface
        self.action = None
        self.panel = None

    def initGui(self):
        icon = QIcon(os.path.join(os.path.dirname(__file__), "icon.svg"))
        self.action = QAction(icon, "CropMonitor", self.iface.mainWindow())
        self.action.triggered.connect(self.show_panel)
        self.iface.addToolBarIcon(self.action)
        self.iface.addPluginToMenu("CropMonitor", self.action)

    def show_panel(self):
        if self.panel is None:
            from .panel import Panel
            self.panel = Panel(self.iface)
            self.iface.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.panel)
        self.panel.show(); self.panel.raise_()

    def unload(self):
        if self.panel is not None:
            self.panel.dashboard.stop()
        if self.action:
            self.iface.removeToolBarIcon(self.action)
            self.iface.removePluginMenu("CropMonitor", self.action)
        if self.panel:
            self.iface.removeDockWidget(self.panel); self.panel.deleteLater(); self.panel = None

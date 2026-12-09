def classFactory(iface):
    from .plugin import CropMonitorPlugin
    return CropMonitorPlugin(iface)

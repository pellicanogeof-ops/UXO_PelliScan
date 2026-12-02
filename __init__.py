# -*- coding: utf-8 -*-

def classFactory(iface):
    from .UXO_DP import UXOAutomationPlugin
    return UXOAutomationPlugin(iface)  

# -*- coding: utf-8 -*-
"""
UmeMap QGIS Plugin - Main plugin class.

UmeMap layer management is a plugin which helps with styles for vector layers
that come from a UmeMap server and form management.
"""

import os.path

from qgis.PyQt.QtCore import QSettings, QTranslator, QCoreApplication, Qt, QTimer
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction, QMenu, QToolBar, QToolButton
from qgis.core import QgsApplication, QgsProject
from qgis.gui import QgsDockWidget, QgsGui

# Initialize Qt resources from file resources.py
from .resources import *  # noqa: F401,F403 - registers the Qt resources

# Import modules
from .core.translations import create_translator
from .features.style_manager import StyleService, StyleActions
from .features.layer_browser import BrowserDock
from .features.codelist_widget import UmeMapCodeListWidgetFactory, FieldLinkerRegistry
from .features.edit_refresh import CommitRefresher
from .features.overlap_viewer import OverlapWatcher
from .features.overlap_viewer.icons import material_icon
from .features.overlap_viewer.overlap_layer import StaleLayerCleaner
from .features.value_map_display import StoredValueDisplay, StoredValueMapWidgetFactory, WIDGET_TYPE
from .ui import UmeMapDialog


class UmeMap:
    """QGIS Plugin Implementation."""

    def __init__(self, iface):
        """
        Constructor.

        :param iface: An interface instance that will be passed to this class
            which provides the hook by which you can manipulate the QGIS
            application at run time.
        :type iface: QgsInterface
        """
        # Save reference to the QGIS interface
        self.iface = iface

        # Initialize plugin directory
        self.plugin_dir = os.path.dirname(__file__)

        # Initialize locale
        locale = (QSettings().value('locale/userLocale') or QgsApplication.locale() or '')[0:2]
        locale_path = os.path.join(
            self.plugin_dir,
            'i18n',
            'UmeMap_{}.qm'.format(locale))

        self.translator = None
        if os.path.exists(locale_path):
            self.translator = QTranslator()
            self.translator.load(locale_path)
        else:
            self.translator = create_translator(locale)

        if self.translator:
            QCoreApplication.installTranslator(self.translator)

        # Declare instance attributes
        self.actions = []
        self.menu = self.tr(u'&UmeMap layer managment')

        # Check if plugin was started the first time in current QGIS session
        self.first_start = None

        # Register field linker for attribute table CodeList linking
        self._field_linker_registry = FieldLinkerRegistry()

        # Show the stored value of marked value maps, such as roles, outside the editor
        self._stored_value_display = StoredValueDisplay()

        # Initialize services
        self.style_service = StyleService(self.tr)
        self.style_actions = StyleActions(
            iface, self.style_service, self.tr,
            on_style_updated=self._on_style_updated,
        )

        # Reload layers after saving so values set by the database are shown
        self._commit_refresher = CommitRefresher(self.style_service.is_umemap_layer)

        # Show where a refused save overlaps objects in related layers
        self._overlap_watcher = OverlapWatcher(iface, self.style_service.is_umemap_layer, self.tr)
        self._stale_overlap_layers = StaleLayerCleaner()

        # Layer browser dock and UmeMap toolbar (created in initGui)
        self.browser_dock = None
        self.toolbar = None

        # Register custom editor widget for CodeList search
        self._codelist_widget_factory = UmeMapCodeListWidgetFactory()
        QgsGui.editorWidgetRegistry().registerWidget(
            "UmeMapCodeListSearch", self._codelist_widget_factory
        )
        self._stored_value_widget_factory = StoredValueMapWidgetFactory()
        QgsGui.editorWidgetRegistry().registerWidget(WIDGET_TYPE, self._stored_value_widget_factory)

        # Connect signals
        QgsProject.instance().layerWasAdded.connect(self.style_service.on_layer_added)
        QgsProject.instance().layerWasAdded.connect(self._field_linker_registry.register_layer)
        QgsProject.instance().layerWasAdded.connect(self._commit_refresher.register_layer)
        QgsProject.instance().layerWasAdded.connect(self._overlap_watcher.register_layer)
        QgsProject.instance().layerWasAdded.connect(self._stored_value_display.apply)
        QgsProject.instance().writeMapLayer.connect(self._stored_value_display.on_write_map_layer)
        self._commit_refresher.register_existing_layers()
        self._overlap_watcher.register_existing_layers()
        self._stale_overlap_layers.start()
        self._stored_value_display.register_existing_layers()

    def _on_style_updated(self, layer):
        """Re-read the widget configs of a layer whose style or attribute settings were replaced."""
        self._field_linker_registry.refresh_layer(layer)
        self._stored_value_display.apply(layer)

    def tr(self, message):
        """
        Get the translation for a string using Qt translation API.

        :param message: String for translation.
        :type message: str, QString
        :returns: Translated version of message.
        :rtype: QString
        """
        return QCoreApplication.translate('UmeMap', message)

    def add_action(
        self,
        icon_path,
        text,
        callback,
        enabled_flag=True,
        add_to_menu=True,
        add_to_toolbar=True,
        status_tip=None,
        whats_this=None,
        parent=None,
    ):
        """
        Add a toolbar icon to the toolbar.

        :param icon_path: Path to the icon for this action, or a QIcon.
        :param text: Text that should be shown in menu items for this action.
        :param callback: Function to be called when the action is triggered.
        :param enabled_flag: A flag indicating if the action should be enabled.
        :param add_to_menu: Flag indicating whether to add to menu.
        :param add_to_toolbar: Flag indicating whether to add to toolbar.
        :param status_tip: Optional text to show in popup on hover.
        :param whats_this: Optional text for status bar on hover.
        :param parent: Parent widget for the new action.
        :returns: The action that was created.
        :rtype: QAction
        """
        icon = icon_path if isinstance(icon_path, QIcon) else QIcon(icon_path)
        action = QAction(icon, text, parent)
        action.triggered.connect(callback)
        action.setEnabled(enabled_flag)

        if status_tip is not None:
            action.setStatusTip(status_tip)

        if whats_this is not None:
            action.setWhatsThis(whats_this)

        if add_to_toolbar:
            self.toolbar.addAction(action)

        if add_to_menu:
            self.iface.addPluginToWebMenu(self.menu, action)

        self.actions.append(action)
        return action

    def _cleanup_stale_artifacts(self):
        """Remove any leftover UI artifacts from a previous plugin installation.

        When a plugin is reinstalled without restarting QGIS, the old unload()
        may not have run completely, leaving orphaned actions and dock widgets.
        """
        main_window = self.iface.mainWindow()

        # Remove stale toolbar from a previous instance
        for toolbar in main_window.findChildren(QToolBar, 'UmeMapToolbar'):
            main_window.removeToolBar(toolbar)
            toolbar.deleteLater()

        # Remove stale dock widgets from a previous instance
        for dock in main_window.findChildren(QgsDockWidget, 'UmeMapLayerBrowserDock'):
            self.iface.removeDockWidget(dock)
            dock.deleteLater()

        # Remove stale toolbar icons and menu entries
        # Find actions by their text to catch orphans from previous instances
        web_menu = self.iface.webMenu()
        if web_menu:
            plugin_menu = None
            for action in web_menu.actions():
                menu = action.menu()
                if menu and self.menu in action.text():
                    plugin_menu = menu
                    break
            if plugin_menu:
                for action in plugin_menu.actions():
                    self.iface.removePluginWebMenu(self.menu, action)
                    self.iface.removeToolBarIcon(action)

    def _toggle_browser_dock(self, checked):
        """Toggle the layer browser dock visibility."""
        if self.browser_dock:
            self.browser_dock.setVisible(checked)

    def _create_update_button(self):
        """
        Create the toolbar button that updates styles on a click and offers attribute settings in its menu.

        :returns: The button, parented to the toolbar.
        :rtype: QToolButton
        """
        update_styles = self.style_actions.update_all_action
        button = QToolButton(self.toolbar)
        button.setIcon(update_styles.icon())
        button.setText(self.tr('Update'))
        button.setToolTip(update_styles.text())
        button.setAutoRaise(True)
        button.setIconSize(self.toolbar.iconSize())
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self.toolbar.iconSizeChanged.connect(button.setIconSize)

        menu = QMenu(button)
        menu.addAction(update_styles)
        menu.addAction(self.style_actions.update_all_attributes_action)
        button.setMenu(menu)
        button.clicked.connect(update_styles.trigger)
        return button

    def initGui(self):
        """Create the menu entries and toolbar icons inside the QGIS GUI."""
        # Clean up any stale artifacts from a previous plugin installation
        self._cleanup_stale_artifacts()

        # Register style management context menu
        self.style_actions.register()

        # UmeMap toolbar
        self.toolbar = self.iface.addToolBar(self.tr('UmeMap'))
        self.toolbar.setObjectName('UmeMapToolbar')

        # Setup layer browser dock widget
        self.browser_dock = BrowserDock(self.iface)
        self.iface.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.browser_dock)
        self.browser_dock.hide()

        # Add toggle action for layer browser
        icon_path = os.path.join(self.plugin_dir, 'icon.png')
        self.add_action(
            icon_path,
            text=self.tr('UmeMap Layer Browser'),
            callback=self._toggle_browser_dock,
            parent=self.iface.mainWindow(),
            add_to_toolbar=True,
            add_to_menu=True,
        )

        # Sync action checked state with dock visibility
        if self.actions:
            browser_action = self.actions[-1]
            browser_action.setCheckable(True)
            self.browser_dock.visibilityChanged.connect(browser_action.setChecked)

        # Opens the overlap dialog again; enabled while there are overlaps
        overlap_action = self.add_action(
            material_icon('join_inner'),
            text=self.tr('Overlaps'),
            callback=self._overlap_watcher.open_dialog,
            enabled_flag=False,
            parent=self.iface.mainWindow(),
            status_tip=self.tr('Show the overlap dialog'),
        )
        self._overlap_watcher.set_availability_callback(overlap_action.setEnabled)
        overlap_button = self.toolbar.widgetForAction(overlap_action)
        if overlap_button:
            overlap_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)

        # Update styles / attribute settings on all UmeMap layers
        self.toolbar.addSeparator()
        self.toolbar.addWidget(self._create_update_button())
        for update_all_action in (self.style_actions.update_all_action,
                                  self.style_actions.update_all_attributes_action):
            self.iface.addPluginToWebMenu(self.menu, update_all_action)

        # Deferred loading of saved sources (after event loop starts)
        QTimer.singleShot(0, self.browser_dock.load_sources)

        # Will be set False in run()
        self.first_start = True

    def unload(self):
        """Removes the plugin menu item and icon from QGIS GUI."""
        # Unregister style actions
        for update_all_action in (self.style_actions.update_all_action,
                                  self.style_actions.update_all_attributes_action):
            if update_all_action:
                self.iface.removePluginWebMenu(self.menu, update_all_action)
        self.style_actions.unregister()

        # Remove layer browser dock
        if self.browser_dock:
            self.iface.removeDockWidget(self.browser_dock)
            self.browser_dock.deleteLater()
            self.browser_dock = None

        # Remove toolbar actions and menu entries
        for action in self.actions:
            self.iface.removePluginWebMenu(self.menu, action)
            action.deleteLater()
        self.actions.clear()

        # Remove UmeMap toolbar
        if self.toolbar:
            self.iface.mainWindow().removeToolBar(self.toolbar)
            self.toolbar.deleteLater()
            self.toolbar = None

        # Remove translator
        if self.translator:
            QCoreApplication.removeTranslator(self.translator)
            self.translator = None

        # Clean up field linkers
        self._field_linker_registry.unregister_all()
        self._commit_refresher.unregister_all()
        self._overlap_watcher.unregister_all()
        self._stale_overlap_layers.stop()
        self._stored_value_display.restore_all()

        # Disconnect signals
        try:
            QgsProject.instance().layerWasAdded.disconnect(self.style_service.on_layer_added)
        except Exception:  # nosec B110
            pass
        try:
            QgsProject.instance().layerWasAdded.disconnect(self._field_linker_registry.register_layer)
        except Exception:  # nosec B110
            pass
        try:
            QgsProject.instance().layerWasAdded.disconnect(self._commit_refresher.register_layer)
        except Exception:  # nosec B110
            pass
        try:
            QgsProject.instance().layerWasAdded.disconnect(self._overlap_watcher.register_layer)
        except Exception:  # nosec B110
            pass
        try:
            QgsProject.instance().layerWasAdded.disconnect(self._stored_value_display.apply)
        except Exception:  # nosec B110
            pass
        try:
            QgsProject.instance().writeMapLayer.disconnect(self._stored_value_display.on_write_map_layer)
        except Exception:  # nosec B110
            pass

    def run(self):
        """Run method that performs all the real work."""
        # Create the dialog with elements (after translation) and keep reference
        # Only create GUI ONCE in callback, so that it will only load when the plugin is started
        if self.first_start:
            self.first_start = False
            self.dlg = UmeMapDialog()

        # Show the dialog
        self.dlg.show()

        # Run the dialog event loop
        result = self.dlg.exec()

        # See if OK was pressed
        if result:
            # Do something useful here
            pass

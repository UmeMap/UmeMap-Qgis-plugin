# -*- coding: utf-8 -*-
"""
Translations - Dictionary based translator for the plugin's UI strings.

Source strings are written in English and translated with tr()/QCoreApplication.translate
using the 'UmeMap' context. Translations are kept here as plain Python so no Qt
build step (lrelease) is needed to produce .qm files.
"""

from typing import Dict, Optional

from qgis.PyQt.QtCore import QTranslator


TRANSLATION_CONTEXT = "UmeMap"

TRANSLATIONS: Dict[str, Dict[str, str]] = {
    "sv": {
        "&UmeMap layer managment": "&UmeMap lagerhantering",
        "UmeMap": "UmeMap",
        "UmeMap Layer Browser": "UmeMap Layer Browser",

        # Save style
        "Save Style To UmeMap": "Spara stil till UmeMap",
        "Save styles - Error": "Spara stil - Fel",
        "No active layer selected.": "Inget aktivt lager är valt.",
        "Save": "Spara",
        "Saved styles": "Stilen har sparats",
        "Authentication error": "Autentiseringsfel",
        "The API key is invalid or missing. Please check your authentication configuration.":
            "API-nyckeln är ogiltig eller saknas. Kontrollera autentiseringskonfigurationen.",
        "Could not parse WFS data source": "Kunde inte tolka WFS-datakällan",
        "Server is not a UmeMap server": "Servern är inte en UmeMap-server",

        # Update style
        "Update Style From UmeMap": "Uppdatera stil från UmeMap",
        "Update": "Uppdatera",
        "Update Styles On All UmeMap Layers": "Uppdatera stil på alla UmeMap-lager",
        "Update style": "Uppdatera stil",
        "Update style - Error": "Uppdatera stil - Fel",
        "The layer is not a UmeMap layer.": "Lagret är inte ett UmeMap-lager.",
        "Style updated on '{0}'.": "Stilen har uppdaterats på '{0}'.",
        "Could not update style on '{0}'. See the UmeMap log for details.":
            "Kunde inte uppdatera stilen på '{0}'. Se UmeMap-loggen för detaljer.",
        "No UmeMap layers in the project.": "Det finns inga UmeMap-lager i projektet.",
        "Update the style on {0} UmeMap layers from the server?\n\n"
        "Symbology and other settings made in QGIS will be replaced.":
            "Vill du uppdatera stilen på {0} UmeMap-lager från servern?\n\n"
            "Symbologi och andra inställningar som gjorts i QGIS ersätts.",
        "Style updated on {0} of {1} UmeMap layers.": "Stilen har uppdaterats på {0} av {1} UmeMap-lager.",

        # Update attribute settings
        "Update Attribute Settings From UmeMap": "Uppdatera attributinställningar från UmeMap",
        "Update Attribute Settings On All UmeMap Layers": "Uppdatera attributinställningar på alla UmeMap-lager",
        "Update attribute settings": "Uppdatera attributinställningar",
        "Update attribute settings - Error": "Uppdatera attributinställningar - Fel",
        "Attribute settings updated on '{0}'.": "Attributinställningarna har uppdaterats på '{0}'.",
        "Could not update attribute settings on '{0}'. "
        "The layer keeps its current settings, see the UmeMap log for details.":
            "Kunde inte uppdatera attributinställningarna på '{0}'. "
            "Lagret behåller sina nuvarande inställningar, se UmeMap-loggen för detaljer.",
        "Attribute settings updated on {0} of {1} UmeMap layers.":
            "Attributinställningarna har uppdaterats på {0} av {1} UmeMap-lager.",
        "Attribute settings updated on {0} of {1} UmeMap layers. See the UmeMap log for details.":
            "Attributinställningarna har uppdaterats på {0} av {1} UmeMap-lager. Se UmeMap-loggen för detaljer.",

        # Overlaps
        "Overlaps": "Överlapp",
        "Overlapping layers": "Lager med överlapp",
        "The area overlaps objects in these layers and can't be saved until the overlap is removed.":
            "Ytan överlappar objekt i dessa lager och går inte att spara förrän överlappet är borttaget.",
        "The overlap is being updated. Try again in a moment.":
            "Överlappet uppdateras. Försök igen om en stund.",
        "Show the overlap dialog": "Visa överlappsdialogen",
        "The server did not accept your login, so overlaps can't be checked.":
            "Servern godtog inte din inloggning, så överlapp kan inte kontrolleras.",
        "You do not have permission to check overlaps, so they can't be shown.":
            "Du har inte behörighet att kontrollera överlapp, så de kan inte visas.",

        # Overlap dialog
        "Back": "Tillbaka",
        "Next": "Nästa",
        "Perform": "Utför",
        "Affected layers": "Berörda lager",
        "Solution": "Lösning",
        "Summary": "Sammanfattning",
        "What should be done about the overlap with each layer?":
            "Vad ska göras åt överlappet med varje lager?",
        "Clip my area": "Klipp min yta",
        "Clip the areas in {0}": "Klipp ytorna i {0}",
        "Do nothing": "Gör ingenting",
        "Your area is clipped where it overlaps.": "Din yta klipps där den överlappar.",
        "The areas in the layer are clipped where they overlap your area.":
            "Ytorna i lagret klipps där de överlappar din yta.",
        "The layer is added to the map.": "Lagret läggs till i kartan.",
        "Nothing is done.": "Inget görs.",
        "Your layer": "Ditt lager",
        "Other layers": "Andra lager",
        "Add": "Lägg till",
        "Add all layers to map": "Lägg till alla lager i kartan",
        "Add the layer to the map": "Lägg till lagret i kartan",
        "1 other object in the same layer": "1 annat objekt i samma lager",
        "{0} other objects in the same layer": "{0} andra objekt i samma lager",
        "Your area is reduced so that it ends at the border to {0}. {0} is not changed.":
            "Din yta minskas så att den slutar vid gränsen mot {0}. {0} ändras inte.",
        "Your area is reduced so that it ends at the other areas in {0}.":
            "Din yta minskas så att den slutar vid de andra ytorna i {0}.",
        "Your area is kept whole. The areas in {0} are reduced and must be saved before {1}.":
            "Din yta behålls hel. Ytorna i {0} minskas och ska sparas före {1}.",
        "The overlap remains, and the system will refuse to save.":
            "Överlappet blir kvar, och systemet kommer neka vid sparande.",
        "Part {0} (stays in the object)": "Del {0} (behålls i objektet)",
        "Part {0}": "Del {0}",
        "Same object": "Samma objekt",
        "Own object": "Eget objekt",
        "Remove": "Ta bort",
        "< 0.1 m²": "< 0,1 m²",
        "{0} m²": "{0} m²",
        "Area {0}": "Yta {0}",
        "1 is kept": "1 behålls",
        "{0} are kept": "{0} behålls",
        "{0} stay in the same object": "{0} stannar i samma objekt",
        "1 becomes a separate object": "1 blir ett eget objekt",
        "{0} become separate objects": "{0} blir egna objekt",
        "1 is removed": "1 tas bort",
        "{0} are removed": "{0} tas bort",
        "Your area becomes {0} parts: {1}.": "Din yta blir {0} delar: {1}.",
        "Your area becomes {0} parts in the same object.": "Din yta blir {0} delar i samma objekt.",
        "Your area is not saved yet, so it can't become one object with several parts. The parts become separate "
        "objects with the same data.":
            "Din yta är inte sparad ännu och kan därför inte bli ett objekt med flera delar. Delarna blir egna "
            "objekt med samma uppgifter.",
        "1 small part (under 1 m² or narrower than 10 cm) is removed.":
            "1 liten del (under 1 m² eller smalare än 10 cm) tas bort.",
        "{0} small parts (under 1 m² or narrower than 10 cm) are removed.":
            "{0} små delar (under 1 m² eller smalare än 10 cm) tas bort.",
        "Small parts (under 1 m² or narrower than 10 cm) are removed.":
            "Små delar (under 1 m² eller smalare än 10 cm) tas bort.",
        "Areas in {0} that become several parts become one object with several parts.":
            "Ytor i {0} som blir flera delar blir ett objekt med flera delar.",
        "Split areas that become several parts into several objects with the same data":
            "Dela upp ytor som blir flera delar i flera objekt med samma uppgifter",
        "The areas in {0} will be clipped but not saved.": "Ytorna i {0} blir klippta men inte sparade.",
        "The areas in {0} are clipped but not saved.": "Ytorna i {0} är klippta men inte sparade.",
        "Save in this order:": "Spara i den här ordningen:",

        # Overlap results
        "Your area: entirely within the overlap, not changed: {0}":
            "Din yta: ligger helt inom överlappet, ändrades inte: {0}",
        "Your area: could not be changed: {0}": "Din yta: kunde inte ändras: {0}",
        "{0}: entirely within your area, not changed: {1}":
            "{0}: ligger helt inom din yta, ändrades inte: {1}",
        "{0}: could not be changed: {1}": "{0}: kunde inte ändras: {1}",
        "{0}: objects not found: {1}": "{0}: objekt hittades inte: {1}",
        "{0}: objects that no longer overlap your area, not changed: {1}":
            "{0}: objekt som inte längre överlappar din yta, ändrades inte: {1}",
        "{0}: objects the server did not identify, not changed: {1}":
            "{0}: objekt som servern inte angav, ändrades inte: {1}",
        "layer not available": "lagret är inte tillgängligt",
        "the plugin cannot find the id column, so the areas here cannot be clipped":
            "pluginet hittar inte id-kolumnen, så ytorna här kan inte klippas",
        "could not start editing": "kunde inte starta redigering",
        "In the map": "I kartan",
        "The layer is already in the map": "Lagret finns redan i kartan",
        "1 object": "1 objekt",
        "{0} objects": "{0} objekt",
        "Number of objects in the layer that your area overlaps":
            "Antal objekt i lagret som din yta överlappar",
        "Layers with a lock can not be changed by you, so their areas can not be clipped.":
            "Lager med lås kan du inte ändra, så deras ytor kan inte klippas.",
        "You do not have permission to change {0}, so its areas can not be clipped.":
            "Du har inte behörighet att ändra {0}, så dess ytor kan inte klippas.",
        "You do not have permission to read the layer, so it can not be added to the map.":
            "Du har inte behörighet att läsa lagret, så det kan inte läggas till i kartan.",
        "Add to map": "Lägg till i kartan",
        "No permission": "Ingen behörighet",
        "Unknown layer": "Okänt lager",
        "Cancel": "Avbryt",
    },
}


class DictTranslator(QTranslator):
    """QTranslator that looks up translations in a Python dictionary."""

    def __init__(self, messages: Dict[str, str], parent=None):
        super().__init__(parent)
        self._messages = messages

    def translate(self, context: str, source_text: str, disambiguation: Optional[str] = None, n: int = -1) -> Optional[str]:
        # None becomes a null QString, which tells Qt that this translator has no
        # translation. An empty string would be used as the translation and blank
        # out texts in the whole QGIS UI.
        if context != TRANSLATION_CONTEXT:
            return None
        return self._messages.get(source_text)

    def isEmpty(self) -> bool:
        return not self._messages


def create_translator(locale: str, parent=None) -> Optional[DictTranslator]:
    """
    Create a translator for the given locale, or None if there is no translation.

    :param locale: Locale code, e.g. 'sv' or 'sv_SE'
    :param parent: Qt parent object
    """
    messages = TRANSLATIONS.get((locale or "")[0:2])
    if not messages:
        return None
    return DictTranslator(messages, parent)
